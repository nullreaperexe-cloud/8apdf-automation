import json, os, tempfile, fcntl
from pathlib import Path
from contextlib import contextmanager
from config import ROOT

FILES = ('message_state','attachment_state','retry_queue','sync_cursor','sync_report','failed_items')

def atomic_write(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.state-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False, indent=2); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
        d = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(d)
        finally: os.close(d)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

class State:
    def __init__(self, root=ROOT):
        self.root=Path(root); self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.data={}
        for name in FILES:
            p=self.root/(name+'.json')
            self.data[name]=json.loads(p.read_text()) if p.exists() else {}
    def save(self, name): atomic_write(self.root/(name+'.json'), self.data[name])
    def set(self, name, key, value):
        self.data[name][key]=value; self.save(name)
    def transition(self, key, status, **fields):
        current=self.data['message_state'].get(key,{})
        self.set('message_state',key,{**current,**fields,'status':status})

@contextmanager
def lock(root=ROOT):
    p=Path(root)/'locks'; p.mkdir(parents=True,exist_ok=True)
    with open(p/'sync.lock','a') as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try: yield
        finally: fcntl.flock(f,fcntl.LOCK_UN)
