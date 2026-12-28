from datetime import datetime, timezone
from uuid import uuid4
from state_store import atomic_write
from config import ROOT

COUNTS='cycles drive_pdf_downloaded drive_pdf_download_bytes drive_pdf_planned drive_pdf_planned_bytes drive_guard_stops drive_version_unverified drive_records_checked drive_already_present drive_skipped_private_or_incomplete drive_backed_up drive_backup_failed metadata_updated records_audited source_messages_discovered source_messages_opened source_messages_failed source_messages_retried source_messages_skipped source_messages_deferred out_of_scope_messages attachments_found pdf_candidates pdf_uploaded pdf_duplicates pdf_failed announcements_created announcement_duplicates announcements_retried announcements_failed private_messages_skipped remaining_retry_items'.split()
def retry_in_scope(row):
    if row.get('kind')=='ai_metadata':return False
    return row.get('kind')!='message' or (isinstance(row.get('source'),dict) and row['source'].get('section')=='Dashboard')

def now(): return datetime.now(timezone.utc).isoformat()
class Report:
    def __init__(self,mode):
        self.data={k:0 for k in COUNTS}; self.data.update(run_id=str(uuid4()),started_at=now(),finished_at=None,mode=mode,dashboard_bottom_confirmed=False,reconciliation_complete=False,failures=[],warnings=[],missing_items=[])
    def inc(self,key,n=1): self.data[key]+=n
    def error(self,key,exc):
        response=getattr(exc,'response',None)
        code=getattr(exc,'safe_code',None) or ('http_'+str(response.status_code) if response is not None else type(exc).__name__)
        self.data['failures'].append({'identity':key,'type':type(exc).__name__,'reason':code})
    def warn(self,code): self.data['warnings'].append(code)
    def save(self,state,finish=False):
        self.data['remaining_retry_items']=sum(retry_in_scope(v) for v in state.data['retry_queue'].values())
        self.data['out_of_scope_messages']=sum(not retry_in_scope(v) for v in state.data['retry_queue'].values())
        if finish: self.data['finished_at']=now()
        atomic_write(state.root/'sync_report.json',self.data)
