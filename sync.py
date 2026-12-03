"""Single reconciliation cycle. No live writes unless explicitly enabled."""
import os,time
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit
from config import MODE,MODES,ROOT,publishing,RECOVERY_DAYS,allowed_url
from metadata import private,sha,norm
from state_store import State,lock
from retry_queue import Queue
from reports import Report,now
from supabase_gateway import Gateway,health,canonical_url
import browser,message_scanner as scan,attachment_extractor as attachments,pdf_pipeline as pdf,announcement_pipeline as announcement

class Pending(RuntimeError): pass
TERMINAL={'pdf_uploaded','announcement_uploaded','duplicate','private_skipped'}

def locator(card):
    # Private data must not enter Actions cache. Keep exact detail locator only, and preview hash.
    return {k:card.get(k) for k in ('key','section','offset','card','target','stable','url','date')}|{'preview_hash':sha(norm(card.get('text','')))}

def eligible(card,mode,state):
    if mode in ('full','audit'):return True
    old=state.data['message_state'].get(card['key'],{})
    if old.get('status') not in TERMINAL:return True
    cutoff=(datetime.now(ZoneInfo('Asia/Kolkata')).date()-timedelta(days=RECOVERY_DAYS)).isoformat()
    return not card.get('date') or card['date']>=cutoff

def confirm(gateway,kind,record,mode,state,report,digest=None):
    key=record['id']; found=gateway.find(kind,record)
    if found: result='duplicate'
    elif kind=='pdf' and digest:
        # Cross-URL digest match is valid only if the prior canonical record still exists.
        prior=next((v for v in state.data['attachment_state'].values() if v.get('sha256')==digest and v.get('status') in ('inserted','duplicate') and v.get('record_id') and any(r.get('id')==v['record_id'] for r in gateway.rows['pdf'])),None)
        result='duplicate' if prior else None
        if prior:found={'id':prior['record_id']}
    else:result=None
    if result is None:
        if not publishing(mode):
            report.data['missing_items'].append({'kind':kind,'identity':key});return 'missing'
        result=gateway.publish(kind,record)
    count={'pdf':{'inserted':'pdf_uploaded','duplicate':'pdf_duplicates'},'announcement':{'inserted':'announcements_created','duplicate':'announcement_duplicates'}}[kind][result]
    report.inc(count)
    if kind=='pdf' and publishing(mode):state.set('attachment_state',key,{'status':result,'sha256':digest,'record_id':(found or {}).get('id',key)})
    return result

def process(driver,card,gateway,state,queue,report,mode):
    key=card['key']; state.transition(key,'discovered',locator=locator(card)); report.save(state)
    try:
        if not browser.section(driver,card['section']):raise Pending('Section missing')
        # Reacquire exact current preview if restoring a retry locator.
        scan.metrics(driver,card['offset']);time.sleep(.6)
        live=scan.cards(driver,card['section'],card['offset'])
        fresh=next((c for c in live if (card.get('url') and c.get('url')==card['url']) or (card.get('stable') and c.get('stable')==card['stable']) or (c['card']==card['card'] and sha(norm(c['text']))==card.get('preview_hash',sha(norm(card.get('text','')))))),None)
        if fresh:card={**card,**fresh,'key':key}
        detail=scan.open_card(driver,card);report.inc('source_messages_opened');state.transition(key,'opened');state.transition(key,'attachment_scan_started')
        original=card.get('text') or detail
        if private(original,detail):
            report.inc('private_messages_skipped');state.transition(key,'private_skipped');queue.clear(key);return
        items=attachments.extract(driver);report.inc('attachments_found',len(items))
        urls=[];errors=[];nonpdf=[];outcomes=[];pdf_count=0
        if items:state.transition(key,'attachment_found')
        for item in items:
            try:
                url=item['url'] or attachments.resolve_click(driver,item)
                if not url or not allowed_url(url):raise Pending('Attachment URL unresolved or unapproved')
                if url not in urls:urls.append(url)
            except Exception as e:errors.append(e);report.error(key,e)
        message={'text':original,'detail':detail,'date':card.get('date') or scan.date_of(detail),'attachments':urls,'url':card.get('url',''),'stable':card.get('stable',''),'section':card['section']}
        message['id']=scan.identity(message)
        with browser.session(driver) as session:
            seen=set()
            for url in urls:
                try:
                    final,data,ctype=pdf.download(session,url)
                    if data.startswith(b'%PDF'):
                        pdf_count+=1;report.inc('pdf_candidates');digest=pdf.validate_pdf(data)
                        if digest in seen:report.inc('pdf_duplicates');continue
                        seen.add(digest)
                        # Preserve the original stable EduSecure URL rather than expiring redirect URLs.
                        record,digest=pdf.build(url,data,message,max([int(r.get('order') or 0) for r in gateway.rows['pdf']]+[0])+1)
                        if record is None:report.inc('private_messages_skipped');continue
                        outcomes.append(confirm(gateway,'pdf',record,mode,state,report,digest))
                    elif 'pdf' in ctype.lower() or '.pdf' in urlsplit(url).path.lower() or 'html' in ctype.lower() or data.lstrip().lower().startswith((b'<html',b'<!doctype')):
                        raise pdf.InvalidPDF('Expected attachment returned non-PDF or HTML')
                    else:nonpdf.append(url)
                except Exception as e:report.inc('pdf_failed');errors.append(e);report.error(key,e)
        if not urls and not items and __import__('re').search(r'\b(pdf|attachment|attached|enclosed)\b',original+' '+detail,__import__('re').I):errors.append(Pending('Promised attachment missing'))
        if (pdf_count==0 or nonpdf) and not errors:
            try:
                record=announcement.build(message,nonpdf,mode)
                if record:
                    outcomes.append(confirm(gateway,'announcement',record,mode,state,report))
                    if record['ai_status']=='pending' and publishing(mode):
                        # Existing gateway exposes insert/duplicate, not metadata update. Preserve fallback and report pending for manual/backend upgrade.
                        report.warn('ai_metadata_pending_update_contract_required')
                        queue.fail('ai-'+message['id'],'ai_metadata',Pending('AI temporarily unavailable'),{'record_id':message['id']})
                else:report.inc('private_messages_skipped')
            except Exception as e:report.inc('announcements_failed');errors.append(e);report.error(key,e)
        if errors:raise Pending('One or more attachments or announcements unresolved')
        if not publishing(mode):state.transition(key,'audit_examined');return
        status='duplicate' if outcomes and all(x=='duplicate' for x in outcomes) else ('pdf_uploaded' if pdf_count else 'announcement_uploaded') if outcomes else 'private_skipped'
        state.transition(key,status,source_message_id=message['id']);queue.clear(key)
    except Exception as e:
        report.inc('source_messages_failed');report.error(key,e)
        if not publishing(mode):state.transition(key,'audit_failed');browser.diagnostics(driver,state.root,key);return
        status=queue.fail(key,'message',e,locator(card));state.transition(key,status,locator=locator(card));browser.diagnostics(driver,state.root,key)
    finally:report.save(state)

def retry_ai(key,row,gateway,state,queue,report):
    ident=row['source']['record_id']
    current=next((r for r in gateway.rows['announcement'] if r.get('id')==ident or r.get('source_message_id')==ident),None)
    if not current:
        queue.fail(key,'ai_metadata',Pending('Published record not found'),row['source']);return
    if current.get('ai_status')=='complete':queue.clear(key);return
    evidence=str(current.get('original_message') or '')+'\n'+str(current.get('description') or '')
    if private(evidence):queue.clear(key);report.warn('private_ai_retry_blocked');return
    title,status,model=announcement.ai_title(evidence)
    if status!='complete':queue.fail(key,'ai_metadata',Pending('AI unavailable'),row['source']);return
    # Do not invent an Edge action. Keep the validated result pending an authorized update contract.
    updated={**row,'status':'pending_backend_update','validated_title':title,'model':model}
    state.set('retry_queue',key,updated);state.set('failed_items',key,updated)
    report.warn('ai_metadata_ready_backend_update_required')

def cycle(state,report,mode):
    report.inc('cycles');health();gateway=Gateway();queue=Queue(state);driver=browser.create();complete=True;seen=set();todo={}
    try:
        browser.login(driver)
        if mode!='audit' and publishing(mode):
            for key,row in queue.due().items():
                if row['kind']=='ai_metadata':
                    report.inc('announcements_retried')
                    retry_ai(key,row,gateway,state,queue,report)
                    continue
                if row['kind']!='message':continue
                report.inc('source_messages_retried');process(driver,row['source'],gateway,state,queue,report,mode);seen.add(key)
        if mode=='retry':return
        for section in browser.SECTIONS:
            try:
                if not browser.section(driver,section):
                    report.warn('section_not_verified:'+section);complete=False;continue
                confirmed=False
                for batch,bottom in scan.discover(driver,section):
                    for c in batch:
                        key=c['key']
                        if key not in todo and key not in seen:
                            todo[key]=c;report.inc('source_messages_discovered')
                            if key not in state.data['message_state']:state.transition(key,'discovered',locator=locator(c))
                    confirmed=confirmed or bottom
                complete=complete and confirmed
            except Exception as e:complete=False;report.error('section:'+section,e)
        # Resume interrupted discoveries, including candidates no longer visible in a new scan.
        if publishing(mode):
            for key,row in state.data['message_state'].items():
                if row.get('status') in {'discovered','opened','attachment_scan_started','attachment_found'} and key not in todo and row.get('locator'):todo[key]=row['locator']
        for key,c in todo.items():
            if key in seen:continue
            q=state.data['retry_queue'].get(key)
            if publishing(mode) and q and (q['status']=='permanently_failed' or q['next_attempt']>time.time()):report.inc('source_messages_skipped');continue
            if not eligible(c,mode,state):report.inc('source_messages_skipped');continue
            process(driver,c,gateway,state,queue,report,mode)
        report.data['dashboard_bottom_confirmed']=complete
        report.data['reconciliation_complete']=bool(mode in ('full','audit') and complete and not report.data['failures'] and not state.data['retry_queue'])
        state.set('sync_cursor','last_cycle',{'at':now(),'mode':mode,'all_sections_bottom':complete})
        if publishing(mode) and (report.data['pdf_uploaded'] or report.data['announcements_created']):
            try:
                import drive_backup;drive_backup.backup(gateway)
            except Exception as e:report.warn('optional_drive_backup_failed:'+type(e).__name__)
    finally:driver.quit()

def main(mode=MODE):
    if mode not in MODES:raise ValueError('Invalid SYNC_MODE')
    if publishing(mode) and not os.getenv('EDUSECURE_PRIVATE_STUDENT_NAMES','').strip():raise RuntimeError('Configure private student names before enabling publication')
    with lock():
        # Audit never mutates production retry state or marks messages published.
        state=State(ROOT/'audit' if not publishing(mode) else ROOT);report=Report(mode)
        try:cycle(state,report,mode)
        except Exception as e:report.error('cycle',e)
        finally:
            report.save(state,True)
            if state.root!=ROOT:
                from state_store import atomic_write;atomic_write(ROOT/'sync_report.json',report.data)
            print('Cycle:',mode,'discovered',report.data['source_messages_discovered'],'failures',len(report.data['failures']),flush=True)
        return int(bool(report.data['failures']) or (mode in ('full','audit') and not report.data['reconciliation_complete']))
if __name__=='__main__':raise SystemExit(main())
