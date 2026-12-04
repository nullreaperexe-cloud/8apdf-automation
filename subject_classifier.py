"""Website-compatible subject labels and evidence-aware safeguards."""
import re
from metadata import norm

LABELS=('Mathematics','Science','English','Hindi','Punjabi','Social Science','Computer','French','Art','Life Skills','Circular','General')
ALIASES={'math':'Mathematics','maths':'Mathematics','mathematics':'Mathematics','science':'Science','english':'English','hindi':'Hindi','punjabi':'Punjabi','pbi':'Punjabi','social science':'Social Science','social studies':'Social Science','sst':'Social Science','s.st':'Social Science','history':'Social Science','geography':'Social Science','political science':'Social Science','civics':'Social Science','economics':'Social Science','computer':'Computer','computer science':'Computer','ict':'Computer','french':'French','art':'Art','arts':'Art','life skills':'Life Skills','circular':'Circular','general':'General'}
PATTERNS={
 'Computer':r'\b(?:computer(?: science)?|python|html|css|data science|programming|ict|artificial intelligence|coding programs?)\b',
 'Social Science':r'\b(?:social (?:science|studies)|s\.?\s*s\.?\s*t\.?|history|geography|civics|political science|economics|judiciary|population dynamics|freedom struggle|political map)\b',
 'Mathematics':r'\b(?:maths?|mathematics|fractions? in disguise|algebra play|number play|comparing quantities|quadrilateral|mean and median)\b',
 'Science':r'\b(?:science|pollination|electrolysis|elements, compounds|force and pressure)\b',
 'English':r'\b(?:english|bbc compacta|non.finite verbs|homophones|letter to the editor|conjunctions|public speaking|literature notebook)\b',
 'Hindi':r'\bhindi\b|[\u0900-\u097f]',
 'Punjabi':r'\b(?:punjabi|pbi)\b|[\u0a00-\u0a7f]',
 'French':r'\b(?:french|imp[eé]ratif|savoir|conna[iî]tre|pr[eé]positions? de lieu)\b',
 'Art':r'\b(?:warli art|learn to create|object shading|portrait drawing|drawing class)\b',
 'Life Skills':r'\b(?:life skills|school safety programme|peer pressure resistance|curse of bullying)\b',
}
ADMIN=r'\b(?:no.bag day|revised school timings|school office|school uniform|admissions?|skating carnival|sports fest|shining manavite|student achievement|school instagram|biometric update|holiday notice|entry form|toy train|evening games|school trip|science city trip|mock test schedule|exam timetable|seating arrangement)\b'
def canonical(value,kind):
    label=ALIASES.get(norm(value).casefold())
    if label=='Circular' and kind=='announcement':return 'General'
    return label

def evidence_subjects(text):
    text=norm(text)
    # Composite subjects must not vote for standalone Science or mathematics.
    text=re.sub(r'\b(?:computer science|data science|political science|social science)\b',lambda m: m.group(0).casefold().replace(' science','_science'),text,flags=re.I)
    hits=set()
    for name,p in PATTERNS.items():
        test=text
        if name=='Computer':test=re.sub(r'\b(?:computer|data)_science\b','computer',test,flags=re.I)
        if name=='Social Science':test=re.sub(r'\b(?:social|political)_science\b','social studies',test,flags=re.I)
        if re.search(p,test,re.I):hits.add(name)
    # Hindi/Punjabi script identifies language of language homework, not a translated school notice.
    return hits

def classify(original,detail='',pdf_text='',kind='announcement'):
    primary=norm(original)
    evidence=norm(' '.join((primary,detail or '',pdf_text or '')))
    if re.search(r'\b(?:mock test schedule|schedule for mock tests|exam timetable|seating arrangement)\b',evidence,re.I):return 'Circular' if kind=='pdf' else 'General'
    if re.search(ADMIN,primary,re.I) or (kind=='pdf' and re.search(ADMIN,pdf_text or '',re.I) and not evidence_subjects(primary)):return 'Circular' if kind=='pdf' else 'General'
    # An explicit teacher label or readable language lesson is better than incidental PDF footer words.
    hit=evidence_subjects(primary)
    if len(hit)==1:return next(iter(hit))
    if len(hit)>1:return 'General'
    hit=evidence_subjects(evidence)
    if len(hit)==1:return next(iter(hit))
    if re.search(r'\bcircular\s*(?:no\.?|number)\b',evidence,re.I):return 'Circular' if kind=='pdf' else 'General'
    return 'General'

def validate_subject(value,original,detail='',pdf_text='',kind='announcement'):
    label=canonical(value,kind)
    if not label:return None
    expected=classify(original,detail,pdf_text,kind)
    # Reject clear subject contradictions; ambiguity stays open to model reasoning.
    if expected!='General' and label!=expected:return None
    if re.search(r'\b(?:mock test schedule|schedule for mock tests|exam timetable|seating arrangement)\b',original,re.I) and label!=('Circular' if kind=='pdf' else 'General'):return None
    if expected=='General' and re.search(ADMIN,original,re.I) and label!=('Circular' if kind=='pdf' else 'General'):return None
    return label
