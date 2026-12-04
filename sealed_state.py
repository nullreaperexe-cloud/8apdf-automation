"""Authenticated encryption for runtime state; never upload plaintext caches."""
import json,os,sys,tempfile
from pathlib import Path
from cryptography.fernet import Fernet,InvalidToken
from state_store import FILES,atomic_write
STATE_NAMES=tuple(x for x in FILES if x!='sync_report')
def cipher():
    key=os.environ.get('SYNC_STATE_KEY','').strip()
    if not key:raise RuntimeError('SYNC_STATE_KEY required')
    return Fernet(key.encode('ascii'))
def seal(root,target,box):
    root=Path(root);target=Path(target)
    payload={}
    for name in STATE_NAMES:
        p=root/(name+'.json')
        if p.exists():
            value=json.loads(p.read_text())
            if not isinstance(value,dict):raise RuntimeError('Invalid state type')
            payload[name]=value
    if not payload:return False
    encrypted=box.encrypt(json.dumps({'version':1,'state':payload},ensure_ascii=False,separators=(',',':')).encode())
    target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd,tmp=tempfile.mkstemp(dir=target.parent)
    try:
        with os.fdopen(fd,'wb') as out:out.write(encrypted);out.flush();os.fsync(out.fileno())
        os.replace(tmp,target)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return True
def restore(root,target,box):
    root=Path(root);target=Path(target)
    if not target.exists():return False
    payload=json.loads(box.decrypt(target.read_bytes()))
    if payload.get('version')!=1 or not isinstance(payload.get('state'),dict):raise RuntimeError('Invalid encrypted state')
    state=payload['state']
    if not set(state)<=set(STATE_NAMES) or any(not isinstance(v,dict) for v in state.values()):raise RuntimeError('Invalid encrypted state')
    for name,value in state.items():atomic_write(root/(name+'.json'),value)
    return True
def main():
    try:
        box=cipher()
        if sys.argv[1]=='seal':ok=seal('.runtime','.runtime-sealed/state.enc',box)
        elif sys.argv[1]=='restore':ok=restore('.runtime','.runtime-sealed/state.enc',box)
        else:raise RuntimeError('Unknown state operation')
        print('Encrypted progress checkpoint' if ok else 'No prior progress checkpoint')
        return 0
    except (OSError,ValueError,RuntimeError,InvalidToken,IndexError):
        print('Encrypted state unavailable or invalid; check private key and cache configuration')
        return 1
if __name__=='__main__':raise SystemExit(main())
