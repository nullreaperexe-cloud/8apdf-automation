"""Per-record, append-only private Drive backup, independent of Supabase writes."""
import os,json,re,uuid,time,hashlib,requests
from metadata import private,sha
from pdf_pipeline import download,validate_pdf,pdf_text

API='https://www.googleapis.com/drive/v3/files'
UPLOAD='https://www.googleapis.com/upload/drive/v3/files'
_CACHE=None
class BackupError(RuntimeError):
    def __init__(self,code):super().__init__(code);self.safe_code=code

def enabled():return os.getenv('GDRIVE_BACKUP_ENABLED','0')=='1'
def configuration():
    raw=os.getenv('GDRIVE_BACKUP_OAUTH_JSON','').strip()
    try:cfg=json.loads(raw) if raw else {}
    except ValueError:cfg={}
    if not isinstance(cfg,dict):cfg={}
    nested=cfg.get('installed') or cfg.get('web') or {}
    if isinstance(nested,dict):cfg={**cfg,**nested}
    creds={k:os.getenv('GDRIVE_BACKUP_'+k.upper(),'').strip() or cfg.get(k) for k in ('client_id','client_secret','refresh_token')}
    folder=os.getenv('GDRIVE_BACKUP_FOLDER_ID','').strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{5,200}',folder) or not all(creds.values()):
        raise BackupError('drive_configuration_missing')
    return folder,creds

def safe_row(kind,record):
    # Never archive raw authenticated pages, private names, session cookies or original notices.
    keys=('id','title','description','subject','pdf_url','source_date','order','created_at') if kind=='pdf' else ('id','source_message_id','title','description','subject','category','message_date','created_at','has_attachment','attachment_url','priority','ai_status','ai_model','published')
    row={k:record[k] for k in keys if k in record}
    if not row.get('id') or not row.get('title') or not row.get('description'):
        raise BackupError('drive_record_metadata_missing')
    if record.get('published') is False or private(row.get('title'),row.get('description'),record.get('original_message','')):
        raise BackupError('drive_private_or_unpublished_record')
    return row

def encoded(row):return json.dumps(row,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')
def qvalue(s):return str(s).replace('\\','\\\\').replace("'","\\'")

class Drive:
    def __init__(self):
        self.root,creds=configuration()
        with requests.post('https://oauth2.googleapis.com/token',data={**creds,'grant_type':'refresh_token'},timeout=(8,20),allow_redirects=False) as r:
            if not r.ok:raise BackupError('drive_oauth_http_'+str(r.status_code))
            result=r.json();self.token=result.get('access_token');self.expires=time.monotonic()+int(result.get('expires_in',3600))-90
        if not self.token:raise BackupError('drive_oauth_token_missing')
        self.headers={'Authorization':'Bearer '+self.token}
        self.folders={}
    def health(self):
        info=self.request('GET',API+'/'+self.root,params={'fields':'id,mimeType,trashed,capabilities(canAddChildren)','supportsAllDrives':'true'})
        if info.get('mimeType')!='application/vnd.google-apps.folder' or info.get('trashed') is True or info.get('capabilities',{}).get('canAddChildren') is False:
            raise BackupError('drive_folder_not_writable')
        return True
    def request(self,method,url,**kwargs):
        headers={**self.headers,**kwargs.pop('headers',{})}
        with requests.request(method,url,headers=headers,timeout=(8,60),allow_redirects=False,**kwargs) as r:
            if not r.ok:raise BackupError('drive_http_'+str(r.status_code))
            return r.json()
    def lookup(self,parent,name):
        rows=[];page=None
        while True:
            params={'q':"'"+qvalue(parent)+"' in parents and name = '"+qvalue(name)+"' and trashed = false",'fields':'nextPageToken,files(id,name,mimeType,md5Checksum,size)','pageSize':100,'supportsAllDrives':'true','includeItemsFromAllDrives':'true'}
            if page:params['pageToken']=page
            result=self.request('GET',API,params=params)
            rows.extend(result.get('files',[]));page=result.get('nextPageToken')
            if not page:return rows
    def folder(self,name):
        if name in self.folders:return self.folders[name]
        for row in self.lookup(self.root,name):
            if row.get('mimeType')=='application/vnd.google-apps.folder':
                self.folders[name]=row['id'];return row['id']
        row=self.request('POST',API,params={'fields':'id','supportsAllDrives':'true'},json={'name':name,'mimeType':'application/vnd.google-apps.folder','parents':[self.root]})
        if not row.get('id'):raise BackupError('drive_folder_not_confirmed')
        self.folders[name]=row['id'];return row['id']
    def put(self,parent,name,data,mime):
        # Immutable content-addressed files. A prior interrupted upload is checked before retry.
        md5=hashlib.md5(data).hexdigest()
        def existing():
            return next((r for r in self.lookup(parent,name) if r.get('md5Checksum')==md5 and r.get('id')),None)
        old=existing()
        if old:return old['id']
        if self.lookup(parent,name):raise BackupError('drive_name_content_conflict')
        boundary=uuid.uuid4().hex;b=boundary.encode()
        meta=encoded({'name':name,'parents':[parent]})
        body=b'--'+b+b'\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n'+meta+b'\r\n--'+b+b'\r\nContent-Type: '+mime.encode()+b'\r\n\r\n'+data+b'\r\n--'+b+b'--\r\n'
        try:
            row=self.request('POST',UPLOAD,params={'uploadType':'multipart','fields':'id,md5Checksum','supportsAllDrives':'true'},headers={'Content-Type':'multipart/related; boundary='+boundary},data=body)
        except (requests.RequestException,BackupError):
            old=existing()
            if old:return old['id']
            raise
        if row.get('id') and row.get('md5Checksum')==md5:return row['id']
        old=existing()
        if old:return old['id']
        raise BackupError('drive_file_not_confirmed')

def client():
    global _CACHE
    if _CACHE is None or time.monotonic()>=_CACHE.expires:
        new=Drive();new.health();_CACHE=new
    return _CACHE

def save_record(kind,record,state,data=None,session=None):
    row=safe_row(kind,record)
    marker='drive-v1:'+kind+':'+str(row['id'])
    fingerprint=sha(encoded(row))
    if state.data['sync_cursor'].get(marker)==fingerprint:return False
    d=client()
    if kind=='pdf':
        if data is None:
            if session is None:raise BackupError('drive_pdf_session_required')
            _,data,_=download(session,row['pdf_url'])
        digest=validate_pdf(data)
        evidence=pdf_text(data)
        if not evidence.strip() or private(evidence):raise BackupError('drive_pdf_requires_privacy_review')
        pdf_id=d.put(d.folder('PDFs'),digest+'.pdf',data,'application/pdf')
        row['backup_pdf_id']=pdf_id;row['sha256']=digest
    # Record metadata is append-only, versioned on content changes.
    suffix=sha(encoded(row))
    d.put(d.folder('Announcements' if kind=='announcement' else 'Material metadata'),sha(str(row['id']))[:24]+'-'+suffix+'.json',encoded(row),'application/json')
    state.set('sync_cursor',marker,fingerprint)
    return True

def confirmed(kind,record,state,queue,report,data=None,session=None,force=False):
    if not enabled():return
    ident=record.get('id')
    if not ident:return
    key='drive-'+kind+'-'+sha(str(ident))
    pending=state.data['retry_queue'].get(key)
    if pending and not force and pending.get('next_attempt',0)>time.time():return
    try:
        if save_record(kind,record,state,data,session):
            report.inc('drive_backed_up')
            print('    [OK] DRIVE | '+kind.upper()+' backed up',flush=True)
        queue.clear(key)
    except Exception as exc:
        queue.fail(key,'drive_backup',exc,{'kind':kind,'record_id':ident})
        report.inc('drive_backup_failed')
        report.warn('drive_backup_pending:'+getattr(exc,'safe_code',type(exc).__name__))
        print('    [RETRY] DRIVE | '+getattr(exc,'safe_code',type(exc).__name__),flush=True)

def retry(row,gateway,state,queue,report,session):
    source=row.get('source') or {};kind=source.get('kind');ident=source.get('record_id')
    if kind not in ('pdf','announcement') or not ident:return
    record=next((r for r in gateway.rows[kind] if r.get('id')==ident),None)
    if record is None:
        queue.fail(row['identity'],'drive_backup',BackupError('drive_source_record_missing'),source)
        return
    confirmed(kind,record,state,queue,report,session=session,force=True)
