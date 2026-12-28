import time, random, hashlib
MAX_ATTEMPTS=8

def backoff(attempt): return min(21600, 30*2**min(attempt-1,10))*(1+random.random()*.25)

class Queue:
    def __init__(self,state): self.state=state
    def fail(self,key,kind,exc,source=None,permanent=False):
        now=time.time(); old=self.state.data['retry_queue'].get(key,{})
        n=old.get('attempt_count',0)+1
        # Never persist arbitrary exception strings, signed URLs, or unreviewed student text.
        row={'identity':key,'kind':kind,'error_type':type(exc).__name__,'error_message':getattr(exc,'safe_code','operation_failed'),'attempt_count':n,'first_seen':old.get('first_seen',now),'last_attempt':now,'next_attempt':now+(604800 if kind=='drive_backup' and getattr(exc,'safe_code',None)=='drive_pdf_requires_privacy_review' else backoff(n)),'source':source or {},'status':'permanently_failed' if permanent or (kind not in ('message','ai_metadata','drive_backup') and n>=MAX_ATTEMPTS) else 'retry_pending'}
        self.state.set('retry_queue',key,row); self.state.set('failed_items',key,row)
        return row['status']
    def due(self):
        return {k:v for k,v in self.state.data['retry_queue'].items() if (v['status']=='retry_pending' or (v.get('kind')=='ai_metadata' and v['status']=='pending_backend_update')) and v['next_attempt']<=time.time()}
    def clear(self,key):
        for name in ('retry_queue','failed_items'):
            self.state.data[name].pop(key,None); self.state.save(name)
