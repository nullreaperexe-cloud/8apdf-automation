"""Per-record, append-only private Drive backup, independent of Supabase writes."""
import os,json,re,uuid,time,hashlib,requests
from metadata import private,sha
from pdf_pipeline import download,validate_pdf,pdf_text
from config import allowed_url,SUPABASE_HOST,MAX_BYTES
from urllib.parse import urlsplit,urljoin
from backup_budget import Budget,GuardError
_BUDGET=Budget()
_DRY_RUN=False
_VERSION_UNKNOWN=0

def begin_cycle(dry=False):
    global _BUDGET,_DRY_RUN,_VERSION_UNKNOWN
    _BUDGET=Budget();_DRY_RUN=dry;_VERSION_UNKNOWN=0
    if _CACHE is not None:_CACHE.indexes.clear()

def summary(report):
    report.data.update(drive_pdf_downloaded=_BUDGET.files,drive_pdf_download_bytes=_BUDGET.received,drive_pdf_planned=_BUDGET.planned_files,drive_pdf_planned_bytes=_BUDGET.planned_bytes,drive_guard_stops=_BUDGET.stops,drive_version_unverified=_VERSION_UNKNOWN)
    print("[DRIVE] PDF bytes downloaded: %d | downloads %d | planned %d | planned bytes %d | guard stops %d | unknown version %d"%(_BUDGET.received,_BUDGET.files,_BUDGET.planned_files,_BUDGET.planned_bytes,_BUDGET.stops,_VERSION_UNKNOWN),flush=True)

API='https://www.googleapis.com/drive/v3/files'
UPLOAD='https://www.googleapis.com/upload/drive/v3/files'
_CACHE=None
_AUTH_FAILURE=None
_AUTH_RETRY_AT=0
OAUTH_CODES=frozenset({'invalid_grant','invalid_client','unauthorized_client','invalid_request','access_denied','temporarily_unavailable','unsupported_grant_type','invalid_scope'})
class BackupError(RuntimeError):
    def __init__(self,code):super().__init__(code);self.safe_code=code

def enabled():return os.getenv('GDRIVE_BACKUP_ENABLED','0')=='1'
def credential_sets():
    """Prefer complete packed credentials, then a complete independent legacy set."""
    keys=('client_id','client_secret','refresh_token')
    def normalize(value):
        return {k:(value.get(k).strip() if isinstance(value.get(k),str) else '') for k in keys}
    split=normalize({k:os.getenv('GDRIVE_BACKUP_'+k.upper(),'') for k in keys})
    raw=os.getenv('GDRIVE_BACKUP_OAUTH_JSON','').strip()
    packed={}
    if raw:
        try:
            cfg=json.loads(raw)
            if isinstance(cfg,dict):
                nested=cfg.get('web') or cfg.get('installed') or cfg
                if isinstance(nested,dict):
                    packed=normalize({**nested,'refresh_token':cfg.get('refresh_token') or nested.get('refresh_token')})
        except (ValueError,TypeError):pass
    candidates=[]
    if packed and all(packed.values()):candidates.append(('packed',packed))
    if all(split.values()) and not any(v==split for _,v in candidates):candidates.append(('separate',split))
    # Standard Google client download has no refresh token. Only combine when
    # separate client values are absent or agree with that downloaded client.
    if packed and packed['client_id'] and packed['client_secret'] and not packed['refresh_token'] and split['refresh_token']:
        if all(not split[k] or split[k]==packed[k] for k in ('client_id','client_secret')):
            combined={**packed,'refresh_token':split['refresh_token']}
            if not any(v==combined for _,v in candidates):candidates.append(('client_json_and_token',combined))
    if not candidates:raise BackupError('drive_oauth_credentials_incomplete')
    return candidates

def configuration():
    folder=os.getenv('GDRIVE_BACKUP_FOLDER_ID','').strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{5,200}',folder):raise BackupError('drive_folder_id_invalid')
    return folder,credential_sets()

def refresh_access(candidates):
    last=None
    for source,creds in candidates:
        with requests.post('https://oauth2.googleapis.com/token',data={**creds,'grant_type':'refresh_token'},timeout=(8,20),allow_redirects=False) as r:
            if r.ok:
                result=r.json()
                if not isinstance(result,dict) or not result.get('access_token'):raise BackupError('drive_oauth_token_missing')
                print('Google Drive OAuth verified | '+source,flush=True)
                return result
            try:
                body=r.json()
                code=body.get('error') if isinstance(body,dict) else None
            except (ValueError,TypeError):code=None
            safe=code if isinstance(code,str) and code in OAUTH_CODES else 'http_'+str(r.status_code)
            last=BackupError('drive_oauth_'+safe)
            # Alternative credential sets can repair a mismatched or stale tuple.
            # Do not retry rate limits or server failures with more credentials.
            if r.status_code not in (400,401) or safe in ('temporarily_unavailable','access_denied'):raise last
    raise last or BackupError('drive_oauth_credentials_incomplete')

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
        self.root,candidates=configuration()
        result=refresh_access(candidates)
        self.token=result.get('access_token');self.expires=time.monotonic()+int(result.get('expires_in',3600))-90
        if not self.token:raise BackupError('drive_oauth_token_missing')
        self.headers={'Authorization':'Bearer '+self.token}
        self.folders={};self.indexes={}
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
    def index(self,parent):
        # One paginated, authoritative inventory per folder per cycle.
        if parent in self.indexes:return self.indexes[parent]
        rows=[];page=None
        while True:
            params={'q':"'"+qvalue(parent)+"' in parents and trashed = false",'fields':'nextPageToken,files(id,name,mimeType,md5Checksum,size)','pageSize':1000,'supportsAllDrives':'true','includeItemsFromAllDrives':'true'}
            if page:params['pageToken']=page
            result=self.request('GET',API,params=params)
            rows.extend(result.get('files',[]));page=result.get('nextPageToken')
            if not page:break
        self.indexes[parent]=rows
        return rows
    def read_manifest(self,file_id):
        return self.request('GET',API+'/'+file_id,params={'alt':'media','supportsAllDrives':'true'})
    def remember(self,parent,row):
        if parent in self.indexes and not any(x.get('id')==row.get('id') for x in self.indexes[parent]):
            self.indexes[parent].append(row)
    def folder(self,name):
        if name in self.folders:return self.folders[name]
        for row in self.lookup(self.root,name):
            if row.get('mimeType')=='application/vnd.google-apps.folder':
                self.folders[name]=row['id'];return row['id']
        if _DRY_RUN:raise BackupError('drive_dry_run_folder_missing')
        row=self.request('POST',API,params={'fields':'id','supportsAllDrives':'true'},json={'name':name,'mimeType':'application/vnd.google-apps.folder','parents':[self.root]})
        if not row.get('id'):raise BackupError('drive_folder_not_confirmed')
        self.folders[name]=row['id'];return row['id']
    def put(self,parent,name,data,mime):
        # Immutable content-addressed files. A prior interrupted upload is checked before retry.
        if _DRY_RUN:raise BackupError('drive_dry_run_write_blocked')
        md5=hashlib.md5(data).hexdigest()
        def existing():
            return next((r for r in self.lookup(parent,name) if r.get('md5Checksum')==md5 and r.get('id')),None)
        old=existing()
        if old:
            self.remember(parent,old);return old['id']
        if self.lookup(parent,name):raise BackupError('drive_name_content_conflict')
        boundary=uuid.uuid4().hex;b=boundary.encode()
        meta=encoded({'name':name,'parents':[parent]})
        body=b'--'+b+b'\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n'+meta+b'\r\n--'+b+b'\r\nContent-Type: '+mime.encode()+b'\r\n\r\n'+data+b'\r\n--'+b+b'--\r\n'
        try:
            row=self.request('POST',UPLOAD,params={'uploadType':'multipart','fields':'id,md5Checksum','supportsAllDrives':'true'},headers={'Content-Type':'multipart/related; boundary='+boundary},data=body)
        except (requests.RequestException,BackupError):
            old=existing()
            if old:
                self.remember(parent,old);return old['id']
            raise
        if row.get('id') and row.get('md5Checksum')==md5:
            self.remember(parent,{**row,'name':name,'mimeType':mime});return row['id']
        old=existing()
        if old:
            self.remember(parent,old);return old['id']
        raise BackupError('drive_file_not_confirmed')

def client():
    global _CACHE,_AUTH_FAILURE,_AUTH_RETRY_AT
    if _CACHE is not None and time.monotonic()<_CACHE.expires:return _CACHE
    if _AUTH_FAILURE and time.monotonic()<_AUTH_RETRY_AT:raise BackupError(_AUTH_FAILURE)
    try:
        new=Drive();new.health();_CACHE=new;_AUTH_FAILURE=None;_AUTH_RETRY_AT=0
        return new
    except BackupError as exc:
        _AUTH_FAILURE=exc.safe_code;_AUTH_RETRY_AT=time.monotonic()+300
        raise

def public_pdf_url(url):
    try:
        p=urlsplit(url)
        return p.scheme=='https' and not p.username and not p.password and p.port in (None,443) and (
            (p.hostname in ('www.8apdf.me','8apdf.me') and p.path.startswith('/assets/study-pdfs/') and not p.query and not p.fragment) or
            p.hostname in ('www.image2url.com','image2url.com'))
    except ValueError:return False

def known_checksum(record):
    value=record.get('file_checksum') or record.get('checksum') or record.get('sha256')
    return value.lower() if isinstance(value,str) and re.fullmatch(r'[0-9a-fA-F]{64}',value) else None

def source_version(record,session):
    """Only bounded HEAD, never fetch from Supabase Storage for backup."""
    url=record['pdf_url']
    try:
        if urlsplit(url).hostname==SUPABASE_HOST:return None
    except ValueError:return None
    policy=allowed_url if allowed_url(url) else public_pdf_url
    if not policy(url):return None
    if policy is allowed_url and session is None:return None
    public=None
    try:
        if policy is public_pdf_url:
            public=requests.Session();public.trust_env=False;session=public
        for _ in range(8):
            if not policy(url):return None
            with session.head(url,timeout=(5,10),allow_redirects=False,headers={'Accept-Encoding':'identity'}) as r:
                if r.is_redirect:
                    url=urljoin(url,r.headers['Location']);continue
                if not r.ok:return None
                size=int(r.headers.get('Content-Length','0') or 0)
                if size<=0 or size>MAX_BYTES or r.headers.get('Content-Encoding','identity').lower()!='identity':return None
                etag=r.headers.get('ETag','').strip()
                version=sha(encoded({'etag':etag,'size':size})) if etag and not etag.startswith('W/') else None
                return {'size':size,'version':version,'etag':etag.strip('"') if version else None}
    except (requests.RequestException,ValueError,KeyError):return None
    finally:
        if public is not None:public.close()
    return None

def source_pdf(record,session,drive,version):
    url=record['pdf_url']
    if urlsplit(url).hostname==SUPABASE_HOST:
        raise BackupError('drive_supabase_pdf_download_blocked')
    if not version:raise BackupError('drive_pdf_size_unknown_or_too_large')
    _BUDGET.reserve(drive,version['size'],pdf_source_fingerprint(record),dry=_DRY_RUN)
    if _DRY_RUN:raise BackupError('drive_dry_run_planned')
    kwargs={'limit':version['size'],'expected_size':version['size'],'on_chunk':_BUDGET.read}
    if allowed_url(url):
        if session is None:raise BackupError('drive_pdf_session_required')
        data=download(session,url,**kwargs)[1]
    elif public_pdf_url(url):
        # Never attach school cookies to external public file hosts.
        with requests.Session() as public:
            public.trust_env=False
            data=download(public,url,policy=public_pdf_url,**kwargs)[1]
    else:raise BackupError('drive_pdf_host_not_approved')
    _BUDGET.files+=1
    return data

def md5(data):return hashlib.md5(data).hexdigest()
def find_file(rows,name,checksum=None):
    return next((r for r in rows if r.get('name')==name and r.get('id') and r.get('md5Checksum') and (checksum is None or r['md5Checksum']==checksum)),None)

def pdf_source_fingerprint(record):
    return sha(encoded({'url':record.get('pdf_url'),'checksum':known_checksum(record)}))

def privacy_review_marker(record):
    # Permanent per-record hold, no automatic expiration or private text.
    fingerprint=sha(str(record['id']))
    payload=encoded({'reason':'drive_pdf_requires_privacy_review','record_hash':fingerprint})
    return 'privacy-review-v2-'+fingerprint+'.json',payload

MANUAL_REVIEW_IDS=frozenset(('17896330-30fb-4ff1-a205-cd1f4a806b6b','afe49c4e-fa54-4b83-be70-9aa54f8250bb')) # Verified privacy-review flags, never automatically released.

def review_pending(index,record):
    if str(record.get('id')) in MANUAL_REVIEW_IDS:return True
    name,payload=privacy_review_marker(record)
    if find_file(index,name,md5(payload)):return True
    # Existing 7-day v1 markers remain manual holds, even after the old window.
    old=sha(encoded({'url':record.get('pdf_url'),'checksum':record.get('file_checksum') or record.get('checksum') or record.get('sha256')}))
    legacy='privacy-review-v1-'+old+'-'
    return any(str(r.get('name','')).startswith(legacy) and r.get('id') and r.get('md5Checksum') for r in index)

def save_record(kind,record,state,data=None,session=None):
    """Verify remote binary first; never download an already verified version."""
    global _VERSION_UNKNOWN
    row=safe_row(kind,record)
    marker='drive-v2:'+kind+':'+str(row['id'])
    fingerprint=sha(encoded(row));prefix=sha(str(row['id']))[:24]+'-'
    d=client()
    parent=d.folder('Announcements' if kind=='announcement' else 'Material metadata')
    index=d.index(parent)
    if kind=='announcement':
        payload=encoded(row);name=prefix+sha(payload)+'.json'
        if find_file(index,name,md5(payload)):return False
        if _DRY_RUN:raise BackupError('drive_dry_run_metadata_only')
        d.put(parent,name,payload,'application/json')
        return True
    pdf_folder=d.folder('PDFs');pdf_index=d.index(pdf_folder)
    if state.data['sync_cursor'].get('drive-privacy-hold:'+sha(str(row['id']))) or review_pending(index,record):raise BackupError('drive_pdf_requires_privacy_review')
    checksum=known_checksum(record)
    # Compare source version without bytes. HEAD is never sent to Supabase.
    version=None if checksum else source_version(record,session)
    def remember(name,payload,binary):
        if not _DRY_RUN:state.set('sync_cursor',marker,{'fingerprint':fingerprint,'manifest':name,'manifest_md5':md5(payload),'pdf_name':binary['name'],'pdf_md5':binary['md5Checksum'],'pdf_id':binary['id']})
    def write_manifest(binary,digest,source):
        manifest={**row,'backup_pdf_id':binary['id'],'sha256':digest,'pdf_md5':binary['md5Checksum']}
        if source:manifest['source_version']=source
        payload=encoded(manifest);name=prefix+sha(payload)+'.json'
        if not _DRY_RUN and not find_file(index,name,md5(payload)):d.put(parent,name,payload,'application/json')
        remember(name,payload,binary)
    # Strong checksum from authoritative inventory identifies the exact binary.
    if checksum:
        binary=find_file(pdf_index,checksum+'.pdf')
        if binary:
            write_manifest(binary,checksum,version);return False
    # Current and historical manifests: metadata-only edits do not re-download.
    previous=state.data['sync_cursor'].get(marker,{})
    candidates=[x for x in index if str(x.get('name','')).startswith(prefix) and str(x.get('name','')).endswith('.json') and x.get('id')]
    candidates.sort(key=lambda x:x.get('name')!=previous.get('manifest'))
    for item in candidates:
        name=item['name']
        try:manifest=d.read_manifest(item['id'])
        except BackupError as exc:
            if exc.safe_code=='drive_http_404':continue
            raise
        if not isinstance(manifest,dict) or item.get('md5Checksum')!=md5(encoded(manifest)):continue
        digest=manifest.get('sha256')
        if not isinstance(digest,str) or not re.fullmatch(r'[a-f0-9]{64}',digest):continue
        if checksum and checksum!=digest:continue
        if manifest.get('id')!=row['id'] or manifest.get('pdf_url')!=row.get('pdf_url'):continue
        binary=find_file(pdf_index,digest+'.pdf',manifest.get('pdf_md5'))
        if not binary or binary['id']!=manifest.get('backup_pdf_id'):continue
        if data is not None and validate_pdf(data)!=digest:continue
        prior=manifest.get('source_version') or {}
        if not checksum and data is None:
            if version and prior.get('version') and version.get('version')!=prior.get('version'):continue
            if version and prior.get('size') and version['size']!=prior['size']:continue
            if version and binary.get('size') and version['size']!=int(binary['size']):continue
            # Legacy manifests lack a verified source validator. Do not label
            # an unverified version as current or fetch bytes merely to check.
            if not version or (not prior.get('version') and version.get('etag')!=binary.get('md5Checksum')):
                _VERSION_UNKNOWN+=1
                write_manifest(binary,digest,prior or None);return False
        write_manifest(binary,digest,version or prior or None);return False
    if data is None:
        if checksum:version=source_version(record,session)
        data=source_pdf(record,session,d,version)
    elif _DRY_RUN:raise BackupError('drive_dry_run_write_blocked')
    digest=validate_pdf(data)
    if checksum and digest!=checksum:raise BackupError('drive_pdf_checksum_changed')
    evidence=pdf_text(data)
    if not evidence.strip() or private(evidence):
        review_name,review_payload=privacy_review_marker(record)
        state.set('sync_cursor','drive-privacy-hold:'+sha(str(row['id'])),True)
        try:
            if not find_file(index,review_name,md5(review_payload)):d.put(parent,review_name,review_payload,'application/json')
        except (BackupError,requests.RequestException):
            print('[DRIVE] Privacy hold marker not confirmed',flush=True)
        raise BackupError('drive_pdf_requires_privacy_review')
    pdf_name=digest+'.pdf';pdf_checksum=md5(data)
    binary=find_file(pdf_index,pdf_name,pdf_checksum)
    if not binary:
        pdf_id=d.put(pdf_folder,pdf_name,data,'application/pdf')
        binary={'id':pdf_id,'name':pdf_name,'md5Checksum':pdf_checksum}
    write_manifest(binary,digest,version)
    return True

def reconcile(gateway,state,queue,report,session,budget_seconds=90):
    """Compare saved website records against Drive, without touching AI or EduSecure discovery."""
    if not enabled():return
    try:client()
    except Exception as exc:
        report.warn('drive_reconcile_unavailable:'+getattr(exc,'safe_code',type(exc).__name__))
        print('[DRIVE] Inventory unavailable | '+getattr(exc,'safe_code',type(exc).__name__),flush=True);return
    rows=[(kind,row) for kind in ('announcement','pdf') for row in sorted(gateway.rows[kind],key=lambda r:str(r.get('id',''))) if row.get('id')]
    if not rows:return
    cursor=state.data['sync_cursor'].get('drive_inventory_cursor',0)
    start=(cursor if type(cursor) is int else 0)%len(rows)
    deadline=time.monotonic()+budget_seconds
    checked=0
    for offset in range(len(rows)):
        if offset and time.monotonic()>=deadline:break
        pos=(start+offset)%len(rows);kind,row=rows[pos]
        try:safe_row(kind,row)
        except BackupError:
            report.inc('drive_skipped_private_or_incomplete')
        else:
            confirmed(kind,row,state,queue,report,session=session)
        checked+=1
        if not _DRY_RUN:state.set('sync_cursor','drive_inventory_cursor',(pos+1)%len(rows))
    print(f'[DRIVE] Website inventory checked: {checked}/{len(rows)} | present {report.data["drive_already_present"]} | restored {report.data["drive_backed_up"]} | pending {report.data["drive_backup_failed"]}',flush=True)

def confirmed(kind,record,state,queue,report,data=None,session=None,force=False):
    if not enabled():return
    ident=record.get('id')
    if not ident:return
    key='drive-'+kind+'-'+sha(str(ident))
    pending=state.data['retry_queue'].get(key)
    source={'kind':kind,'record_id':ident}
    if kind=='pdf':source['source_fingerprint']=pdf_source_fingerprint(record)
    same_source=not pending or kind!='pdf' or pending.get('source',{}).get('source_fingerprint')==source['source_fingerprint']
    if pending and pending.get('error_message')=='drive_pdf_requires_privacy_review':
        report.inc('drive_backup_failed');return
    if not _DRY_RUN and pending and same_source and data is None and not force and pending.get('next_attempt',0)>time.time():return
    try:
        report.inc('drive_records_checked')
        if save_record(kind,record,state,data,session):
            report.inc('drive_backed_up')
            print('    [OK] DRIVE | '+kind.upper()+' backed up',flush=True)
        else:
            report.inc('drive_already_present')
            print('    [SKIP] DRIVE | '+kind.upper()+' already present',flush=True)
        if not _DRY_RUN:queue.clear(key)
    except Exception as exc:
        if getattr(exc,'safe_code',None) in ('drive_dry_run_planned','drive_dry_run_metadata_only'):return
        if not _DRY_RUN:queue.fail(key,'drive_backup',exc,source,permanent=getattr(exc,'safe_code',None)=='drive_pdf_requires_privacy_review')
        report.inc('drive_backup_failed')
        report.warn('drive_backup_pending:'+getattr(exc,'safe_code',type(exc).__name__))
        # Avoid printing the same authentication error for every school record.
        if not pending or pending.get('error_message')!=getattr(exc,'safe_code',None):
            print('    [RETRY] DRIVE | '+getattr(exc,'safe_code',type(exc).__name__),flush=True)

def retry(row,gateway,state,queue,report,session):
    source=row.get('source') or {};kind=source.get('kind');ident=source.get('record_id')
    if kind not in ('pdf','announcement') or not ident:return
    record=next((r for r in gateway.rows[kind] if r.get('id')==ident),None)
    if record is None:
        queue.fail(row['identity'],'drive_backup',BackupError('drive_source_record_missing'),source)
        return
    confirmed(kind,record,state,queue,report,session=session,force=True)
