"""Small live holdout evaluation; synthetic inputs only; no database writes."""
import json
from card_metadata import generate
from metadata_examples import HOLDOUTS,VERSION
def main():
    passed=0
    for i,case in enumerate(HOLDOUTS,1):
        row,status,model=generate(case['message'],pdf_text=case['pdf_text'],kind=case['kind'])
        text=(row['title']+' '+row['description']).casefold()
        ok=status=='complete' and any(x.casefold() in text for x in case['terms']) and all(x in text for x in case['numbers'])
        expected=case.get('subject')
        if expected:ok=ok and row.get('subject')==expected
        if i==3 and ('attached' in text or 'download' in text):ok=False
        if i==4 and ('prepare for' in text or 'upcoming' in text):ok=False
        passed+=ok
        print(f'Editor holdout {i}: {"PASS" if ok else "REVIEW"} | {status} | subject check: {row.get('subject')==expected if expected else 'n/a'}',flush=True)
    print(f'Editor {VERSION} live quality: {passed}/{len(HOLDOUTS)}')
    return 0 if passed==len(HOLDOUTS) else 1
if __name__=='__main__':raise SystemExit(main())
