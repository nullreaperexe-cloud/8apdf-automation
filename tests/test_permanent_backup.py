import tempfile, unittest, json
from unittest.mock import patch
from backup_budget import Budget, GuardError, CYCLE_BYTES, MONTH_BYTES
from state_store import State
import drive_backup as db

class FakeDrive:
    def __init__(self):
        self.files={'PDFs':[],'Material metadata':[],'Announcements':[]};self.blobs={};self.writes=0
    def folder(self,n):return n
    def index(self,p):return self.files[p]
    def read_manifest(self,i):return json.loads(self.blobs[i])
    def put(self,p,n,b,m):
        self.writes+=1;i=str(self.writes);self.blobs[i]=b
        self.files[p].append({'name':n,'id':i,'md5Checksum':db.md5(b),'size':len(b)});return i

class PermanentBackup(unittest.TestCase):
    def setUp(self):
        self.drive=FakeDrive();self.temp=tempfile.TemporaryDirectory();self.state=State(self.temp.name)
        self.row={'id':'synthetic','title':'Science notes','description':'Public study material','pdf_url':'https://www.8apdf.me/assets/study-pdfs/synthetic.pdf'}
        self.data=b'%PDF-1.7 synthetic';db.begin_cycle()
    def tearDown(self):
        db.begin_cycle();self.temp.cleanup()
    def test_metadata_edit_and_source_version_change(self):
        with patch.object(db,'client',return_value=self.drive),patch.object(db,'source_version',return_value={'size':len(self.data),'version':'v1','etag':'etag1'}) as v,patch.object(db,'source_pdf',return_value=self.data) as download,patch.object(db,'pdf_text',return_value='Science chapter notes'):
            self.assertTrue(db.save_record('pdf',self.row,self.state))
            self.assertFalse(db.save_record('pdf',{**self.row,'title':'Science updated title'},self.state))
            self.assertEqual(download.call_count,1)
            v.return_value={'size':len(self.data),'version':'v2','etag':'etag2'}
            db.save_record('pdf',self.row,self.state)
            self.assertEqual(download.call_count,2)
    def test_budget_caps_and_two_attempts(self):
        b=Budget()
        b.reserve(self.drive,20,'one');b.reserve(self.drive,20,'one')
        with self.assertRaisesRegex(GuardError,'drive_pdf_attempt_limit'):b.reserve(self.drive,20,'one')
        with self.assertRaisesRegex(GuardError,'drive_pdf_cycle_budget'):b.reserve(self.drive,CYCLE_BYTES,'two')
        self.assertEqual(b.reserved,40)
    def test_month_reservations_persist_fresh_worker(self):
        from datetime import datetime,timezone
        month=datetime.now(timezone.utc).strftime('%Y-%m')
        self.drive.put('Material metadata',f'backup-budget-v1-{month}-{MONTH_BYTES}-'+'a'*32+'.json',b'{}','application/json')
        with self.assertRaisesRegex(GuardError,'drive_pdf_month_budget'):Budget().reserve(self.drive,1,'one')
    def test_dry_run_no_get_or_put(self):
        db.begin_cycle(True)
        with patch.object(db,'client',return_value=self.drive),patch.object(db,'source_version',return_value={'size':123,'version':'v1','etag':'x'}),patch.object(db,'download') as get:
            with self.assertRaisesRegex(db.BackupError,'drive_dry_run_planned'):db.save_record('pdf',self.row,self.state)
            self.assertEqual(db._BUDGET.planned_bytes,123)
            self.assertEqual(db._BUDGET.received,0);self.assertEqual(self.drive.writes,0);get.assert_not_called()
    def test_supabase_binary_never_downloaded(self):
        row={**self.row,'pdf_url':'https://'+db.SUPABASE_HOST+'/storage/v1/object/public/study-pdfs/example.pdf'}
        with patch.object(db,'client',return_value=self.drive),patch.object(db,'download') as get:
            with self.assertRaisesRegex(db.BackupError,'drive_supabase_pdf_download_blocked'):db.save_record('pdf',row,self.state)
            get.assert_not_called()
    def test_permanent_review_across_new_cycle_and_changed_url(self):
        with patch.object(db,'client',return_value=self.drive),patch.object(db,'source_version',return_value=None),patch.object(db,'source_pdf',return_value=self.data) as get,patch.object(db,'pdf_text',return_value=''):
            with self.assertRaisesRegex(db.BackupError,'drive_pdf_requires_privacy_review'):db.save_record('pdf',self.row,self.state)
            db.begin_cycle()
            with self.assertRaisesRegex(db.BackupError,'drive_pdf_requires_privacy_review'):db.save_record('pdf',{**self.row,'pdf_url':self.row['pdf_url']+'2'},self.state)
            self.assertEqual(get.call_count,1)
