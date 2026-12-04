import os,re,requests
from metadata import norm,sha,subject,title,private
from reports import now
from card_metadata import fallback,generate

def category(text):
    for name in ['Homework','Classwork','Exam','Holiday','Circular','Notice']:
        if re.search(r'\b'+name+r'\b',text,re.I): return name
    return 'General'

def ai_title(text):
    # Compatibility wrapper: all callers use the same structured metadata provider.
    copy,status,model=generate(text)
    return (copy['title'] if status=='complete' else None),status,model

def build(message,attachments,mode='normal'):
    original=message['text']; detail=message['detail']; text=original+'\n'+detail
    if private(text): return None
    copy,status,model=generate(original,detail) if mode!='audit' else (fallback(original,detail),'disabled','')
    ident=message['id']; legacy='edusecure-'+sha(message['date']+'|'+norm(original).lower())[:32]
    stamp=message['date']+'T00:00:00Z' if message['date'] else None
    return {'id':ident,'source_message_id':ident,'legacy_id':legacy,'title':copy['title'],'description':copy['description'],'subject':copy['subject'],'category':category(text),'created_at':stamp or now(),'message_date':stamp,'original_message':original,'attachment_url':attachments[0] if attachments else '', 'has_attachment':bool(attachments),'priority':'normal','ai_model':model,'ai_status':status,'raw':{'detail_text':detail,'attachment_urls':attachments,'sourceMessageId':ident},'published':True}
