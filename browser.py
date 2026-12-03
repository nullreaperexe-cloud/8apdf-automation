import os,time,re
from pathlib import Path
from config import START_URL,allowed_url

SECTIONS=('Dashboard','Circular','Announcement','School Diary','Homework','Classwork')

def create():
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    opt=Options()
    for flag in ('--headless=new','--no-sandbox','--disable-dev-shm-usage','--window-size=1440,1100'):opt.add_argument(flag)
    d=webdriver.Chrome(options=opt);d.set_page_load_timeout(35);d.set_script_timeout(20);return d

def login(d):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    d.get(START_URL)
    def logged(x):
        if not allowed_url(x.current_url):return False
        return not any(e.is_displayed() for e in x.find_elements(By.CSS_SELECTOR,'input[type=password]')) and bool(re.search(r'Dashboard|Circular|School Diary|Learning Planner',x.find_element(By.TAG_NAME,'body').text,re.I))
    if logged(d):return
    if not allowed_url(d.current_url):raise RuntimeError('Unexpected login origin')
    p=WebDriverWait(d,20).until(lambda x:next((e for e in x.find_elements(By.CSS_SELECTOR,'input[type=password]') if e.is_displayed()),None))
    u=next(e for e in d.find_elements(By.CSS_SELECTOR,'input:not([type]),input[type=text],input[type=email],input[type=tel]') if e.is_displayed())
    u.clear();u.send_keys(os.environ['EDUSECURE_USERNAME']);p.clear();p.send_keys(os.environ['EDUSECURE_PASSWORD'])
    buttons=d.find_elements(By.CSS_SELECTOR,'button,input[type=submit],input[type=button]')
    b=next((e for e in buttons if e.is_displayed() and re.search(r'log\s?in|sign\s?in',e.text+' '+str(e.get_attribute('value')),re.I)),None)
    if b:b.click()
    else:p.submit()
    WebDriverWait(d,25).until(logged)

def section(d,name):
    from selenium.webdriver.common.by import By
    d.get(START_URL);time.sleep(.8)
    if name=='Dashboard':return True
    aliases={'Homework':['homework','home work'],'Classwork':['classwork','class work'],'Announcement':['announcement','announcements'],'Circular':['circular','circulars'],'School Diary':['school diary']}
    for e in d.find_elements(By.CSS_SELECTOR,'a,button,[onclick],[role=button]'):
        if e.is_displayed() and e.text.strip().casefold() in aliases.get(name,[]):
            old=d.current_url;oldtext=d.find_element(By.TAG_NAME,'body').text;e.click();time.sleep(1.2)
            if not allowed_url(d.current_url):raise RuntimeError('Unexpected section origin')
            return old!=d.current_url or oldtext!=d.find_element(By.TAG_NAME,'body').text
    return False

def session(d):
    import requests
    s=requests.Session();s.trust_env=False
    for c in d.get_cookies():
        s.cookies.set(c['name'],c['value'],domain=c.get('domain'),path=c.get('path','/'),secure=c.get('secure',False))
    return s

def diagnostics(d,root,key):
    # Screenshots/DOM can contain student data. Opt-in only, local, never cached or uploaded.
    if os.getenv('LOCAL_SENSITIVE_DIAGNOSTICS')!='1' or os.getenv('GITHUB_ACTIONS')=='true':return
    p=Path(root)/'diagnostics';p.mkdir(exist_ok=True,mode=0o700)
    d.save_screenshot(str(p/(key+'.png')));(p/(key+'.html')).write_text(d.page_source)
