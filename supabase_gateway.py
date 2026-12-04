"""Existing OIDC Edge contract; all publication requires explicit confirmation."""
import os, time, base64, json, re
from urllib.parse import urlsplit
import requests
from metadata import norm
from config import SUPABASE_HOST
_TOKEN=''; _EXP=0

def endpoint():
    origin=os.getenv('SUPABASE_URL','').rstrip('/')
    if origin != 'https://'+SUPABASE_HOST: raise RuntimeError('Unverified Supabase origin')
    return origin+'/functions/v1/edusecure-sync'

def token():
    global _TOKEN,_EXP
    if _TOKEN and _EXP>time.time()+65: return _TOKEN
    url=os.environ['ACTIONS_ID_TOKEN_REQUEST_URL']; bearer=os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']
    with requests.get(url,params={'audience':os.getenv('SUPABASE_OIDC_AUDIENCE','8apdf-supabase-sync')},headers={'Authorization':'Bearer '+bearer},timeout=25,allow_redirects=False) as r:
        r.raise_for_status(); value=r.json()['value']
    s=value.split('.')[1]; claims=json.loads(base64.urlsafe_b64decode(s+'='*(-len(s)%4)))
    _EXP=int(claims['exp']); _TOKEN=value
    if _EXP<=time.time()+15: raise RuntimeError('Expired OIDC token')
    return value

def call(action,**payload):
    with requests.post(endpoint(),headers={'Authorization':'Bearer '+token()},json={'action':action,**payload},timeout=(8,45),allow_redirects=False) as r:
        r.raise_for_status(); data=r.json()
    if not isinstance(data,dict) or data.get('ok') is not True: raise RuntimeError('Edge request not confirmed')
    return data

def health(): call('health')
def inventory(action):
    rows=call(action).get('records')
    if not isinstance(rows,list) or any(not isinstance(r,dict) for r in rows): raise RuntimeError('Invalid inventory')
    return rows

def canonical_url(url):
    from urllib.parse import urlsplit,urlunsplit
    p=urlsplit(url); host=(p.hostname or '').lower()
    if not host or p.scheme not in ('http','https'): return ''
    if p.port and p.port!=(443 if p.scheme=='https' else 80): host+=f':{p.port}'
    return urlunsplit((p.scheme.lower(),host,p.path or '/',p.query,''))

def match(row, record, kind):
    if kind=='pdf': return bool(row.get('id')==record['id'] or (row.get('pdf_url') and canonical_url(row['pdf_url'])==canonical_url(record['pdf_url'])))
    if row.get('published') is not True: return False
    sid=row.get('source_message_id') or row.get('id')
    if sid==record['id']: return True
    # Legacy IDs used preview text; require matching original text as additional evidence.
    original=norm(record.get('original_message')).casefold()
    previous=norm(row.get('original_message')).casefold()
    if not original or original!=previous:return False
    if record.get('legacy_id') and sid==record['legacy_id']:return True
    # Same date and complete normalized source message support legacy cross-section dedupe.
    # Never compare title or date alone. Different known attachments must stay distinct.
    day=str(record.get('message_date') or '')[:10];old_day=str(row.get('message_date') or '')[:10]
    return bool(re.fullmatch(r'edusecure-[0-9a-f]{32}',str(sid or '')) and day and day==old_day and str(row.get('attachment_url') or '')==str(record.get('attachment_url') or ''))

class Gateway:
    def __init__(self): self.refresh()
    def refresh(self):
        self.rows={'pdf':inventory('listMaterials'),'announcement':inventory('listAnnouncements')}
    def find(self,kind,record): return next((r for r in self.rows[kind] if match(r,record,kind)),None)
    def update_metadata(self,kind,old,copy,model):
        result=call('updateCardMetadata',kind=kind,id=old['id'],expected_title=old.get('title'),expected_description=old.get('description'),title=copy['title'],description=copy['description'],ai_model=model)
        row=result.get('record')
        if result.get('updated') is True and isinstance(row,dict) and row.get('id')==old['id'] and row.get('title')==copy['title'] and row.get('description')==copy['description']:
            old.update(row);return True
        if result.get('skipped') is True:return False
        raise RuntimeError('Metadata update not confirmed')
    def publish(self,kind,record):
        if self.find(kind,record): return 'duplicate'
        # Refresh before each write so another completed writer is visible.
        self.refresh()
        if self.find(kind,record): return 'duplicate'
        action='insertMaterial' if kind=='pdf' else 'publishAnnouncement'
        payload={k:v for k,v in record.items() if k!='legacy_id'}
        try:
            result=call(action,record=payload)
        except (requests.RequestException,RuntimeError):
            # An ambiguous POST is never repeated until an authoritative read succeeds.
            self.refresh()
            if self.find(kind,record): return 'duplicate'
            raise
        if result.get('inserted') is True or result.get('duplicate') is True:
            row=result.get('record')
            if not isinstance(row,dict) or not match(row,record,kind) or not row.get('title') or not row.get('description'):
                self.refresh(); row=self.find(kind,record)
            if not row: raise RuntimeError('Write identity not confirmed')
            if not any(r.get('id')==row.get('id') for r in self.rows[kind]):self.rows[kind].append(row)
            return 'inserted' if result.get('inserted') is True else 'duplicate'
        raise RuntimeError('Write status not confirmed')
