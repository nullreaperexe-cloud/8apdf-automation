import re,time
from urllib.parse import urljoin
from config import allowed_url

DOM=r'''
const root=document.querySelector('[data-apdf-detail-scope]')||document;
const nodes=[...root.querySelectorAll('a[href],button,[onclick],iframe[src],embed[src],object[data],[data-url],[data-href]')];
const path=e=>{if(e.id)return '#'+CSS.escape(e.id);let p=[];while(e&&e!==document.body){let n=1,s=e;while(s=s.previousElementSibling)if(s.tagName===e.tagName)n++;p.unshift(e.tagName.toLowerCase()+':nth-of-type('+n+')');e=e.parentElement;}return 'body>'+p.join('>')};
return nodes.filter(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden'}).map(e=>({selector:path(e),label:[e.innerText,e.title,e.getAttribute('aria-label'),e.getAttribute('value'),...Array.from(e.querySelectorAll('img')).map(i=>i.alt||i.title||'')].filter(Boolean).join(' ').trim(),attrs:['href','src','data','data-url','data-href','onclick'].map(a=>e.getAttribute(a)||''),tag:e.tagName}));
'''
EXT=r'\.(?:pdf|docx?|xlsx?|pptx?|zip|jpe?g|png|mp4|txt)(?:[?#]|$)'

def candidates(nodes,base):
    found={}
    for n in nodes:
        label=n.get('label',''); attrs=n.get('attrs',[]); raw=' '.join(attrs)
        indicated=bool(re.search(r'attach(?:ment)?|download|\.pdf\b|view file|open file',label+' '+raw,re.I))
        urls=[]
        for v in attrs:
            if not v: continue
            if re.match(r'^(https?://|/|\.\.?/|data:|blob:)',v,re.I) and not re.search(r'[\s\'\"]',v): urls.append(urljoin(base,v))
            elif re.search(EXT,v,re.I) and not any(c in v for c in "()'\" "): urls.append(urljoin(base,v))
            for x in re.findall(r'[\'\"]([^\'\"]+)[\'\"]',v):
                if re.search(EXT,x,re.I) or (indicated and re.match(r'https?://|/|\.\.?/',x)): urls.append(urljoin(base,x))
        direct=[u for u in urls if indicated or re.search(EXT,u,re.I)]
        if direct:
            for url in direct: found[url]={'url':url,'selector':n['selector'],'label':label}
        elif indicated: found['click:'+n['selector']]={'url':'','selector':n['selector'],'label':label}
    return list(found.values())

def extract(driver):
    return candidates(driver.execute_script(DOM),driver.current_url)

def resolve_click(driver,item):
    from selenium.webdriver.common.by import By
    before=driver.current_url; handle=driver.current_window_handle; old=set(driver.window_handles)
    el=driver.find_element(By.CSS_SELECTOR,item['selector'])
    driver.execute_script("arguments[0].scrollIntoView({block:'center'});",el)
    el.click()
    try:
        for _ in range(20):
            for h in set(driver.window_handles)-old:
                driver.switch_to.window(h); u=driver.current_url
                if u not in ('about:blank','data:,'): return u
            driver.switch_to.window(handle)
            if driver.current_url!=before: return driver.current_url
            for a in extract(driver):
                if a['url'] and a['selector']==item['selector']:return a['url']
            for frame_url in driver.execute_script("return [...document.querySelectorAll('iframe[src],embed[src],object[data]')].map(e=>e.src||e.data||'')"):
                if allowed_url(frame_url) and re.search(r'\.pdf(?:[?#]|$)',frame_url,re.I):return frame_url
            time.sleep(.4)
        return ''
    finally:
        for h in set(driver.window_handles)-old:
            driver.switch_to.window(h);driver.close()
        driver.switch_to.window(handle)
        if driver.current_url!=before: driver.back();time.sleep(.5)
