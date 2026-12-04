"""Adaptive card discovery. DOM heuristics must be calibrated with a live audit."""
import re,time,json
from urllib.parse import urljoin,urlsplit,parse_qs
from metadata import norm,sha,date_of
from config import START_URL,allowed_url

CARD_JS=r'''
const vis=e=>{if(!e)return false;const r=e.getBoundingClientRect(),s=getComputedStyle(e);if(!(r.width>0&&r.height>0&&r.bottom>0&&r.top<innerHeight&&s.visibility!=='hidden'&&s.display!=='none'))return false;for(let p=e.parentElement;p&&p!==document.body;p=p.parentElement){if(/auto|scroll|hidden|clip/.test(getComputedStyle(p).overflowY)){const q=p.getBoundingClientRect();if(r.bottom<=q.top||r.top>=q.bottom)return false;}}return true;};
const txt=e=>(e.innerText||'').trim();
const path=e=>{if(e.id&&document.querySelectorAll('#'+CSS.escape(e.id)).length===1)return '#'+CSS.escape(e.id);let p=[];while(e&&e!==document.body){let n=1,s=e;while(s=s.previousElementSibling)if(s.tagName===e.tagName)n++;p.unshift(e.tagName.toLowerCase()+':nth-of-type('+n+')');e=e.parentElement;}return 'body>'+p.join('>')};
const date=/\b(?:[A-Za-z]{3,9}\s+\d{1,2},\s+\d{4}|\d{1,2}[-/]\d{1,2}[-/]\d{4}|\d{4}-\d{2}-\d{2})\b/i;
const type=/school diary|circular|home\s?work|class\s?work|announcement|notice|message/i;
const heading=/(?:school diary|circular|home\s?work|class\s?work|announcement|notice|message)\s*[:\-]?\s*(?:[A-Za-z]{3,9}\s+\d{1,2},\s+\d{4}|\d{1,2}[-/]\d{1,2}[-/]\d{4}|\d{4}-\d{2}-\d{2})/gi;
const raw=e=>['href','onclick','data-url','data-href','data-link'].map(k=>e.getAttribute(k)||'').join(' ');
const exact=e=>{let m=raw(e).match(/(?:https?:\/\/[^\s'"<>]+\/)?(?:[\w./-]*\/)?(?:Announcement|Circular|SchoolDiary|Homework|Classwork)\.aspx\?(?:[^'"<>\s);]*&)?(?:Id|AnnouncementId|CircularId|MessageId)=[^'"<>\s);]+/i);if(!m)return '';try{return new URL(m[0].replace(/&amp;/g,'&'),location.href).href}catch{return ''}};
const actionable='a[href],button,[onclick],[role=button],[role=link],[data-url],[data-href],[data-link],[tabindex="0"]';
const postback=e=>/__doPostBack\s*\(\s*['"][^'"]*grdDashContents[^'"]*LinkButton[^'"]*['"]/i.test(raw(e));
const attachmentControl=e=>/^(?:attachment(?:s)?|download(?: file)?|view attachment|open attachment)$/i.test(txt(e).trim())||/\.(pdf|docx?|xlsx?|jpg|png)(?:[?#'\" ]|$)/i.test(raw(e));
const danger=/logout|sign out|pay now|payment|delete|remove|submit|edit profile|fee payment/i;
function safe(e){return vis(e)&&!danger.test(txt(e)+' '+raw(e))&&!/\.(pdf|docx?|xlsx?|jpg|png)(?:[?#'" ]|$)/i.test(raw(e))}
function control(e){return safe(e)&&(!!exact(e)||e.hasAttribute('onclick')||e.hasAttribute('data-url')||e.hasAttribute('data-href')||e.hasAttribute('data-link')||e.matches('a[href],button,[role=button],[role=link],[tabindex="0"]')||getComputedStyle(e).cursor==='pointer')}
function shape(e){const t=txt(e),r=e.getBoundingClientRect();return t.length>=12&&t.length<=5000&&r.width>=100&&r.height>=22&&r.height<=Math.max(800,innerHeight*.95)&&date.test(t)&&type.test(t)&&(t.match(heading)||[]).length<=1}
function ownLinks(e){return new Set([e,...e.querySelectorAll(actionable)].map(exact).filter(Boolean))}
let found=[];
function add(seed,known=''){
 if(!vis(seed))return;
 let best=null;
 for(let p=seed,i=0;p&&p!==document.body&&i<10;p=p.parentElement){
  const t=txt(p),r=p.getBoundingClientRect(),links=ownLinks(p);
  if(t.length>5000||r.height>Math.max(800,innerHeight*.95)||links.size>1||(t.match(heading)||[]).length>1)break;
  if(shape(p))best=p;
 }
 if(!best&&known){best=seed.closest('article,li,tr,.card,.list-group-item,[data-id]')||seed;if(ownLinks(best).size>1)best=seed;}
 if(!best)return;
 const t=txt(best);if(!t||danger.test(t.slice(0,50)))return;
 const links=ownLinks(best),u=known||[...links][0]||'';
 const inner=[best,...best.querySelectorAll(actionable)].filter(control);
 if(control(seed)&&best.contains(seed))inner.unshift(seed);
 const parent=best.closest(actionable);if(parent&&control(parent)&&shape(parent))inner.push(parent);
 const score=e=>postback(e)&&!attachmentControl(e)?200:exact(e)?100:/(?:view|read more|details|open message|more)/i.test(txt(e))?80:e.hasAttribute('onclick')?60:e===best?40:20;
 const controls=[...new Set(inner)].filter(e=>!attachmentControl(e)).sort((a,b)=>score(b)-score(a));const targets=controls.map(path);const post=controls.some(postback);
 // Inline cards without an explicit handler are kept as unresolved candidates, not discarded.
 const r=best.getBoundingClientRect();found.push({el:best,text:t,url:u,card:path(best),target:targets[0]||path(best),targets:targets,stable:best.getAttribute('data-id')||'',y:r.top,kind:post?'postback-text':u?'exact-url':targets.length?'clickable':'inline-candidate'});
}
// Start from real detail controls, then structural date/type cards and their smallest matching blocks.
for(const e of document.querySelectorAll(actionable)){const u=exact(e);if(postback(e)&&!attachmentControl(e))add(e,u);else if(u)add(e,u);else if(control(e)&&date.test(txt(e))&&type.test(txt(e)))add(e)}
for(const e of document.querySelectorAll('article,li,tr,.card,.list-group-item,[data-id],div,section')){
 if(!vis(e)||!shape(e))continue;
 const kids=[...e.children].filter(c=>vis(c)&&shape(c));
 if(kids.length)continue;add(e);
}
// Merge nested representations of the same card, without collapsing separate siblings.
found.sort((a,b)=>(b.kind==='postback-text'?1:0)-(a.kind==='postback-text'?1:0)||(b.url?1:0)-(a.url?1:0)||b.targets.length-a.targets.length||b.text.length-a.text.length);
let kept=[];
for(const c of found){if(kept.some(k=>(c.url&&k.url===c.url)||c.el===k.el||((c.el.contains(k.el)||k.el.contains(c.el))&&(c.text===k.text||(!c.url||!k.url)))))continue;kept.push(c);}
return kept.sort((a,b)=>a.y-b.y).map(({el,...c})=>c);
'''
SCROLL_JS=r'''
let candidates=[document.scrollingElement,...document.querySelectorAll('body *')].filter(Boolean).filter(e=>e.clientHeight>80&&e.scrollHeight>e.clientHeight+8&&(e===document.scrollingElement||/auto|scroll|overlay/.test(getComputedStyle(e).overflowY)));
let score=e=>{let t=e.innerText||'';return (t.match(/School Diary|Circular|Home\s?Work|Class\s?Work|Announcement|Notice/gi)||[]).length*100+e.querySelectorAll('a[href*="Announcement.aspx?Id="]').length*200+Math.min(e.scrollHeight-e.clientHeight,10000)/100;};
let e=candidates.sort((a,b)=>score(b)-score(a))[0]||document.scrollingElement;
if(arguments[0]!==null)e.scrollTop=arguments[0];
return {top:e.scrollTop,height:e.scrollHeight,client:e.clientHeight};
'''

def identity(message):
    url=message.get('url','')
    if url:
        p=urlsplit(url); ids=parse_qs(p.query)
        val=next((v[0] for k,v in ids.items() if k.casefold()=='id' and v),None)
        if val and 'announcement.aspx' in p.path.casefold(): return 'edusecure-'+sha(p.netloc.lower()+p.path.lower()+'|'+val)[:40]
        return 'edusecure-'+sha(url)[:40]
    if message.get('stable') and not message.get('detail'): return 'edusecure-'+sha(message.get('section','')+'|'+message['stable'])[:40]
    return 'edusecure-'+sha(json.dumps([message.get('date'),norm(message.get('detail') or message.get('text')).casefold(),sorted(message.get('attachments',[]))],ensure_ascii=False))[:40]

def discovery_key(card):
    if card.get('url') or card.get('stable'): return identity(card)
    # A positional locator is provisional, never used for final publication.
    return 'candidate-'+sha(json.dumps([card.get('section'),card.get('card'),norm(card.get('text'))]))[:40]

def bottom(m): return m['top']+m['client']>=m['height']-3
class ScrollProgress:
    def __init__(self): self.confirmations=0; self.stalled=0; self.previous=None
    def update(self,m,new):
        signature=(m['top'],m['height'],m['client'])
        stable=signature==self.previous and not new
        self.confirmations=self.confirmations+1 if bottom(m) and stable else 0
        self.stalled=self.stalled+1 if stable and not bottom(m) else 0
        self.previous=signature
        return self.confirmations>=3

class ScanIncomplete(RuntimeError): pass
class OpenFailed(RuntimeError): pass

def metrics(driver,offset=None): return driver.execute_script(SCROLL_JS,offset)
def cards(driver,section,offset):
    out=[]
    for c in driver.execute_script(CARD_JS):
        if c.get('url') and not allowed_url(c['url']): continue
        c.update(section=section,offset=offset,date=date_of(c['text'])); c['key']=discovery_key(c);out.append(c)
    return list({c['key']:c for c in out}.values())

def restore_position(driver,offset):
    # A fresh dashboard may only have the first lazy-loaded batch mounted.
    # Walk forward until the saved position is reachable, never silently clamp.
    previous=None; stalled=0
    for _ in range(1500):
        m=metrics(driver)
        if abs(m['top']-offset)<=3:return
        step=max(60,int(m['client']*.65))
        target=min(offset,m['top']+step) if m['top']<offset else offset
        metrics(driver,target);time.sleep(.35)
        signature=(m['top'],m['height'])
        stalled=stalled+1 if signature==previous else 0
        previous=signature
        if stalled>=5:raise ScanIncomplete('Saved scroll position not reachable')
    raise ScanIncomplete('Restore step limit')

def discover(driver,section,max_steps=1500):
    metrics(driver,0); time.sleep(.5); progress=ScrollProgress(); seen={}
    for _ in range(max_steps):
        m=metrics(driver); batch=cards(driver,section,m['top']); n=0
        for c in batch:
            if c['key'] not in seen: seen[c['key']]=c;n+=1
        # Persist each discovery in caller even if scan later fails.
        print(f"  SCROLL [{section}] step={_+1} top={m['top']} height={m['height']} viewport={m['client']} visible={len(batch)} new={n} bottom_checks={progress.confirmations}",flush=True)
        yield batch,False
        if progress.update(m,n):
            print(f"  BOTTOM CONFIRMED [{section}] unique={len(seen)}",flush=True)
            yield cards(driver,section,m['top']),True;return
        if progress.stalled>=8: raise ScanIncomplete('Scroll stalled before bottom')
        metrics(driver,min(m['height'],m['top']+max(60,int(m['client']*.65))));time.sleep(1.1)
    raise ScanIncomplete('Scroll step cap reached')

def evidence_match(preview,detail):
    def terms(v):
        return [w for w in re.findall(r'\w+',norm(v).casefold()) if len(w)>2 and not w.isdigit() and w not in {'school','diary','circular','announcement','notice','message','homework','classwork','home','work','attachment','view','more','the','and','for','dec','nov','oct','sep','details','detail','students'}]
    a=terms(preview);b=terms(detail)
    if not a:return False
    if len(a)<=2:return all(w in b for w in a)
    return any(a[i:i+3]==b[j:j+3] for i in range(len(a)-2) for j in range(max(0,len(b)-2))) or (len(set(a)&set(b))>=3 and len(set(a)&set(b))/len(set(a))>=.65)

def detail_route(url):
    try:
        p=urlsplit(url)
        return allowed_url(url) and bool(re.search(r'/(?:Announcement|Circular|SchoolDiary|Homework|Classwork|Message)(?:Detail|Details|View)?\.aspx
    if after.get('login') or (before['body']==after['body'] and before['url']==after['url'] and before.get('scope_text')==after.get('scope_text')):return False
    if after.get('scope_text') and after.get('scope_text')!=before.get('scope_text') and evidence_match(preview,after['scope_text']):return True
    if expected_url and after['url']!=before['url'] and after['url'].split('#')[0]==expected_url.split('#')[0] and after.get('cards',0)==0 and len(norm(after['body']))>20:return True
    if after['url']!=before['url'] and detail_route(after['url']) and evidence_match(preview,after['body']) and after.get('dashboard_rows',0)==0 and after.get('message_headings',0)<=1:return True
    if after.get('detail') and not before.get('detail') and after.get('cards',0)==0 and (evidence_match(preview,after['body']) or (norm(preview).casefold() in norm(after['body']).casefold() and bool(norm(preview)))):return True
    if before.get('cards',0)>after.get('cards',0) and after.get('cards',0)==0 and evidence_match(preview,after['body']):return True
    return False

SNAPSHOT_JS=r'''
const shown=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden'};
const scopes=[...document.querySelectorAll('[role=dialog],.modal.show,.modal.in,dialog[open],.message-detail,.announcement-detail,.circular-detail,[data-message-detail],.offcanvas.show')].filter(shown).sort((a,b)=>(b.innerText||'').length-(a.innerText||'').length);
const scope=scopes[0];if(scope){document.querySelectorAll('[data-apdf-detail-scope]').forEach(e=>e.removeAttribute('data-apdf-detail-scope'));scope.setAttribute('data-apdf-detail-scope','1')}
const dashboardRows=[...document.querySelectorAll('a[href*="grdDashContents"],[onclick*="grdDashContents"]')].filter(shown).length;
const headingCount=(document.body.innerText.match(/(?:school diary|circular|announcement|notice)\s*[:\-]?\s*(?:[A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})/gi)||[]).length;
return {dashboard_rows:dashboardRows,message_headings:headingCount,body:document.body.innerText,url:location.href,login:[...document.querySelectorAll('input[type=password]')].some(shown),detail:[...document.querySelectorAll('h1,h2,h3,h4,.page-title,.modal-title')].some(e=>shown(e)&&/announcement details?|message details?|circular details?|school diary details?/i.test(e.innerText)),scope_text:scope?scope.innerText:'',attachments:document.querySelectorAll('a[href*=".pdf" i],iframe[src],[onclick*=".pdf" i]').length,cards:[...document.querySelectorAll('a[href*="Announcement.aspx?Id=" i],[onclick*="Announcement.aspx?Id=" i]')].filter(shown).length};
'''
def snapshot(driver):
    return driver.execute_script(SNAPSHOT_JS)

class OpenFailed(RuntimeError):
    def __init__(self,code='detail_unverified'):
        super().__init__(code);self.safe_code=code

def open_card(driver,card):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.action_chains import ActionChains
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.common.exceptions import TimeoutException
    metrics(driver,card['offset']);time.sleep(.4);before=snapshot(driver)
    origin=driver.current_window_handle;old_tabs=set(driver.window_handles)
    live=cards(driver,card['section'],card['offset'])
    candidates=[x for x in live if (card.get('url') and x.get('url')==card['url']) or (card.get('stable') and x.get('stable')==card['stable']) or (x['card']==card['card'] and norm(x['text'])==norm(card.get('text','')))]
    print(f"    OPEN locator: kind={card.get('kind','unknown')} matches={len(candidates)} exact_url={bool(card.get('url'))}",flush=True)
    def inspect(d):
        # Only inspect a new tab on the authorized portal, never treat a PDF or login as message detail.
        for h in set(d.window_handles)-old_tabs:
            d.switch_to.window(h)
            if allowed_url(d.current_url):
                current=snapshot(d)
                if detail_detect(before,current,card.get('text',''),card.get('url','')):return current
        d.switch_to.window(origin)
        if not allowed_url(d.current_url):return False
        current=snapshot(d)
        return current if detail_detect(before,current,card.get('text',''),card.get('url','')) else False
    def wait(seconds):
        try:return WebDriverWait(driver,seconds,poll_frequency=.35).until(inspect)
        except TimeoutException:return None
    def accept(result):
        print('    OPEN verified; isolated modal='+str(bool(result.get('scope_text'))),flush=True)
        return result.get('scope_text') or result['body']
    reason='locator_not_found'
    for c in candidates[:1]:
        targets=list(dict.fromkeys([c['target'],*c.get('targets',[]),c['card']]))[:5]
        for idx,selector in enumerate(targets):
            try:
                driver.switch_to.window(origin)
                el=driver.find_element(By.CSS_SELECTOR,selector)
                driver.execute_script("arguments[0].scrollIntoView({block:'center',inline:'nearest'});",el)
                try:ActionChains(driver).move_to_element(el).pause(.12).click().perform()
                except Exception:el.click()
                result=wait(4)
                if result:return accept(result)
                current=snapshot(driver)
                changed=current['url']!=before['url'] or current.get('scope_text')!=before.get('scope_text') or current['body']!=before['body']
                print(f"    CLICK {idx+1}: url_changed={current['url']!=before['url']} body_changed={current['body']!=before['body']} scope_changed={current.get('scope_text')!=before.get('scope_text')} tabs={len(set(driver.window_handles)-old_tabs)}",flush=True)
                print(f"    DETAIL route_match={detail_route(current['url'])} preview_match={evidence_match(card.get('text',''),current['body'])} dashboard_rows={current.get('dashboard_rows',0)} message_headings={current.get('message_headings',0)}",flush=True)
                reason='detail_unverified' if changed else 'click_no_transition'
                if changed:break
                if idx==0:
                    driver.execute_script('arguments[0].click()',el)
                    result=wait(3)
                    if result:return accept(result)
                    current=snapshot(driver)
                    if current['url']!=before['url'] or current['body']!=before['body'] or current.get('scope_text')!=before.get('scope_text'):
                        reason='detail_unverified';break
            except Exception as exc:
                print('    CLICK exception: '+type(exc).__name__,flush=True)
                reason='click_exception'
                try:
                    driver.switch_to.window(origin);current=snapshot(driver)
                    if current['url']!=before['url'] or current['body']!=before['body']:break
                except Exception:break
    if card.get('url') and allowed_url(card['url']):
        print('    OPEN fallback: exact source detail URL',flush=True)
        driver.switch_to.window(origin);driver.get(card['url'])
        result=wait(8)
        if result:return accept(result)
        reason='exact_url_detail_unverified'
    # Inline dashboard cards are still tracked but never silently treated as complete.
    if card.get('kind')=='inline-candidate' and reason=='click_no_transition':reason='inline_card_no_verified_detail'
    for h in set(driver.window_handles)-old_tabs:
        driver.switch_to.window(h);driver.close()
    driver.switch_to.window(origin)
    raise OpenFailed(reason)
,p.path,re.I))
    except ValueError:return False

def detail_detect(before,after,preview,expected_url=''):
    if after.get('login') or (before['body']==after['body'] and before['url']==after['url'] and before.get('scope_text')==after.get('scope_text')):return False
    if after.get('scope_text') and after.get('scope_text')!=before.get('scope_text') and evidence_match(preview,after['scope_text']):return True
    if expected_url and after['url']!=before['url'] and after['url'].split('#')[0]==expected_url.split('#')[0] and after.get('cards',0)==0 and len(norm(after['body']))>20:return True
    if after.get('detail') and not before.get('detail') and after.get('cards',0)==0 and (evidence_match(preview,after['body']) or not before.get('scope_text')):return True
    if before.get('cards',0)>after.get('cards',0) and after.get('cards',0)==0 and evidence_match(preview,after['body']):return True
    return False

SNAPSHOT_JS=r'''
const shown=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden'};
const scopes=[...document.querySelectorAll('[role=dialog],.modal.show,.modal.in,dialog[open],.message-detail,.announcement-detail,.circular-detail,[data-message-detail],.offcanvas.show')].filter(shown).sort((a,b)=>(b.innerText||'').length-(a.innerText||'').length);
const scope=scopes[0];if(scope){document.querySelectorAll('[data-apdf-detail-scope]').forEach(e=>e.removeAttribute('data-apdf-detail-scope'));scope.setAttribute('data-apdf-detail-scope','1')}
return {body:document.body.innerText,url:location.href,login:[...document.querySelectorAll('input[type=password]')].some(shown),detail:[...document.querySelectorAll('h1,h2,h3,h4,.page-title,.modal-title')].some(e=>shown(e)&&/announcement details?|message details?|circular details?|school diary details?/i.test(e.innerText)),scope_text:scope?scope.innerText:'',attachments:document.querySelectorAll('a[href*=".pdf" i],iframe[src],[onclick*=".pdf" i]').length,cards:[...document.querySelectorAll('a[href*="Announcement.aspx?Id=" i],[onclick*="Announcement.aspx?Id=" i]')].filter(shown).length};
'''
def snapshot(driver):
    return driver.execute_script(SNAPSHOT_JS)

class OpenFailed(RuntimeError):
    def __init__(self,code='detail_unverified'):
        super().__init__(code);self.safe_code=code

def open_card(driver,card):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.action_chains import ActionChains
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.common.exceptions import TimeoutException
    metrics(driver,card['offset']);time.sleep(.4);before=snapshot(driver)
    origin=driver.current_window_handle;old_tabs=set(driver.window_handles)
    live=cards(driver,card['section'],card['offset'])
    candidates=[x for x in live if (card.get('url') and x.get('url')==card['url']) or (card.get('stable') and x.get('stable')==card['stable']) or (x['card']==card['card'] and norm(x['text'])==norm(card.get('text','')))]
    print(f"    OPEN locator: kind={card.get('kind','unknown')} matches={len(candidates)} exact_url={bool(card.get('url'))}",flush=True)
    def inspect(d):
        # Only inspect a new tab on the authorized portal, never treat a PDF or login as message detail.
        for h in set(d.window_handles)-old_tabs:
            d.switch_to.window(h)
            if allowed_url(d.current_url):
                current=snapshot(d)
                if detail_detect(before,current,card.get('text',''),card.get('url','')):return current
        d.switch_to.window(origin)
        if not allowed_url(d.current_url):return False
        current=snapshot(d)
        return current if detail_detect(before,current,card.get('text',''),card.get('url','')) else False
    def wait(seconds):
        try:return WebDriverWait(driver,seconds,poll_frequency=.35).until(inspect)
        except TimeoutException:return None
    def accept(result):
        print('    OPEN verified; isolated modal='+str(bool(result.get('scope_text'))),flush=True)
        return result.get('scope_text') or result['body']
    reason='locator_not_found'
    for c in candidates[:1]:
        targets=list(dict.fromkeys([c['target'],*c.get('targets',[]),c['card']]))[:5]
        for idx,selector in enumerate(targets):
            try:
                driver.switch_to.window(origin)
                el=driver.find_element(By.CSS_SELECTOR,selector)
                driver.execute_script("arguments[0].scrollIntoView({block:'center',inline:'nearest'});",el)
                try:ActionChains(driver).move_to_element(el).pause(.12).click().perform()
                except Exception:el.click()
                result=wait(4)
                if result:return accept(result)
                current=snapshot(driver)
                changed=current['url']!=before['url'] or current.get('scope_text')!=before.get('scope_text') or current['body']!=before['body']
                print(f"    CLICK {idx+1}: url_changed={current['url']!=before['url']} body_changed={current['body']!=before['body']} scope_changed={current.get('scope_text')!=before.get('scope_text')} tabs={len(set(driver.window_handles)-old_tabs)}",flush=True)
                reason='detail_unverified' if changed else 'click_no_transition'
                if changed:break
                if idx==0:
                    driver.execute_script('arguments[0].click()',el)
                    result=wait(3)
                    if result:return accept(result)
                    current=snapshot(driver)
                    if current['url']!=before['url'] or current['body']!=before['body'] or current.get('scope_text')!=before.get('scope_text'):
                        reason='detail_unverified';break
            except Exception as exc:
                print('    CLICK exception: '+type(exc).__name__,flush=True)
                reason='click_exception'
                try:
                    driver.switch_to.window(origin);current=snapshot(driver)
                    if current['url']!=before['url'] or current['body']!=before['body']:break
                except Exception:break
    if card.get('url') and allowed_url(card['url']):
        print('    OPEN fallback: exact source detail URL',flush=True)
        driver.switch_to.window(origin);driver.get(card['url'])
        result=wait(8)
        if result:return accept(result)
        reason='exact_url_detail_unverified'
    # Inline dashboard cards are still tracked but never silently treated as complete.
    if card.get('kind')=='inline-candidate' and reason=='click_no_transition':reason='inline_card_no_verified_detail'
    for h in set(driver.window_handles)-old_tabs:
        driver.switch_to.window(h);driver.close()
    driver.switch_to.window(origin)
    raise OpenFailed(reason)
