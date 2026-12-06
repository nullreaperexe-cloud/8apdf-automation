import unittest,tempfile,os,json
from pathlib import Path
from unittest.mock import patch,Mock
import requests
import message_scanner as s,attachment_extractor as a,pdf_pipeline as p,announcement_pipeline as ann,supabase_gateway as g
from metadata import private
from state_store import State,atomic_write
from retry_queue import Queue,backoff
from reports import Report
from sync import eligible,confirm,process

class Core(unittest.TestCase):
    def test_id(self):
        self.assertEqual(s.identity({'url':'https://edusecure.org/Announcement.aspx?Id=12'}),s.identity({'url':'https://edusecure.org/Announcement.aspx?Id=12&x=2'}))
    def test_same_date(self):
        a={'date':'2026-12-03','detail':'Math homework','attachments':[]};b={**a,'detail':'Science homework'};self.assertNotEqual(s.identity(a),s.identity(b))
    def test_multiple_attachments(self):
        nodes=[{'selector':'#a','label':'Attachment','attrs':['/one.pdf']},{'selector':'#b','label':'Download','attrs':["window.open('/two.pdf')"]},{'selector':'#c','label':'Attachment','attrs':['/one.pdf']}]
        self.assertEqual(len(a.candidates(nodes,'https://edusecure.org/page')),2)
    def test_canonical_url(self):self.assertEqual(g.canonical_url('https://EDUSECURE.org:443/test.pdf?Id=1#page=2'),'https://edusecure.org/test.pdf?Id=1')
    def test_invalid_pdf(self):
        with self.assertRaises(p.InvalidPDF):p.validate_pdf(b'<html>login</html>')
        self.assertEqual(len(p.validate_pdf(b'%PDF-1.7')),64)
    def test_duplicate(self):
        record={'id':'x','pdf_url':'https://edusecure.org/a.pdf'}
        with patch.object(g,'inventory',side_effect=[[record],[]]),patch.object(g,'call') as call:
            self.assertEqual(g.Gateway().publish('pdf',record),'duplicate');call.assert_not_called()
    def test_timeout_safety(self):
        record={'id':'x','pdf_url':'https://edusecure.org/a.pdf'}
        with patch.object(g,'inventory',side_effect=[[],[],[],[],[record],[]]),patch.object(g,'call',side_effect=requests.Timeout) as call:
            self.assertEqual(g.Gateway().publish('pdf',record),'duplicate');call.assert_called_once()
    def test_unconfirmed_write(self):
        record={'id':'x','pdf_url':'https://edusecure.org/a.pdf'}
        with patch.object(g,'inventory',side_effect=[[],[],[],[]]),patch.object(g,'call',return_value={'ok':True}):
            with self.assertRaises(RuntimeError):g.Gateway().publish('pdf',record)
    def test_cloudflare_fallback(self):
        msg={'id':'x','date':'2026-12-03','text':'Science homework for all students','detail':'Read chapter 2'}
        with patch.dict(os.environ,{'CLOUDFLARE_API_TOKEN':'dummy','CLOUDFLARE_ACCOUNT_ID':'a'*32}),patch.object(ann.requests,'post',side_effect=requests.Timeout):
            row=ann.build(msg,[]);self.assertEqual(row['ai_status'],'pending');self.assertTrue(row['title']);self.assertEqual(row['original_message'],msg['text'])
    def test_cloudflare_success(self):
        response=Mock()
        response.__enter__=Mock(return_value=response)
        response.__exit__=Mock(return_value=False)
        response.json.return_value={'choices':[{'message':{'content':'{"title":"Science homework","description":"Complete the science homework.","subject":"Science"}'}}]}
        with patch.dict(os.environ,{'CLOUDFLARE_API_TOKEN':'dummy','CLOUDFLARE_ACCOUNT_ID':'a'*32}),patch.object(ann.requests,'post',return_value=response) as post:
            self.assertEqual(ann.ai_title('Science homework for all students')[0:2],('Science Homework','complete'))
            self.assertIn('/ai/run/',post.call_args.args[0])
            response.json.return_value={'choices':[{'message':{'content':'{"title":"Invented exam","description":"Attend the invented exam."}'}}]}
            self.assertEqual(ann.ai_title('Science homework for all students')[1],'pending')
    def test_message_retry_not_abandoned(self):
        with tempfile.TemporaryDirectory() as t:
            q=Queue(State(t))
            for _ in range(10): status=q.fail('x','message',RuntimeError(),{})
            self.assertEqual(status,'retry_pending')
    def test_private(self):
        self.assertTrue(private('Your child was absent'));self.assertFalse(private('All students: complete homework'))
    def test_atomic(self):
        with tempfile.TemporaryDirectory() as t:
            f=Path(t)/'x.json';atomic_write(f,{'x':1});atomic_write(f,{'x':2});self.assertEqual(json.loads(f.read_text()),{'x':2});self.assertEqual(list(Path(t).iterdir()),[f])
    def test_backoff(self):
        self.assertGreater(backoff(3),backoff(2))
        with tempfile.TemporaryDirectory() as t:
            q=Queue(State(t));q.fail('id','message',RuntimeError('secret'),{});self.assertEqual(q.due(),{});self.assertNotIn('secret',json.dumps(q.state.data))
    def test_bottom(self):
        pr=s.ScrollProgress();m={'top':90,'height':100,'client':10};self.assertFalse(pr.update(m,1));self.assertFalse(pr.update(m,0));self.assertFalse(pr.update(m,0));self.assertTrue(pr.update(m,0))
    def test_no_progress(self):
        pr=s.ScrollProgress();m={'top':30,'height':100,'client':10}
        for i in range(10):self.assertFalse(pr.update(m,0))
        self.assertGreaterEqual(pr.stalled,8)
    def test_detail_without_url_change(self):
        old={'url':'same','body':'dashboard','detail':False,'cards':4};new={'url':'same','body':'Message details: homework','detail':True,'cards':0};self.assertTrue(s.detail_detect(old,new,'homework'));self.assertFalse(s.detail_detect(old,old,'homework'))
    def test_scoped_modal_detection(self):
        old={'url':'same','body':'Dashboard Science chapter exercise','cards':4,'scope_text':''}
        new={**old,'scope_text':'Science chapter exercise complete questions','body':old['body']+' complete questions'}
        self.assertTrue(s.detail_detect(old,new,'Science chapter exercise'))
        self.assertFalse(s.detail_detect(old,{**new,'scope_text':'Fee payment portal'},'Science chapter exercise'))
    def test_no_unrelated_attachment_transition(self):
        old={'url':'same','body':'Dashboard Science chapter exercise','cards':4,'attachments':0}
        new={**old,'body':old['body']+' unrelated','attachments':1}
        self.assertFalse(s.detail_detect(old,new,'Science chapter exercise'))
    def test_exact_url_does_not_accept_login(self):
        old={'url':'dashboard','body':'Dashboard','cards':4}
        new={'url':'detail','body':'Login page with form and password','cards':0,'login':True}
        self.assertFalse(s.detail_detect(old,new,'homework','detail'))
    def test_postback_navigation_with_preview(self):
        old={'url':'https://edusecure.org/ManavMangal88/ParentApp/Dashboard.aspx','body':'Dashboard Computer Kindly be informed PDF of all chapters','cards':0,'dashboard_rows':5}
        new={'url':'https://edusecure.org/ManavMangal88/ParentApp/Announcement.aspx?Id=123','body':'Computer Kindly be informed PDF of all chapters done will be shared after exams','cards':0,'dashboard_rows':0,'message_headings':1}
        self.assertTrue(s.detail_detect(old,new,'Circular Dec 04, 2026 Computer Kindly be informed PDF of all chapters'))
        self.assertFalse(s.detail_detect(old,{**new,'body':'Unrelated notice about sports','message_headings':1},'Computer Kindly be informed PDF of all chapters'))
        self.assertFalse(s.detail_detect(old,{**new,'dashboard_rows':5},'Computer Kindly be informed PDF of all chapters'))
        # Actual observed EduSecure postback: detail route, matching preview,
        # one retained dashboard link and one message heading.
        self.assertTrue(s.detail_detect(old,{**new,'dashboard_rows':1},'Computer Kindly be informed PDF of all chapters'))
        self.assertFalse(s.detail_detect(old,{**new,'dashboard_rows':1,'message_headings':3},'Computer Kindly be informed PDF of all chapters'))
        self.assertFalse(s.detail_detect(old,{**new,'dashboard_rows':1,'login':True},'Computer Kindly be informed PDF of all chapters'))
    def test_future_pdf_notice(self):
        from sync import promised_attachment
        self.assertFalse(promised_attachment('PDF of all chapters done will be shared after exams.'))
        self.assertTrue(promised_attachment('Please find the attached PDF.'))
    def test_failed_open_retry(self):
        card={'key':'abc','section':'Dashboard','offset':0,'card':'#x','text':'School circular','url':'https://edusecure.org/Announcement.aspx?Id=1'}
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'SYNC_ENABLE_PUBLISH':'1'}),patch('sync.browser.section',return_value=True),patch('sync.scan.restore_position'),patch('sync.scan.cards',return_value=[]),patch('sync.scan.open_card',side_effect=s.OpenFailed),patch('sync.browser.diagnostics'):
            st=State(t);r=Report('normal');process(Mock(),card,Mock(),st,Queue(st),r,'normal');self.assertEqual(st.data['message_state']['abc']['status'],'retry_pending');self.assertIn('abc',st.data['retry_queue'])
    def test_full(self):
        with tempfile.TemporaryDirectory() as t:
            st=State(t);c={'key':'old','date':'2000-01-01'};st.transition('old','duplicate');self.assertTrue(eligible(c,'normal',st));self.assertTrue(eligible(c,'full',st))
    def test_audit(self):
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'SYNC_ENABLE_PUBLISH':'1'}):
            st=State(t);r=Report('audit');gateway=Mock();gateway.find.return_value=None;self.assertEqual(confirm(gateway,'announcement',{'id':'x'},'audit',st,r),'missing');gateway.publish.assert_not_called();self.assertEqual(len(r.data['missing_items']),1)
    def test_live_audit_then_immediate_publish(self):
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'SYNC_ENABLE_PUBLISH':'1'}):
            st=State(t);r=Report('normal');gateway=Mock()
            gateway.find.return_value=None;gateway.publish.return_value='inserted'
            events=[]
            gateway.find.side_effect=lambda *args:events.append('audit')
            gateway.publish.side_effect=lambda *args:(events.append('publish') or 'inserted')
            record={'id':'x'}
            self.assertEqual(confirm(gateway,'announcement',record,'normal',st,r,enhance=lambda row:events.append('enhance')),'inserted')
            self.assertEqual(events,['audit','enhance','publish'])
            self.assertEqual(r.data['announcements_created'],1)
            self.assertEqual(r.data['records_audited'],1)
    def test_live_duplicate_skips_ai_and_write(self):
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'SYNC_ENABLE_PUBLISH':'1'}):
            st=State(t);r=Report('normal');gateway=Mock();gateway.find.return_value={'id':'x'};enhance=Mock()
            self.assertEqual(confirm(gateway,'announcement',{'id':'x'},'normal',st,r,enhance=enhance),'duplicate')
            enhance.assert_not_called();gateway.publish.assert_not_called()
    def test_legacy_normalized_duplicate(self):
        record={'id':'new','original_message':'Complete  homework','message_date':'2026-12-04T00:00:00Z','attachment_url':''}
        row={'id':'edusecure-'+'a'*32,'published':True,'original_message':'complete homework','message_date':'2026-12-04','attachment_url':''}
        self.assertTrue(g.match(row,record,'announcement'))
        self.assertFalse(g.match({**row,'message_date':'2026-12-03'},record,'announcement'))
        self.assertFalse(g.match({**row,'attachment_url':'https://edusecure.org/a.pdf'},record,'announcement'))
    def test_detail_id(self):
        self.assertTrue(s.has_detail_id('https://edusecure.org/Announcement.aspx?Id=123'))
        self.assertFalse(s.has_detail_id('https://edusecure.org/Announcement.aspx'))
    def test_card_metadata_rewrite(self):
        import card_metadata as cm
        evidence='Science tests for reference. Read chapter 2.'
        self.assertEqual(cm.validate({'title':'Science Test Revision','description':'Review the science tests and read chapter 2.'},evidence)['title'],'Science Test Revision')
        self.assertIsNone(cm.validate({'title':'Science Dec 04, 2026','description':'Review the science tests.'},evidence))
        self.assertIsNone(cm.validate({'title':'Science Test Revision','description':'Read chapter 9 for science.'},evidence))
    def test_clean_card_fallback(self):
        import card_metadata as cm
        row=cm.fallback('Circular\nDec 04, 2026\nDear students PFA PDF of Science tests for your reference.\nRegards\nScience Teacher\nPay Now Class Test Circular')
        self.assertEqual(row['title'],'Science Tests')
        self.assertNotIn('Pay Now',row['description'])
        self.assertNotIn('Dec 04',row['description'])
    def test_semantic_announcement_title_and_no_truncation(self):
        import card_metadata as cm
        source='Good evening, dear students. Kindly bring your test notebook tomorrow and unchecked notebooks, if any. You may also submit the library book tomorrow.\nRegards,\nEnglish teacher.'
        row=cm.fallback(source)
        self.assertIn('Notebook and Library Book Reminder',row['title'])
        self.assertNotRegex(row['title'].lower(),r'dear|kindly|your|unchecked
        import card_metadata as cm
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        response.json.return_value={'choices':[{'message':{'content':'{"title":"Science Test Revision","description":"Review the science tests.","subject":"Science"}'}}]}
        with patch.dict(os.environ,{'CLOUDFLARE_API_TOKEN':'dummy','CLOUDFLARE_ACCOUNT_ID':'a'*32}),patch.object(cm.requests,'post',return_value=response):
            copy,status,_=cm.generate('Science tests for reference')
            self.assertEqual(status,'complete');self.assertEqual(copy['title'],'Science Test Revision')
    def test_cloudflare_wrapped_and_fenced_response(self):
        import card_metadata as cm
        obj={'title':'Science Revision','description':'Review the science test papers.'}
        self.assertEqual(cm.parse_response({'result':{'response':obj}}),obj)
        self.assertEqual(cm.parse_response({'choices':[{'message':{'content':'```json\n'+json.dumps(obj)+'\n```'}}]}),obj)
        self.assertIsNone(cm.parse_response({'choices':[{'message':{'content':None}}]}))
    def test_ai_pending_repair(self):
        from sync import retry_ai
        import card_metadata as cm
        with tempfile.TemporaryDirectory() as t:
            st=State(t);q=Queue(st);r=Report('normal');gateway=Mock()
            gateway.rows={'announcement':[{'id':'x','ai_status':'pending','original_message':'Science tests for reference','raw':{}}]}
            gateway.update_metadata.return_value=True
            q.fail('ai-x','ai_metadata',RuntimeError(),{'record_id':'x'})
            with patch.object(cm,'generate',return_value=({'title':'Science Revision','description':'Review the science tests.'},'complete','model')):
                retry_ai('ai-x',st.data['retry_queue']['ai-x'],gateway,st,q,r)
            self.assertNotIn('ai-x',st.data['retry_queue']);gateway.update_metadata.assert_called_once()
            self.assertEqual(r.data['metadata_updated'],1)
    def test_editor_examples_are_separate_from_input(self):
        import card_metadata as cm,json
        m=cm.examples_for('pdf',{'message':'Read Light chapter 16','detail':'','pdf_excerpt':''})
        self.assertEqual(m[0]['role'],'system')
        self.assertEqual(json.loads(m[-1]['content'])['message'],'Read Light chapter 16')
        self.assertGreaterEqual(sum(x['role']=='assistant' for x in m),2)
    def test_editor_rejects_false_attachment(self):
        import card_metadata as cm
        self.assertIsNone(cm.validate({'title':'Computer Study Materials','description':'Download the attached PDF.'},'Computer PDF will be shared after exams.'))
    def test_editor_preserves_curated_cards(self):
        import card_metadata as cm
        old={'title':'Fractions in Disguise Practice Worksheet','description':'Complete the worksheet on Fractions in Disguise.'}
        self.assertFalse(cm.should_replace(old,{'title':'Mathematics Chapter Revision','description':'Revise the mathematics chapter.'}))
        self.assertTrue(cm.should_replace({'title':'Dec 04, 2026','description':'Dear students revise science.'},{'title':'Science Revision','description':'Revise science.'}))
    def test_editor_rejects_phone_and_signatures(self):
        import card_metadata as cm
        self.assertIsNone(cm.validate({'title':'9876911222 Science Notes','description':'Review the science notes.'},'9876911222 Science notes'))
        self.assertIsNone(cm.validate({'title':'Science Notes','description':'Dear students review science notes.'},'Dear students review science notes.'))
    def test_editor_translated_source(self):
        import card_metadata as cm
        self.assertIsNotNone(cm.validate({'title':'Hindi Poem Reading','description':'The poem was read in class.'},'Class Work: कविता का पठन किया गया।'))
    def test_drive_backup_after_confirmed_write(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'SYNC_ENABLE_PUBLISH':'1','GDRIVE_BACKUP_ENABLED':'1'}):
            st=State(t);r=Report('normal');gw=Mock();gw.find.return_value=None;events=[]
            gw.publish.side_effect=lambda *a:(events.append('publish') or 'inserted')
            gw.find.side_effect=[None,{'id':'x','title':'Saved','description':'Saved description.'}]
            with patch.object(db,'confirmed',side_effect=lambda *a,**k:events.append('drive')):
                self.assertEqual(confirm(gw,'announcement',{'id':'x'},'normal',st,r),'inserted')
                self.assertEqual(events,['publish','drive'])
    def test_drive_failure_independent_and_retryable(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'GDRIVE_BACKUP_ENABLED':'1','SYNC_ENABLE_PUBLISH':'1'}):
            st=State(t);r=Report('normal');gw=Mock();gw.find.side_effect=[None,{'id':'x','title':'Saved','description':'Saved description.'}];gw.publish.return_value='inserted'
            with patch.object(db,'save_record',side_effect=db.BackupError('drive_offline')):
                self.assertEqual(confirm(gw,'announcement',{'id':'x'},'normal',st,r),'inserted')
            self.assertEqual(r.data['announcements_created'],1);self.assertEqual(r.data['drive_backup_failed'],1)
            self.assertTrue(any(x['kind']=='drive_backup' for x in st.data['retry_queue'].values()))
    def test_drive_append_only_record(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.object(db,'client') as client:
            st=State(t);row={'id':'x','title':'Science Notes','description':'Review the science notes.','raw':{'secret':'never archive'}}
            client.return_value.folder.return_value='folder'
            files=[];client.return_value.index.return_value=files
            def put(parent,name,data,mime):
                files.append({'name':name,'id':'file','md5Checksum':db.md5(data)});return 'file'
            client.return_value.put.side_effect=put
            self.assertTrue(db.save_record('announcement',row,st))
            self.assertFalse(db.save_record('announcement',row,st))
            args=client.return_value.put.call_args.args
            self.assertNotIn(b'secret',args[2])
            client.return_value.put.assert_called_once()
    def test_drive_audit_never_writes(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'GDRIVE_BACKUP_ENABLED':'1','SYNC_ENABLE_PUBLISH':'1'}),patch.object(db,'confirmed') as backup:
            st=State(t);r=Report('audit');gw=Mock();gw.find.return_value=None
            self.assertEqual(confirm(gw,'announcement',{'id':'x'},'audit',st,r),'missing')
            backup.assert_not_called()
    def test_subject_classification_and_aliases(self):
        from subject_classifier import classify,validate_subject
        self.assertEqual(classify('Computer Science: Data Science and Python'), 'Computer')
        self.assertEqual(classify('COMPUTER SCIENCE: DATA SCIENCE'), 'Computer')
        self.assertEqual(classify('Social Science: Judiciary'), 'Social Science')
        self.assertEqual(classify('Economics: Population Dynamics'), 'Social Science')
        self.assertEqual(classify('Political Science: Judiciary'), 'Social Science')
        self.assertEqual(classify('ਪਾਠ ਮਾਂ ਦੇ ਪ੍ਰਸ਼ਨ ਉੱਤਰ'), 'Punjabi')
        self.assertEqual(classify('पाठ मत बांधो'), 'Hindi')
        self.assertEqual(classify('French: Les adjectifs'), 'French')
        self.assertEqual(classify('No Bag Day competition',kind='pdf'), 'Circular')
        self.assertEqual(classify('Mock test schedule: Science, English, Maths'), 'General')
        self.assertIsNone(validate_subject('Science','Computer Science: Python'))
        self.assertEqual(validate_subject('Economics','Economics: Population Dynamics'),'Social Science')
        self.assertIsNone(validate_subject('Random Label','Read chapter 1'))
    def test_public_state_encrypted_and_authenticated(self):
        from sealed_state import seal,restore
        from cryptography.fernet import Fernet,InvalidToken
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)/'source';target=Path(t)/'state.enc';dest=Path(t)/'restored'
            st=State(root);st.set('retry_queue','x',{'locator':'sensitive source example'})
            box=Fernet(Fernet.generate_key())
            self.assertTrue(seal(root,target,box))
            self.assertNotIn(b'sensitive source example',target.read_bytes())
            self.assertTrue(restore(dest,target,box))
            self.assertEqual(State(dest).data['retry_queue'],st.data['retry_queue'])
            with self.assertRaises(InvalidToken):restore(dest,target,Fernet(Fernet.generate_key()))
    def test_public_report_excludes_source_and_errors(self):
        from public_report import safe_report
        row=safe_report({'pdf_uploaded':2,'failures':[{'identity':'secret','reason':'private'}],'warnings':['private'],'missing_items':[{'url':'private'}]})
        self.assertEqual(row['pdf_uploaded'],2)
        self.assertEqual(row['failure_count'],1)
        self.assertNotIn('secret',json.dumps(row))
        self.assertNotIn('"private"',json.dumps(row))
    def test_drive_oauth_prefers_complete_packed_credentials(self):
        import drive_backup as db
        packed={'client_id':'packed-id','client_secret':'packed-secret','refresh_token':'packed-token'}
        with patch.dict(os.environ,{'GDRIVE_BACKUP_OAUTH_JSON':json.dumps(packed),'GDRIVE_BACKUP_CLIENT_ID':'other-id','GDRIVE_BACKUP_CLIENT_SECRET':'other-secret','GDRIVE_BACKUP_REFRESH_TOKEN':'other-token'},clear=True):
            sets=db.credential_sets()
            self.assertEqual(sets[0],('packed',packed))
            self.assertEqual(sets[1][1]['client_id'],'other-id')
            self.assertEqual(sets[1][1]['refresh_token'],'other-token')
    def test_drive_oauth_nested_client_token(self):
        import drive_backup as db
        with patch.dict(os.environ,{'GDRIVE_BACKUP_OAUTH_JSON':json.dumps({'installed':{'client_id':'id','client_secret':'secret'}}),'GDRIVE_BACKUP_REFRESH_TOKEN':'token'},clear=True):
            self.assertEqual(db.credential_sets()[0][1],{'client_id':'id','client_secret':'secret','refresh_token':'token'})
    def test_drive_oauth_fallback_and_safe_error(self):
        import drive_backup as db
        failed=Mock();failed.__enter__=Mock(return_value=failed);failed.__exit__=Mock(return_value=False)
        failed.ok=False;failed.status_code=400;failed.json.return_value={'error':'invalid_grant','error_description':'never log this'}
        success=Mock();success.__enter__=Mock(return_value=success);success.__exit__=Mock(return_value=False)
        success.ok=True;success.json.return_value={'access_token':'test-token'}
        with patch.object(db.requests,'post',side_effect=[failed,success]) as post:
            self.assertEqual(db.refresh_access([('packed',{}),('separate',{})])['access_token'],'test-token')
            self.assertEqual(post.call_count,2)
        with patch.object(db.requests,'post',return_value=failed):
            with self.assertRaisesRegex(db.BackupError,'^drive_oauth_invalid_grant$'):db.refresh_access([('packed',{})])
    def test_drive_oauth_does_not_mix_mismatched_clients(self):
        import drive_backup as db
        with patch.dict(os.environ,{'GDRIVE_BACKUP_OAUTH_JSON':json.dumps({'web':{'client_id':'id','client_secret':'secret'}}),'GDRIVE_BACKUP_CLIENT_ID':'other','GDRIVE_BACKUP_REFRESH_TOKEN':'token'},clear=True):
            with self.assertRaisesRegex(db.BackupError,'drive_oauth_credentials_incomplete'):db.credential_sets()
    def test_dashboard_is_only_allowed_section(self):
        import browser
        self.assertEqual(browser.SECTIONS,('Dashboard',))
        driver=Mock()
        for section in ('Circular','Announcement','School Diary','Homework','Classwork'):
            self.assertFalse(browser.section(driver,section))
        driver.get.assert_not_called()
        from config import START_URL
        driver.current_url=START_URL
        with patch.object(browser.time,'sleep'):
            self.assertTrue(browser.section(driver,'Dashboard'))
        driver.get.assert_called_once_with(START_URL)
    def test_archive_retry_cannot_open_or_publish(self):
        from reports import retry_in_scope
        with tempfile.TemporaryDirectory() as t:
            st=State(t);r=Report('normal');q=Queue(st);gw=Mock();driver=Mock()
            card={'key':'archive','section':'Circular','offset':0,'card':'#x'}
            q.fail('archive','message',RuntimeError(),card)
            q.fail('dashboard','message',RuntimeError(),{'section':'Dashboard'})
            process(driver,card,gw,st,q,r,'normal',in_section=True)
            driver.assert_not_called();gw.assert_not_called()
            self.assertFalse(retry_in_scope(st.data['retry_queue']['archive']))
            self.assertTrue(retry_in_scope(st.data['retry_queue']['dashboard']))
            r.save(st)
            self.assertEqual(r.data['remaining_retry_items'],1)
            self.assertEqual(r.data['out_of_scope_messages'],1)
            self.assertIn('archive',st.data['retry_queue'])
    def test_drive_deleted_announcement_is_restored_without_ai(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.object(db,'client') as client,patch('card_metadata.generate') as ai:
            st=State(t);row={'id':'x','title':'Existing title','description':'Existing description.','subject':'Hindi'}
            files=[];d=client.return_value;d.folder.return_value='ann';d.index.return_value=files
            def put(parent,name,data,mime):
                files.append({'name':name,'id':'file','md5Checksum':db.md5(data)});return 'file'
            d.put.side_effect=put
            self.assertTrue(db.save_record('announcement',row,st))
            self.assertFalse(db.save_record('announcement',row,st))
            files.clear()
            self.assertTrue(db.save_record('announcement',row,st))
            self.assertEqual(json.loads(d.put.call_args.args[2]),row);ai.assert_not_called()
    def test_drive_pdf_remote_manifest_and_missing_binary(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.object(db,'client') as client,patch.object(db,'pdf_text',return_value='Science notes'),patch.object(db,'source_pdf',return_value=b'%PDF-1.7 fake') as download:
            st=State(t);row={'id':'p','title':'Saved science','description':'Saved description.','subject':'Science','pdf_url':'https://edusecure.org/a.pdf'}
            folders={'PDFs':[],'Material metadata':[]};contents={};d=client.return_value
            d.folder.side_effect=lambda n:n;d.index.side_effect=lambda n:folders[n]
            def put(parent,name,data,mime):
                ident=str(len(contents)+1);contents[ident]=data
                folders[parent].append({'name':name,'id':ident,'md5Checksum':db.md5(data)});return ident
            d.put.side_effect=put;d.read_manifest.side_effect=lambda ident:json.loads(contents[ident])
            self.assertTrue(db.save_record('pdf',row,st))
            self.assertFalse(db.save_record('pdf',row,st))
            download.assert_called_once()
            folders['PDFs'].clear()
            self.assertTrue(db.save_record('pdf',row,st));self.assertEqual(download.call_count,2)
            self.assertFalse(db.save_record('pdf',row,st))
    def test_existing_website_duplicate_never_repairs_ai(self):
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'SYNC_ENABLE_PUBLISH':'1','GDRIVE_BACKUP_ENABLED':'1'}),patch('drive_backup.confirmed') as backup:
            st=State(t);r=Report('normal');gw=Mock();saved={'id':'x','title':'Original title','description':'Original description.','subject':'English'}
            gw.find.return_value=saved;repair=Mock();enhance=Mock()
            self.assertEqual(confirm(gw,'announcement',{'id':'x'},'normal',st,r,enhance=enhance,repair=repair),'duplicate')
            repair.assert_not_called();enhance.assert_not_called();gw.publish.assert_not_called()
            self.assertIs(backup.call_args.args[1],saved)
    def test_drive_reconcile_uses_saved_inventory_only(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'GDRIVE_BACKUP_ENABLED':'1'}),patch.object(db,'client'),patch.object(db,'confirmed') as backup,patch('card_metadata.generate') as ai:
            st=State(t);r=Report('normal');q=Queue(st);gw=Mock()
            gw.rows={'pdf':[{'id':'p','title':'Saved PDF','description':'Saved PDF description.'}],'announcement':[{'id':'a','title':'Saved notice','description':'Saved notice description.'}]}
            db.reconcile(gw,st,q,r,Mock())
            self.assertEqual(backup.call_count,2);ai.assert_not_called();gw.publish.assert_not_called()
    def test_public_detailed_log_allowlist(self):
        from safe_logs import safe_line,forward
        from io import BytesIO
        good=['    [OK] PDF | uploaded | Supabase confirmed','  Scan  55% | 4 new cards | 12 found','    [SKIP] DRIVE | PDF already present','    [RETRY] DRIVE | drive_oauth_invalid_grant','    [RETRY] message | http_403 | retained for recovery']
        for line in good:self.assertEqual(safe_line(line),line)
        for line in ['https://private.example/secret','[OK] DRIVE | secret backed up','    [OK] PDF | uploaded | Supabase confirmed https://private.example','::add-mask::secret','\\x1b[31msecret']:
            self.assertIsNone(safe_line(line))
        self.assertEqual(safe_line('    [RETRY] DRIVE | sensitive student text'),'    [RETRY] DRIVE | operation_failed')
        out=[];forward(BytesIO(b'x'*800+b'\n'+good[0].encode()+b'\n'),out.append)
        self.assertEqual(out,[good[0]])
    def test_report(self):
        with tempfile.TemporaryDirectory() as t:
            st=State(t);r=Report('full');r.inc('pdf_uploaded');r.save(st,True);self.assertEqual(json.loads((Path(t)/'sync_report.json').read_text())['pdf_uploaded'],1)

if __name__=='__main__':unittest.main()
)
        self.assertIsNone(cm.validate({'title':'Bring your test notebook tomorrow and unchecked','description':'Bring your test notebook tomorrow.'},source))
        self.assertIsNone(cm.validate({'title':'Dear students. bring your test notebook','description':'Bring your test notebook tomorrow.'},source))
        self.assertTrue(cm.should_replace({'title':'dear students. bring your test notebook tomorrow and unchecked','description':'Bring your notebook tomorrow.'},row))
    def test_metadata_ai_json(self):
        import card_metadata as cm
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        response.json.return_value={'choices':[{'message':{'content':'{"title":"Science Test Revision","description":"Review the science tests.","subject":"Science"}'}}]}
        with patch.dict(os.environ,{'CLOUDFLARE_API_TOKEN':'dummy','CLOUDFLARE_ACCOUNT_ID':'a'*32}),patch.object(cm.requests,'post',return_value=response):
            copy,status,_=cm.generate('Science tests for reference')
            self.assertEqual(status,'complete');self.assertEqual(copy['title'],'Science Test Revision')
    def test_cloudflare_wrapped_and_fenced_response(self):
        import card_metadata as cm
        obj={'title':'Science Revision','description':'Review the science test papers.'}
        self.assertEqual(cm.parse_response({'result':{'response':obj}}),obj)
        self.assertEqual(cm.parse_response({'choices':[{'message':{'content':'```json\n'+json.dumps(obj)+'\n```'}}]}),obj)
        self.assertIsNone(cm.parse_response({'choices':[{'message':{'content':None}}]}))
    def test_ai_pending_repair(self):
        from sync import retry_ai
        import card_metadata as cm
        with tempfile.TemporaryDirectory() as t:
            st=State(t);q=Queue(st);r=Report('normal');gateway=Mock()
            gateway.rows={'announcement':[{'id':'x','ai_status':'pending','original_message':'Science tests for reference','raw':{}}]}
            gateway.update_metadata.return_value=True
            q.fail('ai-x','ai_metadata',RuntimeError(),{'record_id':'x'})
            with patch.object(cm,'generate',return_value=({'title':'Science Revision','description':'Review the science tests.'},'complete','model')):
                retry_ai('ai-x',st.data['retry_queue']['ai-x'],gateway,st,q,r)
            self.assertNotIn('ai-x',st.data['retry_queue']);gateway.update_metadata.assert_called_once()
            self.assertEqual(r.data['metadata_updated'],1)
    def test_editor_examples_are_separate_from_input(self):
        import card_metadata as cm,json
        m=cm.examples_for('pdf',{'message':'Read Light chapter 16','detail':'','pdf_excerpt':''})
        self.assertEqual(m[0]['role'],'system')
        self.assertEqual(json.loads(m[-1]['content'])['message'],'Read Light chapter 16')
        self.assertGreaterEqual(sum(x['role']=='assistant' for x in m),2)
    def test_editor_rejects_false_attachment(self):
        import card_metadata as cm
        self.assertIsNone(cm.validate({'title':'Computer Study Materials','description':'Download the attached PDF.'},'Computer PDF will be shared after exams.'))
    def test_editor_preserves_curated_cards(self):
        import card_metadata as cm
        old={'title':'Fractions in Disguise Practice Worksheet','description':'Complete the worksheet on Fractions in Disguise.'}
        self.assertFalse(cm.should_replace(old,{'title':'Mathematics Chapter Revision','description':'Revise the mathematics chapter.'}))
        self.assertTrue(cm.should_replace({'title':'Dec 04, 2026','description':'Dear students revise science.'},{'title':'Science Revision','description':'Revise science.'}))
    def test_editor_rejects_phone_and_signatures(self):
        import card_metadata as cm
        self.assertIsNone(cm.validate({'title':'9876911222 Science Notes','description':'Review the science notes.'},'9876911222 Science notes'))
        self.assertIsNone(cm.validate({'title':'Science Notes','description':'Dear students review science notes.'},'Dear students review science notes.'))
    def test_editor_translated_source(self):
        import card_metadata as cm
        self.assertIsNotNone(cm.validate({'title':'Hindi Poem Reading','description':'The poem was read in class.'},'Class Work: कविता का पठन किया गया।'))
    def test_drive_backup_after_confirmed_write(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'SYNC_ENABLE_PUBLISH':'1','GDRIVE_BACKUP_ENABLED':'1'}):
            st=State(t);r=Report('normal');gw=Mock();gw.find.return_value=None;events=[]
            gw.publish.side_effect=lambda *a:(events.append('publish') or 'inserted')
            gw.find.side_effect=[None,{'id':'x','title':'Saved','description':'Saved description.'}]
            with patch.object(db,'confirmed',side_effect=lambda *a,**k:events.append('drive')):
                self.assertEqual(confirm(gw,'announcement',{'id':'x'},'normal',st,r),'inserted')
                self.assertEqual(events,['publish','drive'])
    def test_drive_failure_independent_and_retryable(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'GDRIVE_BACKUP_ENABLED':'1','SYNC_ENABLE_PUBLISH':'1'}):
            st=State(t);r=Report('normal');gw=Mock();gw.find.side_effect=[None,{'id':'x','title':'Saved','description':'Saved description.'}];gw.publish.return_value='inserted'
            with patch.object(db,'save_record',side_effect=db.BackupError('drive_offline')):
                self.assertEqual(confirm(gw,'announcement',{'id':'x'},'normal',st,r),'inserted')
            self.assertEqual(r.data['announcements_created'],1);self.assertEqual(r.data['drive_backup_failed'],1)
            self.assertTrue(any(x['kind']=='drive_backup' for x in st.data['retry_queue'].values()))
    def test_drive_append_only_record(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.object(db,'client') as client:
            st=State(t);row={'id':'x','title':'Science Notes','description':'Review the science notes.','raw':{'secret':'never archive'}}
            client.return_value.folder.return_value='folder'
            files=[];client.return_value.index.return_value=files
            def put(parent,name,data,mime):
                files.append({'name':name,'id':'file','md5Checksum':db.md5(data)});return 'file'
            client.return_value.put.side_effect=put
            self.assertTrue(db.save_record('announcement',row,st))
            self.assertFalse(db.save_record('announcement',row,st))
            args=client.return_value.put.call_args.args
            self.assertNotIn(b'secret',args[2])
            client.return_value.put.assert_called_once()
    def test_drive_audit_never_writes(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'GDRIVE_BACKUP_ENABLED':'1','SYNC_ENABLE_PUBLISH':'1'}),patch.object(db,'confirmed') as backup:
            st=State(t);r=Report('audit');gw=Mock();gw.find.return_value=None
            self.assertEqual(confirm(gw,'announcement',{'id':'x'},'audit',st,r),'missing')
            backup.assert_not_called()
    def test_subject_classification_and_aliases(self):
        from subject_classifier import classify,validate_subject
        self.assertEqual(classify('Computer Science: Data Science and Python'), 'Computer')
        self.assertEqual(classify('COMPUTER SCIENCE: DATA SCIENCE'), 'Computer')
        self.assertEqual(classify('Social Science: Judiciary'), 'Social Science')
        self.assertEqual(classify('Economics: Population Dynamics'), 'Social Science')
        self.assertEqual(classify('Political Science: Judiciary'), 'Social Science')
        self.assertEqual(classify('ਪਾਠ ਮਾਂ ਦੇ ਪ੍ਰਸ਼ਨ ਉੱਤਰ'), 'Punjabi')
        self.assertEqual(classify('पाठ मत बांधो'), 'Hindi')
        self.assertEqual(classify('French: Les adjectifs'), 'French')
        self.assertEqual(classify('No Bag Day competition',kind='pdf'), 'Circular')
        self.assertEqual(classify('Mock test schedule: Science, English, Maths'), 'General')
        self.assertIsNone(validate_subject('Science','Computer Science: Python'))
        self.assertEqual(validate_subject('Economics','Economics: Population Dynamics'),'Social Science')
        self.assertIsNone(validate_subject('Random Label','Read chapter 1'))
    def test_public_state_encrypted_and_authenticated(self):
        from sealed_state import seal,restore
        from cryptography.fernet import Fernet,InvalidToken
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)/'source';target=Path(t)/'state.enc';dest=Path(t)/'restored'
            st=State(root);st.set('retry_queue','x',{'locator':'sensitive source example'})
            box=Fernet(Fernet.generate_key())
            self.assertTrue(seal(root,target,box))
            self.assertNotIn(b'sensitive source example',target.read_bytes())
            self.assertTrue(restore(dest,target,box))
            self.assertEqual(State(dest).data['retry_queue'],st.data['retry_queue'])
            with self.assertRaises(InvalidToken):restore(dest,target,Fernet(Fernet.generate_key()))
    def test_public_report_excludes_source_and_errors(self):
        from public_report import safe_report
        row=safe_report({'pdf_uploaded':2,'failures':[{'identity':'secret','reason':'private'}],'warnings':['private'],'missing_items':[{'url':'private'}]})
        self.assertEqual(row['pdf_uploaded'],2)
        self.assertEqual(row['failure_count'],1)
        self.assertNotIn('secret',json.dumps(row))
        self.assertNotIn('"private"',json.dumps(row))
    def test_drive_oauth_prefers_complete_packed_credentials(self):
        import drive_backup as db
        packed={'client_id':'packed-id','client_secret':'packed-secret','refresh_token':'packed-token'}
        with patch.dict(os.environ,{'GDRIVE_BACKUP_OAUTH_JSON':json.dumps(packed),'GDRIVE_BACKUP_CLIENT_ID':'other-id','GDRIVE_BACKUP_CLIENT_SECRET':'other-secret','GDRIVE_BACKUP_REFRESH_TOKEN':'other-token'},clear=True):
            sets=db.credential_sets()
            self.assertEqual(sets[0],('packed',packed))
            self.assertEqual(sets[1][1]['client_id'],'other-id')
            self.assertEqual(sets[1][1]['refresh_token'],'other-token')
    def test_drive_oauth_nested_client_token(self):
        import drive_backup as db
        with patch.dict(os.environ,{'GDRIVE_BACKUP_OAUTH_JSON':json.dumps({'installed':{'client_id':'id','client_secret':'secret'}}),'GDRIVE_BACKUP_REFRESH_TOKEN':'token'},clear=True):
            self.assertEqual(db.credential_sets()[0][1],{'client_id':'id','client_secret':'secret','refresh_token':'token'})
    def test_drive_oauth_fallback_and_safe_error(self):
        import drive_backup as db
        failed=Mock();failed.__enter__=Mock(return_value=failed);failed.__exit__=Mock(return_value=False)
        failed.ok=False;failed.status_code=400;failed.json.return_value={'error':'invalid_grant','error_description':'never log this'}
        success=Mock();success.__enter__=Mock(return_value=success);success.__exit__=Mock(return_value=False)
        success.ok=True;success.json.return_value={'access_token':'test-token'}
        with patch.object(db.requests,'post',side_effect=[failed,success]) as post:
            self.assertEqual(db.refresh_access([('packed',{}),('separate',{})])['access_token'],'test-token')
            self.assertEqual(post.call_count,2)
        with patch.object(db.requests,'post',return_value=failed):
            with self.assertRaisesRegex(db.BackupError,'^drive_oauth_invalid_grant$'):db.refresh_access([('packed',{})])
    def test_drive_oauth_does_not_mix_mismatched_clients(self):
        import drive_backup as db
        with patch.dict(os.environ,{'GDRIVE_BACKUP_OAUTH_JSON':json.dumps({'web':{'client_id':'id','client_secret':'secret'}}),'GDRIVE_BACKUP_CLIENT_ID':'other','GDRIVE_BACKUP_REFRESH_TOKEN':'token'},clear=True):
            with self.assertRaisesRegex(db.BackupError,'drive_oauth_credentials_incomplete'):db.credential_sets()
    def test_dashboard_is_only_allowed_section(self):
        import browser
        self.assertEqual(browser.SECTIONS,('Dashboard',))
        driver=Mock()
        for section in ('Circular','Announcement','School Diary','Homework','Classwork'):
            self.assertFalse(browser.section(driver,section))
        driver.get.assert_not_called()
        from config import START_URL
        driver.current_url=START_URL
        with patch.object(browser.time,'sleep'):
            self.assertTrue(browser.section(driver,'Dashboard'))
        driver.get.assert_called_once_with(START_URL)
    def test_archive_retry_cannot_open_or_publish(self):
        from reports import retry_in_scope
        with tempfile.TemporaryDirectory() as t:
            st=State(t);r=Report('normal');q=Queue(st);gw=Mock();driver=Mock()
            card={'key':'archive','section':'Circular','offset':0,'card':'#x'}
            q.fail('archive','message',RuntimeError(),card)
            q.fail('dashboard','message',RuntimeError(),{'section':'Dashboard'})
            process(driver,card,gw,st,q,r,'normal',in_section=True)
            driver.assert_not_called();gw.assert_not_called()
            self.assertFalse(retry_in_scope(st.data['retry_queue']['archive']))
            self.assertTrue(retry_in_scope(st.data['retry_queue']['dashboard']))
            r.save(st)
            self.assertEqual(r.data['remaining_retry_items'],1)
            self.assertEqual(r.data['out_of_scope_messages'],1)
            self.assertIn('archive',st.data['retry_queue'])
    def test_drive_deleted_announcement_is_restored_without_ai(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.object(db,'client') as client,patch('card_metadata.generate') as ai:
            st=State(t);row={'id':'x','title':'Existing title','description':'Existing description.','subject':'Hindi'}
            files=[];d=client.return_value;d.folder.return_value='ann';d.index.return_value=files
            def put(parent,name,data,mime):
                files.append({'name':name,'id':'file','md5Checksum':db.md5(data)});return 'file'
            d.put.side_effect=put
            self.assertTrue(db.save_record('announcement',row,st))
            self.assertFalse(db.save_record('announcement',row,st))
            files.clear()
            self.assertTrue(db.save_record('announcement',row,st))
            self.assertEqual(json.loads(d.put.call_args.args[2]),row);ai.assert_not_called()
    def test_drive_pdf_remote_manifest_and_missing_binary(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.object(db,'client') as client,patch.object(db,'pdf_text',return_value='Science notes'),patch.object(db,'source_pdf',return_value=b'%PDF-1.7 fake') as download:
            st=State(t);row={'id':'p','title':'Saved science','description':'Saved description.','subject':'Science','pdf_url':'https://edusecure.org/a.pdf'}
            folders={'PDFs':[],'Material metadata':[]};contents={};d=client.return_value
            d.folder.side_effect=lambda n:n;d.index.side_effect=lambda n:folders[n]
            def put(parent,name,data,mime):
                ident=str(len(contents)+1);contents[ident]=data
                folders[parent].append({'name':name,'id':ident,'md5Checksum':db.md5(data)});return ident
            d.put.side_effect=put;d.read_manifest.side_effect=lambda ident:json.loads(contents[ident])
            self.assertTrue(db.save_record('pdf',row,st))
            self.assertFalse(db.save_record('pdf',row,st))
            download.assert_called_once()
            folders['PDFs'].clear()
            self.assertTrue(db.save_record('pdf',row,st));self.assertEqual(download.call_count,2)
            self.assertFalse(db.save_record('pdf',row,st))
    def test_existing_website_duplicate_never_repairs_ai(self):
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'SYNC_ENABLE_PUBLISH':'1','GDRIVE_BACKUP_ENABLED':'1'}),patch('drive_backup.confirmed') as backup:
            st=State(t);r=Report('normal');gw=Mock();saved={'id':'x','title':'Original title','description':'Original description.','subject':'English'}
            gw.find.return_value=saved;repair=Mock();enhance=Mock()
            self.assertEqual(confirm(gw,'announcement',{'id':'x'},'normal',st,r,enhance=enhance,repair=repair),'duplicate')
            repair.assert_not_called();enhance.assert_not_called();gw.publish.assert_not_called()
            self.assertIs(backup.call_args.args[1],saved)
    def test_drive_reconcile_uses_saved_inventory_only(self):
        import drive_backup as db
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'GDRIVE_BACKUP_ENABLED':'1'}),patch.object(db,'client'),patch.object(db,'confirmed') as backup,patch('card_metadata.generate') as ai:
            st=State(t);r=Report('normal');q=Queue(st);gw=Mock()
            gw.rows={'pdf':[{'id':'p','title':'Saved PDF','description':'Saved PDF description.'}],'announcement':[{'id':'a','title':'Saved notice','description':'Saved notice description.'}]}
            db.reconcile(gw,st,q,r,Mock())
            self.assertEqual(backup.call_count,2);ai.assert_not_called();gw.publish.assert_not_called()
    def test_public_detailed_log_allowlist(self):
        from safe_logs import safe_line,forward
        from io import BytesIO
        good=['    [OK] PDF | uploaded | Supabase confirmed','  Scan  55% | 4 new cards | 12 found','    [SKIP] DRIVE | PDF already present','    [RETRY] DRIVE | drive_oauth_invalid_grant','    [RETRY] message | http_403 | retained for recovery']
        for line in good:self.assertEqual(safe_line(line),line)
        for line in ['https://private.example/secret','[OK] DRIVE | secret backed up','    [OK] PDF | uploaded | Supabase confirmed https://private.example','::add-mask::secret','\\x1b[31msecret']:
            self.assertIsNone(safe_line(line))
        self.assertEqual(safe_line('    [RETRY] DRIVE | sensitive student text'),'    [RETRY] DRIVE | operation_failed')
        out=[];forward(BytesIO(b'x'*800+b'\n'+good[0].encode()+b'\n'),out.append)
        self.assertEqual(out,[good[0]])
    def test_report(self):
        with tempfile.TemporaryDirectory() as t:
            st=State(t);r=Report('full');r.inc('pdf_uploaded');r.save(st,True);self.assertEqual(json.loads((Path(t)/'sync_report.json').read_text())['pdf_uploaded'],1)

if __name__=='__main__':unittest.main()
