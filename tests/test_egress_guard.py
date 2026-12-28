import json,tempfile,time,unittest
from unittest.mock import patch
import drive_backup as db
from retry_queue import Queue
from state_store import State

class EgressGuardTests(unittest.TestCase):
    def test_privacy_review_survives_fresh_runner_without_repeat_download(self):
        row={'id':'p','title':'Science notes','description':'Public study material','pdf_url':'https://edusecure.org/a.pdf'}
        folders={'PDFs':[],'Material metadata':[]}
        with tempfile.TemporaryDirectory() as one,tempfile.TemporaryDirectory() as two,patch.object(db,'client') as client,patch.object(db,'source_pdf',return_value=b'%PDF-1.7 fake') as download,patch.object(db,'pdf_text',return_value='student id private'),patch.object(db,'validate_pdf',return_value='a'*64):
            d=client.return_value;d.folder.side_effect=lambda n:n;d.index.side_effect=lambda n:folders[n]
            def put(parent,name,data,mime):
                folders[parent].append({'name':name,'id':'marker','md5Checksum':db.md5(data)})
                self.assertNotIn('student id',data.decode())
                self.assertNotIn('edusecure.org',data.decode())
                return 'marker'
            d.put.side_effect=put
            for state in [State(one),State(two)]:
                with self.assertRaisesRegex(db.BackupError,'drive_pdf_requires_privacy_review'):
                    db.save_record('pdf',row,state)
            self.assertEqual(download.call_count,1)
            self.assertEqual(len(folders['PDFs']),0)
            with self.assertRaisesRegex(db.BackupError,'drive_pdf_requires_privacy_review'):
                db.save_record('pdf',{**row,'pdf_url':'https://edusecure.org/b.pdf'},State(two))
            self.assertEqual(download.call_count,1)
    def test_privacy_backoff(self):
        with tempfile.TemporaryDirectory() as d:
            state=State(d);queue=Queue(state)
            queue.fail('x','drive_backup',db.BackupError('drive_pdf_requires_privacy_review'))
            self.assertGreaterEqual(state.data['retry_queue']['x']['next_attempt']-time.time(),604798)
            self.assertNotIn('x',queue.due())

if __name__=='__main__':unittest.main()
