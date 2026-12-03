"""Optional append-only Drive backup, isolated from publication."""
import os,json,requests,uuid
from reports import now
from pdf_pipeline import download,validate_pdf

def backup(gateway):
    folder=os.getenv('GDRIVE_BACKUP_FOLDER_ID'); raw=os.getenv('GDRIVE_BACKUP_OAUTH_JSON')
    cfg=json.loads(raw) if raw else {};cfg=cfg.get('installed',cfg.get('web',cfg))
    credentials={k:os.getenv('GDRIVE_BACKUP_'+k.upper()) or cfg.get(k) for k in ('client_id','client_secret','refresh_token')}
    if not folder or not all(credentials.values()):return
    with requests.post('https://oauth2.googleapis.com/token',data={**credentials,'grant_type':'refresh_token'},timeout=20,allow_redirects=False) as r:r.raise_for_status();token=r.json()['access_token']
    gateway.refresh(); rows=gateway.rows
    if not rows['pdf'] and not rows['announcement']:return
    def upload(name,data,mime):
        boundary=uuid.uuid4().hex;meta=json.dumps({'name':name,'parents':[folder]}).encode()
        b=boundary.encode();body=b'--'+b+b'\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n'+meta+b'\r\n--'+b+b'\r\nContent-Type: '+mime.encode()+b'\r\n\r\n'+data+b'\r\n--'+b+b'--\r\n'
        with requests.post('https://www.googleapis.com/upload/drive/v3/files',params={'uploadType':'multipart'},headers={'Authorization':'Bearer '+token,'Content-Type':'multipart/related; boundary='+boundary},data=body,timeout=60,allow_redirects=False) as r:r.raise_for_status();return r.json()['id']
    # Append immutable inventory snapshots; never replace or delete old files.
    upload('8apdf-inventory-'+now()+'.json',json.dumps(rows,ensure_ascii=False).encode(),'application/json')
    # Optional binary backup. Only public, approved, independently verifiable URLs.
    if os.getenv('GDRIVE_BACKUP_PDFS')=='1':
        with requests.Session() as s:
            for row in rows['pdf']:
                _,data,_=download(s,row['pdf_url']);digest=validate_pdf(data);upload(digest+'.pdf',data,'application/pdf')
