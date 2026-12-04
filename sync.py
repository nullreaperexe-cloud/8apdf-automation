"""Single reconciliation cycle. No live writes unless explicitly enabled."""
import os,time
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit
from config import MODE,MODES,ROOT,publishing,RECOVERY_DAYS,allowed_url
from metadata import private,sha,norm
import card_metadata,drive_backup
from state_store import State,lock
from retry_queue import Queue
from reports import Report,now,retry_in_scope
from supabase_gateway import Gateway,health,canonical_url
import browser,message_scanner as scan,attachment_extractor as attachments,pdf_pipeline as pdf,announcement_pipeline as announcement

class Pending(RuntimeError):
    def __init__(self,code='unresolved_item'):
        super().__init__(code);self.safe_code=code

def error_code(exc):
    code=getattr(exc,'safe_code',None)
    if code:return code
    response=getattr(exc,'response',None)
    if response is not None:return 'http_'+str(response.status_code)
    return type(exc).__name__

def trace(message):
    if os.getenv('SYNC_VERBOSE')=='1':log(message)

def log(message): print(message,flush=True)
TERMINAL={'pdf_uploaded','announcement_uploaded','duplicate','private_skipped'}

def locator(card):
    # Private data must not enter Actions cache. Keep exact detail locator only, and preview hash.
    return {k:card.get(k) for k in ('key','section','offset','card','target','stable','url','date','kind')}|{'preview_hash':sha(norm(card.get('text','')))}

def promised_attachment(text):
    # 'PDF will be shared after exams' is a text notice, not a missing file.
    import re
    return bool(re.search(r'\b(?:pdf\s+(?:is\s+)?attached|attached\s+(?:the\s+)?pdf|(?:please\s+)?find\s+(?:the\s+)?attached|see\s+(?:the\s+)?attachment|attachment\s*[:\-]\s*\S+|enclosed\s+(?:pdf|file))\b',text,re.I))

def eligible(card,mode,state):
    # Local completion and age alone never prove the remote record still exists.
    # Reopen every discovered message; the authoritative inventory decides duplicates.
    return True


def confirm(gateway,kind,record,mode,state,report,digest=None,enhance=None,repair=None,backup_data=None):
    key=record['id']; report.inc('records_audited'); found=gateway.find(kind,record)
    if found: result='duplicate'
    elif kind=='pdf' and digest:
        # Cross-URL digest match is valid only if the prior canonical record still exists.
        prior=next((v for v in state.data['attachment_state'].values() if v.get('sha256')==digest and v.get('status') in ('inserted','duplicate') and v.get('record_id') and any(r.get('id')==v['record_id'] for r in gateway.rows['pdf'])),None)
        result='duplicate' if prior else None
        if prior:found={'id':prior['record_id']}
    else:result=None
    if result is None:
        if not publishing(mode):
            report.data['missing_items'].append({'kind':kind,'identity':key});log(f'    [AUDIT] {kind.upper()} | missing | no write');return 'missing'
        log(f'    [AUDIT] {kind.upper()} | missing -> uploading now')
        if enhance is not None:enhance(record)
        result=gateway.publish(kind,record)
    if result=='duplicate' and found and repair is not None and publishing(mode):repair(found)
    count={'pdf':{'inserted':'pdf_uploaded','duplicate':'pdf_duplicates'},'announcement':{'inserted':'announcements_created','duplicate':'announcement_duplicates'}}[kind][result]
    report.inc(count)
    log(f'    [OK] {kind.upper()} | {"uploaded" if result=="inserted" else "already on website"} | Supabase confirmed')
    if kind=='pdf' and publishing(mode):state.set('attachment_state',key,{'status':result,'sha256':digest,'record_id':(found or {}).get('id',key)})
    if publishing(mode) and drive_backup.enabled():
        # Back up only confirmed published records. Existing rows also recover crash gaps.
        try:
            if result=='inserted':backup_row=record
            else:
                backup_row=found
                if not backup_row or not backup_row.get('description'):
                    gateway.refresh()
                    backup_row=gateway.find(kind,record) or next((r for r in gateway.rows[kind] if r.get('id')==(found or {}).get('id')),None)
            if backup_row:
                drive_backup.confirmed(kind,backup_row,state,Queue(state),report,data=backup_data)
        except Exception as exc:
            ident=(found or {}).get('id') or record['id']
            Queue(state).fail('drive-'+kind+'-'+sha(str(ident)),'drive_backup',exc,{'kind':kind,'record_id':ident})
            report.inc('drive_backup_failed')
            report.warn('drive_confirmation_pending:'+type(exc).__name__)
    return result

def repair_card(gateway,kind,found,generate,state,report):
    # Revisit existing metadata once per successful AI rewrite, never insert duplicates.
    ident=found.get('id')
    if not ident or not (str(ident).startswith('edusecure-') or (kind=='pdf' and 'edusecure' in str(found.get('source','')).lower())):return
    key='card-copy-'+card_metadata.VERSION+':'+kind+':'+str(ident)
    fingerprint=sha(norm(found.get('title'))+'|'+norm(found.get('description')))
    if state.data['sync_cursor'].get(key)==fingerprint:return
    if kind=='announcement' and (found.get('published') is not True or private(found.get('original_message',''),found.get('description',''))):return
    copy,status,model=generate()
    if status!='complete':return
    if private(copy['title'],copy['description']):return
    if not card_metadata.should_replace(found,copy):
        state.set('sync_cursor',key,fingerprint);return
    # Historical subject corrections are curated separately; AI may not overwrite them.
    updated=gateway.update_metadata(kind,found,{k:copy[k] for k in ('title','description')},model)
    if updated:
        report.inc('metadata_updated')
        log('    [OK] '+kind.upper()+' | existing card polished')
        state.set('sync_cursor',key,sha(norm(copy['title'])+'|'+norm(copy['description'])))

def process(driver,card,gateway,state,queue,report,mode,in_section=False):
    # Defence in depth: even a stale cached archive locator cannot publish.
    if not browser.in_scope(card):
        report.inc('out_of_scope_messages');return
    key=card['key']; state.transition(key,'discovered',locator=locator(card)); report.save(state)
    log(f"  [{report.data['source_messages_discovered']:04d}] {card['section']} | {card.get('date') or 'unknown'} | opening message")
    original_tabs=None;original_handle=None
    try:
        original_tabs=set(driver.window_handles);original_handle=driver.current_window_handle
    except (TypeError,AttributeError):pass
    try:
        if not in_section and not browser.section(driver,card['section']):raise Pending('Section missing')
        # Reacquire exact current preview if restoring a retry locator.
        scan.restore_position(driver,card['offset']);time.sleep(.3)
        live=scan.cards(driver,card['section'],card['offset'])
        fresh=next((c for c in live if (card.get('url') and c.get('url')==card['url']) or (card.get('stable') and c.get('stable')==card['stable']) or (c['card']==card['card'] and sha(norm(c['text']))==card.get('preview_hash',sha(norm(card.get('text','')))))),None)
        if fresh:card={**card,**fresh,'key':key}
        detail=scan.open_card(driver,card);report.inc('source_messages_opened');state.transition(key,'opened');state.transition(key,'attachment_scan_started');trace('    OPEN confirmed; scanning attachment elements')
        opened_url=driver.current_url if isinstance(driver.current_url,str) and scan.detail_route(driver.current_url) and scan.has_detail_id(driver.current_url) else ''
        original=card.get('text') or detail
        if private(original,detail):
            report.inc('private_messages_skipped');state.transition(key,'private_skipped');queue.clear(key);log('    [PRIVATE] protected notice | not published');return
        items=attachments.extract(driver);report.inc('attachments_found',len(items));trace(f'    ATTACHMENTS detected: {len(items)}')
        urls=[];errors=[];nonpdf=[];outcomes=[];pdf_count=0
        if items:state.transition(key,'attachment_found')
        for item in items:
            try:
                trace('    Resolving attachment link')
                url=item['url'] or attachments.resolve_click(driver,item)
                if not url or not allowed_url(url):raise Pending('attachment_url_unresolved_or_unapproved')
                if url not in urls:urls.append(url)
            except Exception as e:
                errors.append(e);report.error(key,e);log(f'    [RETRY] attachment link | {error_code(e)}')
        message={'text':original,'detail':detail,'date':card.get('date') or scan.date_of(detail),'attachments':urls,'url':card.get('url','') or opened_url,'stable':card.get('stable',''),'section':card['section']}
        message['id']=scan.identity(message)
        with browser.session(driver) as session:
            seen=set()
            for index,url in enumerate(urls,1):
                try:
                    trace(f'    Validating attachment {index}/{len(urls)}')
                    final,data,ctype=pdf.download(session,url)
                    if data.startswith(b'%PDF'):
                        pdf_count+=1;report.inc('pdf_candidates');digest=pdf.validate_pdf(data)
                        if digest in seen:report.inc('pdf_duplicates');continue
                        seen.add(digest)
                        # Preserve the original stable EduSecure URL rather than expiring redirect URLs.
                        record,digest=pdf.build(url,data,message,max([int(r.get('order') or 0) for r in gateway.rows['pdf']]+[0])+1,enhance=False)
                        if record is None:report.inc('private_messages_skipped');continue
                        def generate_pdf():
                            return card_metadata.generate(original,detail,pdf.pdf_text(data),'pdf')
                        def enhance_pdf(row):
                            copy,status,_=generate_pdf();row.update(copy)
                            trace('    PDF metadata: '+status)
                        outcomes.append(confirm(gateway,'pdf',record,mode,state,report,digest,enhance=enhance_pdf,repair=lambda found:repair_card(gateway,'pdf',found,generate_pdf,state,report),backup_data=data))
                    elif 'pdf' in ctype.lower() or '.pdf' in urlsplit(url).path.lower() or 'html' in ctype.lower() or data.lstrip().lower().startswith((b'<html',b'<!doctype')):
                        raise pdf.InvalidPDF('html_or_non_pdf_response')
                    else:nonpdf.append(url)
                except Exception as e:
                    report.inc('pdf_failed');errors.append(e);report.error(key,e);log(f'    [RETRY] PDF {index}/{len(urls)} | {error_code(e)}')
        if not urls and not items and promised_attachment(original+' '+detail):errors.append(Pending('promised_attachment_missing'))
        if (pdf_count==0 or nonpdf) and not errors:
            try:
                trace('    Preparing announcement metadata')
                record=announcement.build(message,nonpdf,'audit')
                if record:
                    def generate_announcement():return card_metadata.generate(original,detail)
                    def enhance_announcement(row):
                        copy,status,model=generate_announcement();row.update(copy)
                        row['ai_status']=status;row['ai_model']=model
                    result=confirm(gateway,'announcement',record,mode,state,report,enhance=enhance_announcement,repair=lambda found:repair_card(gateway,'announcement',found,generate_announcement,state,report))
                    outcomes.append(result)
                    if result=='inserted' and record['ai_status']=='pending' and publishing(mode):
                        # Existing gateway exposes insert/duplicate, not metadata update. Preserve fallback and report pending for manual/backend upgrade.
                        report.warn('ai_metadata_retry_pending')
                        queue.fail('ai-'+message['id'],'ai_metadata',Pending('AI temporarily unavailable'),{'record_id':message['id']})
                else:report.inc('private_messages_skipped')
            except Exception as e:
                report.inc('announcements_failed');errors.append(e);report.error(key,e);log(f'    [RETRY] announcement | {error_code(e)}')
        if errors:raise Pending(error_code(errors[0]))
        if not publishing(mode):state.transition(key,'audit_examined');return
        status='duplicate' if outcomes and all(x=='duplicate' for x in outcomes) else ('pdf_uploaded' if pdf_count else 'announcement_uploaded') if outcomes else 'private_skipped'
        state.transition(key,status,source_message_id=message['id']);queue.clear(key)
    except Exception as e:
        report.inc('source_messages_failed');report.error(key,e);log(f'    [RETRY] message | {error_code(e)} | retained for recovery')
        if not publishing(mode):state.transition(key,'audit_failed');browser.diagnostics(driver,state.root,key);return
        status=queue.fail(key,'message',e,locator(card));state.transition(key,status,locator=locator(card));browser.diagnostics(driver,state.root,key)
    finally:
        if original_tabs is not None:
            try:
                for h in set(driver.window_handles)-original_tabs:
                    driver.switch_to.window(h);driver.close()
                if original_handle in driver.window_handles:driver.switch_to.window(original_handle)
            except Exception:log('    Browser tab cleanup deferred')
        report.save(state)

def retry_ai(key,row,gateway,state,queue,report):
    source=row.get('source') or {};ident=source.get('record_id')
    try:
        current=next((r for r in gateway.rows['announcement'] if r.get('id')==ident or r.get('source_message_id')==ident),None)
        if not current:
            queue.fail(key,'ai_metadata',Pending('published_record_not_found'),source);return
        if current.get('ai_status')=='complete':queue.clear(key);return
        original=str(current.get('original_message') or '')
        raw=current.get('raw') or {};detail=str(raw.get('detail_text') or current.get('description') or '') if isinstance(raw,dict) else str(current.get('description') or '')
        if not original.strip() or private(original,detail):
            report.warn('ai_retry_requires_review');queue.fail(key,'ai_metadata',Pending('source_unavailable_or_private'),source,permanent=True);return
        copy,status,model=card_metadata.generate(original,detail)
        if status!='complete':
            queue.fail(key,'ai_metadata',Pending('ai_metadata_pending'),source);return
        if not gateway.update_metadata('announcement',current,{k:copy[k] for k in ('title','description')},model):
            queue.fail(key,'ai_metadata',Pending('metadata_update_not_confirmed'),source);return
        current['ai_status']='complete';current['ai_model']=model
        queue.clear(key);report.inc('metadata_updated')
        log('    [OK] ANNOUNCEMENT | pending AI metadata repaired')
        drive_backup.confirmed('announcement',current,state,queue,report)
    except Exception as exc:
        queue.fail(key,'ai_metadata',exc,source);report.error(key,exc)
        log('    [RETRY] AI metadata | '+error_code(exc))

def cycle(state,report,mode):
    report.inc('cycles')
    log(f'\n========== 8aPDF SYNC | {mode.upper()} | {"PUBLISH ON" if publishing(mode) else "READ ONLY"} ==========')
    health();gateway=Gateway();queue=Queue(state)
    log(f"[01] Library connected | PDFs {len(gateway.rows['pdf'])} | Announcements {len(gateway.rows['announcement'])}")
    log('[02] Connecting to EduSecure...')
    driver=browser.create();complete=True;seen=set()
    def checkpoint():
        report.save(state)
        if state.root!=ROOT:
            from state_store import atomic_write
            atomic_write(ROOT/'sync_report.json',report.data)
    try:
        browser.login(driver);log('     Login confirmed');checkpoint()
        if mode!='audit' and publishing(mode):
            log('[03] Recovering pending items')
            ai_retries=0;drive_retries=0
            for key,row in queue.due().items():
                if row['kind']=='drive_backup':
                    if drive_backup.enabled() and drive_retries<10:
                        drive_retries+=1
                        with browser.session(driver) as session:drive_backup.retry(row,gateway,state,queue,report,session)
                    continue
                if row['kind']=='ai_metadata':
                    if ai_retries>=3:continue
                    ai_retries+=1;report.inc('announcements_retried');retry_ai(key,row,gateway,state,queue,report);continue
                if row['kind']!='message':continue
                if not browser.in_scope(row.get('source')):continue
                report.inc('source_messages_retried');process(driver,row['source'],gateway,state,queue,report,mode);seen.add(key)
                checkpoint()
        if mode=='retry':return
        log('[04] Scanning Dashboard only (archive sections disabled)')
        for section in browser.SECTIONS:
            try:
                log('\n--- '+section.upper()+' ---')
                if not browser.section(driver,section):
                    report.warn('section_not_verified:'+section);log('SECTION unavailable: '+section);complete=False;continue
                confirmed=False
                for batch,bottom in scan.discover(driver,section):
                    offset=scan.metrics(driver)['top']
                    fresh=[c for c in batch if c['key'] not in seen]
                    # Save the entire current batch before opening the first item.
                    for c in fresh:
                        if c['key'] not in state.data['message_state']:
                            state.transition(c['key'],'discovered',locator=locator(c))
                    for c in fresh:
                        key=c['key']
                        if key in seen:continue
                        seen.add(key);report.inc('source_messages_discovered')
                        q=state.data['retry_queue'].get(key)
                        if publishing(mode) and q and (q['status']=='permanently_failed' or q['next_attempt']>time.time()):
                            report.inc('source_messages_deferred');report.warn('message_deferred:'+key);log('  RETRY deferred: '+key);continue
                        process(driver,c,gateway,state,queue,report,mode,in_section=True)
                        checkpoint()
                        trace('    Returning to section and restoring scroll position')
                        if not browser.section(driver,section):raise Pending('Section restoration failed')
                        scan.restore_position(driver,offset)
                    confirmed=confirmed or bottom
                    checkpoint()
                complete=complete and confirmed
            except Exception as e:
                complete=False;report.error('section:'+section,e);log(f'SECTION incomplete [{section}]: {type(e).__name__}');checkpoint()
        if publishing(mode):
            for key,row in list(state.data['message_state'].items()):
                if key in seen or row.get('status') not in {'discovered','opened','attachment_scan_started','attachment_found','retry_pending'} or not browser.in_scope(row.get('locator')):continue
                q=state.data['retry_queue'].get(key)
                if q and (q['status']=='permanently_failed' or q['next_attempt']>time.time()):continue
                log('  Recovering persisted discovery: '+key)
                process(driver,row['locator'],gateway,state,queue,report,mode);checkpoint()
        report.data['dashboard_bottom_confirmed']=complete
        active=[v for v in state.data['retry_queue'].values() if retry_in_scope(v)]
        report.data['reconciliation_complete']=bool(mode in ('full','audit') and complete and not report.data['failures'] and not active)
        state.set('sync_cursor','last_cycle',{'at':now(),'mode':mode,'scope':'Dashboard','all_sections_bottom':complete})
        # Backups are performed after individual confirmed publications, not at cycle end.
        log('\n========== CYCLE SUMMARY ==========')
        for field in ('source_messages_discovered','source_messages_opened','source_messages_failed','attachments_found','pdf_uploaded','pdf_duplicates','announcements_created','announcement_duplicates','private_messages_skipped','drive_backed_up','drive_backup_failed'):
            log(f'{field}: {report.data[field]}')
        log(f"Missing records (audit): {len(report.data['missing_items'])}; Dashboard bottom confirmed: {complete}")
    finally:
        driver.quit()
        log('Chrome closed')
        checkpoint()

def main(mode=MODE):
    if mode not in MODES:raise ValueError('Invalid SYNC_MODE')
    if mode!='audit' and not publishing(mode):raise RuntimeError('Live mode requires SYNC_ENABLE_PUBLISH=1; use audit for read-only')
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
