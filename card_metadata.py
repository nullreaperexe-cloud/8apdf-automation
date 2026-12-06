"""Evidence-grounded short English card copy; never send unreviewed private messages."""
import json,os,re,time,requests

PRIMARY='@cf/meta/llama-3.1-8b-instruct-fast'
SECONDARY='@cf/meta/llama-3.1-8b-instruct'
_COOLDOWN=0
from metadata import norm,private,subject
from metadata_examples import SYSTEM,EXAMPLES,VERSION
from subject_classifier import classify,validate_subject

DATE=r'\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2},?\s+\d{4}\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b'
NAV=r'\b(?:Pay Now\s+Class Test\s+Circular(?:\s+More)?|Attachment\s+Pay Now|Learning Planner\s+Today.s Learning Planner)\b'
def clean(text):
    t=str(text or '')
    t=re.sub(NAV,' ',t,flags=re.I)
    t=re.sub(r'\b(?:www\.\s*)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|school|in|net)\b',' ',t,flags=re.I)
    t=re.sub(r'(?<!\d)(?:\+91[\s-]*)?[6-9]\d{9}(?!\d)',' ',t)
    t=re.sub(r'\b\d{10,}\b',' ',t)
    t=re.sub(r'\b(?:Manav Mangal SMART SCHOOL(?:-88)?|https?://\S+)\b',' ',t,flags=re.I)
    out=[]
    for line in t.splitlines():
        line=norm(line)
        if not line or re.fullmatch(r'(?:circular|school diary|announcement|attachment|download|view|pay now|class test|more|dashboard|home work\s*:|class work\s*:|regards[!.:,]*|thanks[!.:,]*|(?:science|maths?|english|computer|hindi|punjabi) teacher|[.\-]+)',line,re.I) or re.fullmatch(DATE,line,re.I):continue
        line=re.sub(r'^(?:(?:good (?:morning|afternoon|evening)|dear (?:students|parents|all)|kindly be informed(?: that)?)[!,.:;\s]*)+','',line,flags=re.I)
        line=re.sub(r'(?:\s|[.!])+(?:thanks(?: and)? |warm )?regards[!.,:\s]*(?:[A-Za-z ]+ teacher)?[!.,:\s]*$','',line,flags=re.I)
        line=re.sub(r'\b(?:PFA|please find attached)\s+','Attached ',line,flags=re.I)
        if line and line not in out:out.append(line)
    return norm(' '.join(out))

def clip(text,n):
    text=norm(text)
    if len(text)<=n:return text
    return text[:n+1].rsplit(' ',1)[0] or text[:n]

def title_case(text):
    minor={'a','an','the','and','or','of','for','in','on','to','with','at','by'}
    return ' '.join(w if w.isupper() and len(w)>1 else w.lower() if i and w.lower() in minor else w[:1].upper()+w[1:] for i,w in enumerate(text.split()))

def bad_heading(text):
    t=norm(text)
    return bool(re.search(r'\b(?:dear\s+(?:students|parents|all)|good\s+(?:morning|afternoon|evening)|kindly|please|regards|you may|your|if any)\b',t,re.I)
        or re.match(r'^(?:bring|submit|complete|revise|read|write|prepare|attend|remember|do|this is|there will be)\b',t,re.I)
        or re.search(r'\b(?:and|or|for|of|the|to|with|in|unchecked)\s*$',t,re.I)
        or t.endswith(('.',',',';',':')))

def fallback_heading(message,evidence,sub,kind):
    source=norm(message+' '+evidence)
    prefix=sub+' ' if sub not in ('General','Circular') else ''
    if re.search(r'\b(?:test|unchecked|grammar|classwork|homework)?\s*notebooks?\b',source,re.I) and re.search(r'\b(?:bring|submit|return)\b',source,re.I):
        if re.search(r'\blibrary books?\b',source,re.I):return prefix+'Notebook and Library Book Reminder'
        return prefix+'Notebook Reminder'
    if re.search(r'\blibrary books?\b',source,re.I) and re.search(r'\b(?:bring|submit|return)\b',source,re.I):return 'Library Book Return Reminder'
    if re.search(r'\b(?:test|exam|quiz)\b',source,re.I) and re.search(r'\b(?:schedule|timetable|date sheet)\b',source,re.I):return prefix+'Test Schedule' if re.search(r'\btest\b',source,re.I) else prefix+'Exam Schedule'
    if re.search(r'\b(?:test|exam|quiz)\b',source,re.I) and re.search(r'\b(?:prepare|tomorrow|scheduled|upcoming)\b',source,re.I):return prefix+'Test Preparation Reminder' if re.search(r'\btest\b',source,re.I) else prefix+'Exam Reminder'
    if re.search(r'\b(?:holiday|school closed|no school)\b',source,re.I):return 'School Holiday Notice'
    if re.search(r'\b(?:homework|home work)\b',source,re.I):return prefix+'Homework'
    # A short complete noun phrase from the source may be retained; never truncate a sentence into a heading.
    first=re.split(r'[.!?;]\s+|\s*[•]\s*',message,1)[0].strip(' :-.,!')
    if 5<=len(first)<=64 and 2<=len(first.split())<=9 and not bad_heading(first) and not re.search(DATE,first,re.I) and not re.search(r'\b(?:will|was|were|is|are|have|has|should|must|can|could|would|tomorrow|today)\b',first,re.I):
        return title_case(first)
    return prefix+('Study Material' if kind=='pdf' else 'Announcement – Review Details')

def fallback_description(message,evidence,heading):
    source=norm(message or evidence).strip(' ,;:')
    if not source:return 'Read the full source for details.'
    if len(source)<=164:
        return source if source[-1] in '.!?।' else source+'.'
    sentences=re.split(r'(?<=[.!?।])\s+',source)
    selected=''
    for sentence in sentences:
        if len((selected+' '+sentence).strip())>130:break
        if sentence[-1:] not in '.!?।':break
        selected=(selected+' '+sentence).strip()
    return (selected+' Read the full source for remaining details.').strip() if selected else 'Read the full source for details and instructions.'

def fallback(original,detail='',pdf_text='',kind='announcement'):
    message=clean(original) or clean(detail)
    evidence=clean(pdf_text)
    sub=classify(message,clean(detail),evidence,kind)
    # Prefer actual message topic, not PDF header codes or a date.
    source=re.sub(DATE,' ',message,flags=re.I)
    source=re.sub(r'\b(?:home\s*work|class\s*work)\s*:\s*',' ',source,flags=re.I)
    source=re.sub(r'\b(?:attached|please|kindly)\b',' ',source,flags=re.I)
    source=re.sub(r'\b(?:PDF)\s+of\s+',' ',source,flags=re.I)
    source=norm(source).strip(' :-.,!')
    if re.search(r'\bfractions in disguise\b',message+' '+evidence,re.I):heading='Fractions in Disguise'
    elif re.search(r'\bscience tests?\b',message+' '+evidence,re.I):heading='Science Tests'
    elif re.search(r'\bexercise\s+[\d.]+',source,re.I):heading=(sub+' ' if sub!='General' else '')+re.search(r'\bexercise\s+[\d.]+',source,re.I).group(0).title()
    else:heading=fallback_heading(message,evidence,sub,kind)
    desc=fallback_description(message,evidence,heading)
    return {'title':title_case(heading),'description':desc,'subject':sub}

def validate(obj,evidence):
    if not isinstance(obj,dict) or not isinstance(obj.get('title'),str) or not isinstance(obj.get('description'),str):return None
    t=norm(obj.get('title'));d=norm(obj.get('description'))
    if bad_heading(t):return None
    if not 5<=len(t)<=70 or not 12<=len(d)<=180:return None
    if private(t,d) or re.search(DATE,t,re.I) or re.search(NAV,t+' '+d,re.I) or re.search(r'https?://|<[^>]+>',t+' '+d,re.I):return None
    if re.fullmatch(r'(?:circular|school diary|announcement|school update|study material|chapter revision|classwork|homework)',t,re.I):return None
    if re.search(r'\b(?:good morning|good afternoon|good evening|dear students|dear parents?|warm regards|regards|pay now|learning planner|manav mangal|www\.)\b',t+' '+d,re.I):return None
    if re.search(r'\d{8,}|[{}]|(?:^|\s)[A-Za-z]+[A-Z]{2,}[a-z]+',t):return None
    if len(t.split())>12 or d[-1] not in '.!?।':return None
    # Preserve numbers; allow grammatical paraphrase rather than literal substring matching.
    nums=lambda x:set(re.findall(r'\d+(?:\.\d+)?',x))
    if not nums(t+' '+d)<=nums(evidence):return None
    def words(x):
        raw=set(re.findall(r'[a-z]{3,}',x.lower()))-{'the','and','for','with','this','that','from','students','please','will','are','was','school','complete','review','study','material','worksheet','announcement','class','homework','pdf','attached','chapter'}
        return {w[:-1] if len(w)>4 and w.endswith('s') else w for w in raw}
    a=words(t+' '+d);b=words(evidence)
    # At least one meaningful shared topic, unless source is non-English.
    if b and not re.search(r'[\u0900-\u097f\u0a00-\u0a7f]',evidence) and (not a or not a&b):return None
    # No invented document availability or future homework.
    if re.search(r'\b(?:will be shared|will be uploaded|to be shared)\b',evidence,re.I) and re.search(r'\b(?:attached|download the pdf|pdf is available)\b',t+' '+d,re.I):return None
    if re.search(r'\b(?:test (?:was )?(?:conducted|taken)|test was held)\b',evidence,re.I) and re.search(r'\b(?:upcoming test|prepare for (?:the|an?) test)\b',d,re.I) and not re.search(r'\b(?:scheduled|upcoming|will be|prepare)\b',evidence,re.I):return None
    return {'title':title_case(t),'description':d}

def examples_for(kind,source):
    # Two relevant demonstrations and one diverse example; no actual private data.
    words=lambda x:set(re.findall(r'\w+',x.casefold()))
    text=' '.join(source.values());tokens=words(text)
    ranked=sorted(EXAMPLES,key=lambda x:(x[0]==kind,len(tokens&words(x[1]+' '+x[2]))),reverse=True)
    chosen=ranked[:2]
    other=next((x for x in ranked[2:] if x[0]!=kind),None)
    if other:chosen.append(other)
    messages=[{'role':'system','content':SYSTEM}]
    for k,original,pdf,t,d in chosen:
        messages.extend([{'role':'user','content':json.dumps({'kind':k,'message':original,'detail':'','pdf_excerpt':pdf},ensure_ascii=False)},{'role':'assistant','content':json.dumps({'title':t,'description':d,'subject':classify(original,'',pdf,k)},ensure_ascii=False)}])
    messages.append({'role':'user','content':json.dumps({'kind':kind,**source},ensure_ascii=False)})
    return messages

def parse_response(body):
    if not isinstance(body,dict):return None
    result=body.get('result',body)
    if not isinstance(result,dict):return None
    choices=result.get('choices') or []
    message=choices[0].get('message',{}) if choices and isinstance(choices[0],dict) else {}
    content=message.get('content') if isinstance(message,dict) else None
    if content is None:content=result.get('response')
    if isinstance(content,dict):return content
    if isinstance(content,list):
        content=''.join(str(x.get('text','')) for x in content if isinstance(x,dict) and x.get('type') in ('text','output_text'))
    content=re.sub(r'<think>[\s\S]*?</think>','',str(content or ''),flags=re.I)
    decoder=json.JSONDecoder()
    for hit in re.finditer(r'\{',content):
        try:
            obj,_=decoder.raw_decode(content[hit.start():])
            if isinstance(obj,dict) and 'title' in obj and 'description' in obj:return obj
        except ValueError:continue
    return None

def generate(original,detail='',pdf_text='',kind='announcement'):
    global _COOLDOWN
    default=fallback(original,detail,pdf_text,kind)
    if private(original,detail,pdf_text):return default,'blocked',''
    token=os.getenv('CLOUDFLARE_API_TOKEN','').strip();account=os.getenv('CLOUDFLARE_ACCOUNT_ID','').strip()
    match=re.match(r'^https://dash\.cloudflare\.com/([a-fA-F0-9]{32})(?:[/?#]|$)',account)
    if match:account=match.group(1)
    preferred=os.getenv('CLOUDFLARE_MODEL','').strip() or PRIMARY
    if not token or not re.fullmatch(r'[a-fA-F0-9]{32}',account):return default,'pending',preferred
    if time.monotonic()<_COOLDOWN:return default,'pending',preferred
    source={'message':clean(original)[:1800],'detail':clean(detail)[:1800],'pdf_excerpt':clean(pdf_text)[:2400]}
    evidence=' '.join(source.values())
    if not evidence.strip() or private(evidence):return default,'blocked',''
    messages=examples_for(kind,source)
    models=list(dict.fromkeys([preferred,PRIMARY,SECONDARY]))[:3]
    reasons=[]
    correction=''
    for model in models:
        try:
            payload={'messages':messages+([{'role':'user','content':correction}] if correction else []),'temperature':0.1,'max_tokens':512}
            if model in (PRIMARY,SECONDARY):payload['response_format']={'type':'json_object'}
            if 'gemma-4' in model:
                payload.pop('max_tokens',None);payload['max_completion_tokens']=768
            with requests.post('https://api.cloudflare.com/client/v4/accounts/'+account+'/ai/run/'+model,
                headers={'Authorization':'Bearer '+token},json=payload,timeout=(8,20),allow_redirects=False) as r:
                if not r.ok:
                    code=r.status_code;reasons.append('http_'+str(code))
                    if code in (401,403,429):
                        _COOLDOWN=time.monotonic()+(300 if code==429 else 600);break
                    continue
                body=r.json()
            obj=parse_response(body)
            if obj is None:
                reasons.append('invalid_json_or_empty_content');correction='Return a valid JSON object with title, description and subject strings for the last source. No reasoning.';continue
            result=validate(obj,evidence)
            if result:
                label=validate_subject(obj.get('subject'),source['message'],source['detail'],source['pdf_excerpt'],kind)
                if label:
                    result['subject']=label;return result,'complete',model
                reasons.append('subject_missing_or_contradicted');correction='Return title, description and one valid subject. Classify the last source, not a previous example. Computer Science is Computer; Economics and Political Science are Social Science.';continue
            reasons.append('metadata_quality_or_grounding');correction='Rewrite the LAST source. Use a complete 3–9 word topic-first noun phrase, not a command or copied sentence. Remove all greetings, dates from title, dangling conjunctions and incomplete clauses. Preserve facts and optional vs mandatory instructions. Return JSON only.'
        except (requests.RequestException,ValueError,KeyError,IndexError,TypeError,AttributeError) as exc:
            reasons.append(type(exc).__name__)
    # Log only categories: never raw AI output, student content, credentials or URLs.
    print('    AI fallback | '+', '.join(dict.fromkeys(reasons))+' | retry pending',flush=True)
    return default,'pending',preferred

def should_replace(old,new):
    """Avoid replacing a specific clean title with a vague AI rewrite."""
    old_title=norm(old.get('title'));old_desc=norm(old.get('description'))
    new_title=norm(new.get('title'));new_desc=norm(new.get('description'))
    if (old_title,old_desc)==(new_title,new_desc):return False
    dirty=not 5<=len(old_title)<=70 or not 12<=len(old_desc)<=180 or bool(re.search(DATE,old_title,re.I) or re.search(NAV,old_title+' '+old_desc,re.I) or re.search(r'\d{8,}|[{}]|www\.|\b(?:dear parents?|dear students|warm regards|school diary)\b',old_title+' '+old_desc,re.I))
    if dirty or bad_heading(old_title):return not bad_heading(new_title)
    generic=lambda t:bool(re.fullmatch(r'(?:\w+\s+)?(?:chapter revision|study material|school update|homework|classwork)',t,re.I))
    if generic(new_title) and not generic(old_title):return False
    if old.get('ai_status')=='pending' or generic(old_title):return True
    # Preserve curated, already-clean historical metadata by default.
    return False
,'',line,flags=re.I)
        line=re.sub(r'\b(?:PFA|please find attached)\s+','Attached ',line,flags=re.I)
        if line and line not in out:out.append(line)
    return norm(' '.join(out))

def clip(text,n):
    text=norm(text)
    if len(text)<=n:return text
    return text[:n+1].rsplit(' ',1)[0] or text[:n]

def fallback(original,detail='',pdf_text='',kind='announcement'):
    message=clean(original) or clean(detail)
    evidence=clean(pdf_text)
    sub=classify(message,clean(detail),evidence,kind)
    # Prefer actual message topic, not PDF header codes or a date.
    source=re.sub(DATE,' ',message,flags=re.I)
    source=re.sub(r'\b(?:home\s*work|class\s*work)\s*:\s*',' ',source,flags=re.I)
    source=re.sub(r'\b(?:attached|please|kindly)\b',' ',source,flags=re.I)
    source=re.sub(r'\b(?:PDF)\s+of\s+',' ',source,flags=re.I)
    source=norm(source).strip(' :-.,!')
    if re.search(r'\bfractions in disguise\b',message+' '+evidence,re.I):heading='Fractions in Disguise'
    elif re.search(r'\bscience tests?\b',message+' '+evidence,re.I):heading='Science Tests'
    elif re.search(r'\bexercise\s+[\d.]+',source,re.I):heading=(sub+' ' if sub!='General' else '')+re.search(r'\bexercise\s+[\d.]+',source,re.I).group(0).title()
    else:heading=clip(source,64) or ((sub+' ' if sub!='General' else '')+('Study Material' if kind=='pdf' else 'School Update'))
    desc=clip(message or evidence or heading,160).rstrip(' ,;:') 
    if desc and desc[-1] not in '.!?।':desc+='.'
    return {'title':clip(heading,70),'description':desc[:165],'subject':sub}

def validate(obj,evidence):
    if not isinstance(obj,dict) or not isinstance(obj.get('title'),str) or not isinstance(obj.get('description'),str):return None
    t=norm(obj.get('title'));d=norm(obj.get('description'))
    if not 5<=len(t)<=70 or not 12<=len(d)<=180:return None
    if private(t,d) or re.search(DATE,t,re.I) or re.search(NAV,t+' '+d,re.I) or re.search(r'https?://|<[^>]+>',t+' '+d,re.I):return None
    if re.fullmatch(r'(?:circular|school diary|announcement|school update|study material|chapter revision|classwork|homework)',t,re.I):return None
    if re.search(r'\b(?:good morning|good afternoon|good evening|dear students|dear parents?|warm regards|regards|pay now|learning planner|manav mangal|www\.)\b',t+' '+d,re.I):return None
    if re.search(r'\d{8,}|[{}]|(?:^|\s)[A-Za-z]+[A-Z]{2,}[a-z]+',t):return None
    if len(t.split())>12 or d[-1] not in '.!?।':return None
    # Preserve numbers; allow grammatical paraphrase rather than literal substring matching.
    nums=lambda x:set(re.findall(r'\d+(?:\.\d+)?',x))
    if not nums(t+' '+d)<=nums(evidence):return None
    def words(x):
        raw=set(re.findall(r'[a-z]{3,}',x.lower()))-{'the','and','for','with','this','that','from','students','please','will','are','was','school','complete','review','study','material','worksheet','announcement','class','homework','pdf','attached','chapter'}
        return {w[:-1] if len(w)>4 and w.endswith('s') else w for w in raw}
    a=words(t+' '+d);b=words(evidence)
    # At least one meaningful shared topic, unless source is non-English.
    if b and not re.search(r'[\u0900-\u097f\u0a00-\u0a7f]',evidence) and (not a or not a&b):return None
    # No invented document availability or future homework.
    if re.search(r'\b(?:will be shared|will be uploaded|to be shared)\b',evidence,re.I) and re.search(r'\b(?:attached|download the pdf|pdf is available)\b',t+' '+d,re.I):return None
    if re.search(r'\b(?:test (?:was )?(?:conducted|taken)|test was held)\b',evidence,re.I) and re.search(r'\b(?:upcoming test|prepare for (?:the|an?) test)\b',d,re.I) and not re.search(r'\b(?:scheduled|upcoming|will be|prepare)\b',evidence,re.I):return None
    return {'title':t,'description':d}

def examples_for(kind,source):
    # Two relevant demonstrations and one diverse example; no actual private data.
    words=lambda x:set(re.findall(r'\w+',x.casefold()))
    text=' '.join(source.values());tokens=words(text)
    ranked=sorted(EXAMPLES,key=lambda x:(x[0]==kind,len(tokens&words(x[1]+' '+x[2]))),reverse=True)
    chosen=ranked[:2]
    other=next((x for x in ranked[2:] if x[0]!=kind),None)
    if other:chosen.append(other)
    messages=[{'role':'system','content':SYSTEM}]
    for k,original,pdf,t,d in chosen:
        messages.extend([{'role':'user','content':json.dumps({'kind':k,'message':original,'detail':'','pdf_excerpt':pdf},ensure_ascii=False)},{'role':'assistant','content':json.dumps({'title':t,'description':d,'subject':classify(original,'',pdf,k)},ensure_ascii=False)}])
    messages.append({'role':'user','content':json.dumps({'kind':kind,**source},ensure_ascii=False)})
    return messages

def parse_response(body):
    if not isinstance(body,dict):return None
    result=body.get('result',body)
    if not isinstance(result,dict):return None
    choices=result.get('choices') or []
    message=choices[0].get('message',{}) if choices and isinstance(choices[0],dict) else {}
    content=message.get('content') if isinstance(message,dict) else None
    if content is None:content=result.get('response')
    if isinstance(content,dict):return content
    if isinstance(content,list):
        content=''.join(str(x.get('text','')) for x in content if isinstance(x,dict) and x.get('type') in ('text','output_text'))
    content=re.sub(r'<think>[\s\S]*?</think>','',str(content or ''),flags=re.I)
    decoder=json.JSONDecoder()
    for hit in re.finditer(r'\{',content):
        try:
            obj,_=decoder.raw_decode(content[hit.start():])
            if isinstance(obj,dict) and 'title' in obj and 'description' in obj:return obj
        except ValueError:continue
    return None

def generate(original,detail='',pdf_text='',kind='announcement'):
    global _COOLDOWN
    default=fallback(original,detail,pdf_text,kind)
    if private(original,detail,pdf_text):return default,'blocked',''
    token=os.getenv('CLOUDFLARE_API_TOKEN');account=os.getenv('CLOUDFLARE_ACCOUNT_ID','').strip()
    preferred=os.getenv('CLOUDFLARE_MODEL','').strip() or PRIMARY
    if not token or not re.fullmatch(r'[a-fA-F0-9]{32}',account):return default,'pending',preferred
    if time.monotonic()<_COOLDOWN:return default,'pending',preferred
    source={'message':clean(original)[:1800],'detail':clean(detail)[:1800],'pdf_excerpt':clean(pdf_text)[:2400]}
    evidence=' '.join(source.values())
    if not evidence.strip() or private(evidence):return default,'blocked',''
    messages=examples_for(kind,source)
    models=list(dict.fromkeys([preferred,PRIMARY,SECONDARY]))[:3]
    reasons=[]
    correction=''
    for model in models:
        try:
            payload={'model':model,'messages':messages+([{'role':'user','content':correction}] if correction else []),'temperature':0.1,'max_tokens':512}
            if model in (PRIMARY,SECONDARY):payload['response_format']={'type':'json_object'}
            if 'gemma-4' in model:
                payload.pop('max_tokens',None);payload['max_completion_tokens']=768
            with requests.post('https://api.cloudflare.com/client/v4/accounts/'+account+'/ai/v1/chat/completions',
                headers={'Authorization':'Bearer '+token},json=payload,timeout=(8,20),allow_redirects=False) as r:
                if not r.ok:
                    code=r.status_code;reasons.append('http_'+str(code))
                    if code in (401,403,429):
                        _COOLDOWN=time.monotonic()+(300 if code==429 else 600);break
                    continue
                body=r.json()
            obj=parse_response(body)
            if obj is None:
                reasons.append('invalid_json_or_empty_content');correction='Return a valid JSON object with title, description and subject strings for the last source. No reasoning.';continue
            result=validate(obj,evidence)
            if result:
                label=validate_subject(obj.get('subject'),source['message'],source['detail'],source['pdf_excerpt'],kind)
                if label:
                    result['subject']=label;return result,'complete',model
                reasons.append('subject_missing_or_contradicted');correction='Return title, description and one valid subject. Classify the last source, not a previous example. Computer Science is Computer; Economics and Political Science are Social Science.';continue
            reasons.append('metadata_quality_or_grounding');correction='Rewrite the LAST source again. Keep only facts and numbers in that source, remove dates from the title and finish the description as a complete sentence. Return only JSON.'
        except (requests.RequestException,ValueError,KeyError,IndexError,TypeError,AttributeError) as exc:
            reasons.append(type(exc).__name__)
    # Log only categories: never raw AI output, student content, credentials or URLs.
    print('    AI fallback | '+', '.join(dict.fromkeys(reasons))+' | retry pending',flush=True)
    return default,'pending',preferred

def should_replace(old,new):
    """Avoid replacing a specific clean title with a vague AI rewrite."""
    old_title=norm(old.get('title'));old_desc=norm(old.get('description'))
    new_title=norm(new.get('title'));new_desc=norm(new.get('description'))
    if (old_title,old_desc)==(new_title,new_desc):return False
    dirty=not 5<=len(old_title)<=70 or not 12<=len(old_desc)<=180 or bool(re.search(DATE,old_title,re.I) or re.search(NAV,old_title+' '+old_desc,re.I) or re.search(r'\d{8,}|[{}]|www\.|\b(?:dear parents?|dear students|warm regards|school diary)\b',old_title+' '+old_desc,re.I))
    if dirty:return True
    generic=lambda t:bool(re.fullmatch(r'(?:\w+\s+)?(?:chapter revision|study material|school update|homework|classwork)',t,re.I))
    if generic(new_title) and not generic(old_title):return False
    if old.get('ai_status')=='pending' or generic(old_title):return True
    # Preserve curated, already-clean historical metadata by default.
    return False
