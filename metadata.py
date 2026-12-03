import hashlib,re,os,unicodedata
from datetime import datetime

def norm(v): return ' '.join(unicodedata.normalize('NFKC',str(v or '')).split())
def sha(v): return hashlib.sha256(v.encode() if isinstance(v,str) else v).hexdigest()
def private(*parts):
    text=norm(' '.join(map(str,parts))).casefold()
    names=[norm(n).casefold() for n in re.split('[,;\n]',os.getenv('EDUSECURE_PRIVATE_STUDENT_NAMES','')) if n.strip()]
    return any(re.search(r'(?<!\w)'+re.escape(n)+r'(?!\w)',text) for n in names) or bool(re.search(r'\b(your (child|ward|son|daughter)|student (id|name)|admission (no|number)|roll no|fee (due|receipt|balance)|report card|individual attendance|medical record|parent contact)\b',text,re.I))

def date_of(text):
    for pat,formats in [(r'\b[A-Za-z]{3,9} \d{1,2}, \d{4}\b',['%b %d, %Y','%B %d, %Y']),(r'\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b',['%d-%m-%Y','%d/%m/%Y']),(r'\b\d{4}-\d{2}-\d{2}\b',['%Y-%m-%d'])]:
        for value in re.findall(pat,text):
            for fmt in formats:
                try: return datetime.strptime(value,fmt).date().isoformat()
                except ValueError: pass
    return ''

def subject(text):
    for name,pattern in [('Mathematics',r'\bmath(?:s|ematics)?\b'),('Science',r'\bscience\b'),('English',r'\benglish\b'),('Hindi',r'\bhindi\b'),('Punjabi',r'\bpunjabi\b'),('Social Science',r'\b(social science|social studies|history|geography|civics|sst)\b'),('Computer',r'\b(computer|ict)\b')]:
        if re.search(pattern,text,re.I): return name
    return 'General'

def title(text,fallback):
    for line in str(text).splitlines():
        line=norm(line); line=re.sub(r'^(dear (parents|students)[,:]?\s*|attachment\s*[:.-]?\s*)','',line,flags=re.I)
        if len(line)>=6 and not (date_of(line)==line or re.fullmatch(r'(view|download|attachment|school diary|circular|announcement)',line,re.I)):
            return line if len(line)<=72 else (line[:73].rsplit(' ',1)[0] or line[:72])[:72]
    return fallback
