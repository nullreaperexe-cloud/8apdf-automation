"""Adaptive card discovery. DOM heuristics must be calibrated with a live audit."""
import re,time,json
from urllib.parse import urljoin,urlsplit,parse_qs
from metadata import norm,sha,date_of
from config import START_URL,allowed_url

CARD_JS=r'''
const visible=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&r.bottom>0&&r.top<innerHeight&&s.visibility!=='hidden'&&s.display!=='none'};
const text=e=>(e.innerText||'').trim();
const path=e=>{if(e.id)return '#'+CSS.escape(e.id);let p=[];while(e&&e!==document.body){let n=1,s=e;while(s=s.previousElementSibling)if(s.tagName===e.tagName)n++;p.unshift(e.tagName.toLowerCase()+':nth-of-type('+n+')');e=e.parentElement;}return 'body>'+p.join('>')};
const detail=e=>{for(const n of [e,...e.querySelectorAll('a[href],[onclick]')]){const v=(n.getAttribute('href')||'')+' '+(n.getAttribute('onclick')||'');const m=v.match(/(?:https?:\/\/[^\s'"<>]+\/)?(?:[\w./-]*\/)?Announcement\.aspx\?Id=[^\s'"<>);]+/i);if(m)try{return new URL(m[0].replace(/&amp;/g,'&'),location.href).href}catch{}}return ''};
const date=/\b(?:[A-Za-z]{3,9}\s+\d{1,2},\s+\d{4}|\d{1,2}[-/]\d{1,2}[-/]\d{4}|\d{4}-\d{2}-\d{2})\b/;
const type=/school diary|circular|home\s?work|class\s?work|announcement|notice|message/i;
const nodes=[...document.querySelectorAll('a[href],[onclick],button,[role=button],.card,.list-group-item,li,[data-id],tr,article,section,div')];
let out=new Map();
for(const n of nodes){if(!visible(n))continue;let u=detail(n),c=n;
 for(let p=n,i=0;p&&p!==document.body&&i<7;p=p.parentElement,i++){let t=text(p),r=p.getBoundingClientRect();if(t.length>2500||r.height>Math.max(650,innerHeight*.95))break;if(t.length>=8&&(date.test(t)||type.test(t)||u)&&r.width>=100){if(p.querySelectorAll('a[href*="Announcement.aspx?Id="]').length>1)break;c=p;if(date.test(t)&&type.test(t))break;}}
 let t=text(c);u=u||detail(c);if(!t||(!u&&(!date.test(t)||!type.test(t))))continue;
 const cp=path(c);const hit=c.querySelector('a[href*="Announcement.aspx?Id="],[onclick*="Announcement.aspx?Id="]')||c.closest('a,button,[onclick]')||c.querySelector('a,button,[onclick]')||c;const target=path(hit);const r=c.getBoundingClientRect();
 const stable=c.getAttribute('data-id')||n.getAttribute('data-id')||'';
 if(!out.has(cp)||u)out.set(cp,{text:t,url:u,card:cp,target:target,stable:stable,y:r.top});
}
return [...out.values()].sort((a,b)=>a.y-b.y);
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

def detail_detect(before,after,preview):
    if before['body']==after['body'] and before['url']==after['url']: return False
    if after.get('login'): return False
    # URL changes alone do not prove a message opened.
    known=norm(preview).casefold(); body=norm(after['body']).casefold()
    phrase=known[:min(70,len(known))]
    return bool((after.get('detail') and (not before.get('detail') or after['body']!=before['body'])) or (after.get('attachments',0)>before.get('attachments',0) and phrase and phrase in body) or (after['url']!=before['url'] and re.search(r'announcement\.aspx\?id=',after['url'],re.I) and len(body)>20) or (before.get('cards',0)>after.get('cards',0) and phrase and phrase in body and body!=norm(before['body']).casefold()))

def snapshot(driver):
    d=driver.execute_script(r'''return {body:document.body.innerText,url:location.href,login:!!document.querySelector('input[type=password]'),detail:[...document.querySelectorAll('h1,h2,h3,h4,.page-title,.modal-title')].some(e=>/announcement details?|message details?|circular details?|school diary details?/i.test(e.innerText)),attachments:document.querySelectorAll('a[href*=".pdf" i],iframe[src], [onclick*=".pdf" i]').length,cards:document.querySelectorAll('a[href*="Announcement.aspx?Id="]').length}''');return d

def open_card(driver,card):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    metrics(driver,card['offset']);time.sleep(.6); before=snapshot(driver)
    live=cards(driver,card['section'],card['offset'])
    candidates=[x for x in live if (card.get('url') and x.get('url')==card['url']) or (card.get('stable') and x.get('stable')==card['stable']) or (x['card']==card['card'] and norm(x['text'])==norm(card.get('text','')))]
    def wait():
        return WebDriverWait(driver,7).until(lambda d: detail_detect(before,snapshot(d),card.get('text','')))
    for c in candidates[:1]:
        for selector,js in [(c['target'],False),(c['card'],False),(c['card'],True)]:
            try:
                el=driver.find_element(By.CSS_SELECTOR,selector)
                if js: driver.execute_script('arguments[0].click()',el)
                else:
                    from selenium.webdriver.common.action_chains import ActionChains
                    try:ActionChains(driver).move_to_element(el).pause(.12).click().perform()
                    except Exception:el.click()
                if wait(): 
                    print('    OPEN verified after click',flush=True)
                    return snapshot(driver)['body']
            except Exception:
                # Never click a different card after navigation or a rerender.
                if snapshot(driver)['url']!=before['url'] or snapshot(driver)['body']!=before['body']: break
    if card.get('url') and allowed_url(card['url']):
        print('    OPEN fallback: exact source detail URL',flush=True)
        driver.get(card['url'])
        try:
            if wait(): return snapshot(driver)['body']
        except Exception: pass
    raise OpenFailed('Unable to verify message detail')
