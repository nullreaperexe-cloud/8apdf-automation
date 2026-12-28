from urllib.parse import urljoin,urlsplit
from io import BytesIO
import requests
from config import allowed_url,MAX_BYTES
from metadata import norm,sha,subject,title,private
from supabase_gateway import canonical_url
from reports import now
from card_metadata import fallback

class InvalidPDF(ValueError):
    def __init__(self,code):
        super().__init__(code);self.safe_code=code
class UnsafeURL(InvalidPDF): pass

def download(session,url,limit=MAX_BYTES,policy=allowed_url,expected_size=None,on_chunk=None):
    for _ in range(8):
        if not policy(url): raise UnsafeURL('attachment_host_not_approved')
        with session.get(url,stream=True,timeout=(8,30),allow_redirects=False,**({'headers':{'Accept-Encoding':'identity'}} if expected_size is not None else {})) as r:
            if r.is_redirect:
                url=urljoin(url,r.headers['Location']); continue
            r.raise_for_status()
            if r.status_code!=200: raise InvalidPDF('unexpected_http_status')
            if int(r.headers.get('Content-Length','0') or 0)>limit: raise InvalidPDF('attachment_size_limit')
            if expected_size is not None and (int(r.headers.get('Content-Length','0') or 0)!=expected_size or r.headers.get('Content-Encoding','identity').lower()!='identity'):
                raise InvalidPDF('drive_pdf_size_changed')
            data=bytearray()
            for chunk in r.iter_content(65536):
                if on_chunk is not None:on_chunk(len(chunk))
                data.extend(chunk)
                if len(data)>limit: raise InvalidPDF('attachment_size_limit')
            if expected_size is not None and len(data)!=expected_size:raise InvalidPDF('drive_pdf_size_changed')
            return url,bytes(data),r.headers.get('Content-Type','')
    raise UnsafeURL('redirect_limit')

def validate_pdf(data):
    if not data.startswith(b'%PDF'): raise InvalidPDF('pdf_signature_missing')
    return sha(data)

def pdf_text(data):
    try:
        from pypdf import PdfReader
        reader=PdfReader(BytesIO(data))
        if len(reader.pages)>100:return ''
        parts=[page.extract_text() or '' for page in reader.pages]
        if not all(norm(x) for x in parts) or sum(map(len,parts))>500000:return ''
        return '\n'.join(parts)
    except Exception: return ''

def build(url,data,message,order=0,enhance=False):
    digest=validate_pdf(data); evidence=pdf_text(data)
    original=message['text']; detail=message['detail']
    if private(original,detail,evidence): return None,digest
    # Image-only PDFs cannot be automatically privacy-reviewed; require manual review.
    if not norm(evidence): raise InvalidPDF('pdf_text_unavailable_manual_review')
    ident='edusecure-'+sha(canonical_url(url))
    copy=fallback(original,detail,evidence,'pdf');final_title=copy['title']
    if enhance:
        from card_metadata import generate
        copy,status,_=generate(original,detail,evidence,'pdf');final_title=copy['title']
    return {'id':ident,'title':final_title,'subject':copy['subject'],'description':copy['description'],'pdf_url':url,'source_date':message['date']+'T00:00:00Z' if message['date'] else None,'order':order,'created_at':now()},digest
