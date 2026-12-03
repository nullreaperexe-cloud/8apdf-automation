from urllib.parse import urljoin,urlsplit
from io import BytesIO
import requests
from config import allowed_url,MAX_BYTES
from metadata import norm,sha,subject,title,private
from supabase_gateway import canonical_url
from reports import now

class InvalidPDF(ValueError): pass
class UnsafeURL(ValueError): pass

def download(session,url,limit=MAX_BYTES):
    for _ in range(8):
        if not allowed_url(url): raise UnsafeURL('Host not approved')
        with session.get(url,stream=True,timeout=(8,30),allow_redirects=False) as r:
            if r.is_redirect:
                url=urljoin(url,r.headers['Location']); continue
            r.raise_for_status()
            if r.status_code!=200: raise InvalidPDF('Unexpected status')
            if int(r.headers.get('Content-Length','0') or 0)>limit: raise InvalidPDF('Attachment too large')
            data=bytearray()
            for chunk in r.iter_content(65536):
                data.extend(chunk)
                if len(data)>limit: raise InvalidPDF('Attachment too large')
            return url,bytes(data),r.headers.get('Content-Type','')
    raise UnsafeURL('Redirect limit')

def validate_pdf(data):
    if not data.startswith(b'%PDF'): raise InvalidPDF('PDF signature missing')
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

def build(url,data,message,order=0):
    digest=validate_pdf(data); evidence=pdf_text(data)
    original=message['text']; detail=message['detail']
    if private(original,detail,evidence): return None,digest
    # Image-only PDFs cannot be automatically privacy-reviewed; require manual review.
    if not norm(evidence): raise InvalidPDF('PDF text unavailable; manual review required')
    ident='edusecure-'+sha(canonical_url(url))
    return {'id':ident,'title':title(evidence+'\n'+original,'Study Material'),'subject':subject(original+' '+evidence),'description':original or detail,'pdf_url':url,'source_date':message['date']+'T00:00:00Z' if message['date'] else None,'order':order,'created_at':now()},digest
