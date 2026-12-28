"""Fail-closed PDF backup budget. Reservations persist in private Drive metadata."""
from datetime import datetime, timezone
import re, uuid

CYCLE_BYTES = 16 * 1024 * 1024
MONTH_BYTES = 256 * 1024 * 1024

class GuardError(RuntimeError):
    def __init__(self, code): super().__init__(code); self.safe_code=code

class Budget:
    def __init__(self):
        self.reserved=0; self.received=0; self.files=0; self.stops=0
        self.planned_files=0; self.planned_bytes=0; self.attempts={}
    def reserve(self, drive, size, key, dry=False):
        if type(size) is not int or not 0<size<=CYCLE_BYTES:
            self.stops+=1; raise GuardError('drive_pdf_size_unknown_or_too_large')
        if self.attempts.get(key,0)>=2:
            self.stops+=1; raise GuardError('drive_pdf_attempt_limit')
        if self.reserved+size>CYCLE_BYTES:
            self.stops+=1; raise GuardError('drive_pdf_cycle_budget')
        month=datetime.now(timezone.utc).strftime('%Y-%m')
        parent=drive.folder('Material metadata')
        pattern=re.compile(r'backup-budget-v1-'+month+r'-(\d+)-[0-9a-f]{32}\.json')
        # Existing worker uses a single GitHub Actions concurrency group. A new
        # immutable reservation is written BEFORE any download and never deleted.
        spent=0
        for row in drive.index(parent):
            name=str(row.get('name',''))
            if not name.startswith('backup-budget-v1-'+month+'-'): continue
            match=pattern.fullmatch(name)
            if not match or not row.get('id') or not row.get('md5Checksum'):
                self.stops+=1; raise GuardError('drive_pdf_budget_unverified')
            spent+=int(match.group(1))
        if spent+(self.reserved if dry else 0)+size>MONTH_BYTES:
            self.stops+=1; raise GuardError('drive_pdf_month_budget')
        if not dry:
            name=f'backup-budget-v1-{month}-{size}-{uuid.uuid4().hex}.json'
            payload=b'{"reservation":"backup-download"}'
            drive.put(parent,name,payload,'application/json')
        self.reserved+=size
        self.attempts[key]=self.attempts.get(key,0)+1
        if dry:
            self.planned_files+=1; self.planned_bytes+=size
    def read(self,n): self.received+=n
