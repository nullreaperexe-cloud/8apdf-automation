"""One-time, bounded source verification. Never prints PDF text or uploads bytes."""
from hashlib import sha256
from io import BytesIO
import requests
from pypdf import PdfReader
from metadata import private

BASE='https://xudhjwojgxblbsebkzso.supabase.co/storage/v1/object/public/study-pdfs/d2821525-d8d5-4448-bc5e-55a9ad7f0f64/'
ASSETS={
'17896330-30fb-4ff1-a205-cd1f4a806b6b.pdf':(5808707,'8cf2336df592f8fa84b3c8fef1dec1b40b516d1d40e372b07ea356f2c3a379f2'),
'afe49c4e-fa54-4b83-be70-9aa54f8250bb.pdf':(3158713,'f2f864dc22b0e0060e09e7df2c7767c9f590e2bb15080662d5a93206f2a8ee28'),
'aa9218ae-24ae-4845-b441-c24ca9c61790.pdf':(71157,'73a4e4d747526893b204245b45d643bd288677875118b5245bb1b950a6c4ef58'),
'd895772b-37be-421a-b28d-2fd55951147b.pdf':(53160,'e479a97c270eb63a103714a53faedb1f5038558117a27327916e1fe5e38edaf3')}
def main():
    verified=0;total=0;held=0
    with requests.Session() as session:
        for name,(size,digest) in ASSETS.items():
            data=bytearray()
            try:
                with session.get(BASE+name,timeout=(10,60),stream=True,allow_redirects=False,headers={'Accept-Encoding':'identity'}) as r:
                    if r.status_code!=200:print(f'{name}: HTTP {r.status_code}');continue
                    if int(r.headers.get('Content-Length','0') or 0)!=size:print(f'{name}: size header mismatch');continue
                    for part in r.iter_content(65536):
                        data.extend(part)
                        if len(data)>size:break
                total+=len(data)
                if len(data)!=size or sha256(data).hexdigest()!=digest or not data.startswith(b'%PDF'):
                    print(f'{name}: integrity mismatch');continue
                verified+=1
                reader=PdfReader(BytesIO(data))
                texts=[p.extract_text() or '' for p in reader.pages]
                review=not texts or not all(t.strip() for t in texts) or private(' '.join(texts))
                held+=int(review)
                print(f'{name}: verified {size} bytes; pages={len(texts)}; privacy-review={"required" if review else "text-check-passed"}')
            except Exception as exc:
                print(f'{name}: {type(exc).__name__}')
    print(f'verified={verified}/4 downloaded_bytes={total} privacy_review_required={held}')
    return 0 if verified==4 else 1
if __name__=='__main__':raise SystemExit(main())
