import contextlib
import copy
import hashlib
import json
import subprocess
import unittest
from unittest.mock import patch
from a6_post_v3_backup import digest
from a6_release_announcement import STEPS, approved_panel, post_confirmed

class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.win='example-window'
        self.sha='a'*40
        self.plan={'windowId':self.win,'imageSha':self.sha}
        for i,k in enumerate(('nodeDigest','jvmDigest','rollbackNodeDigest','rollbackJvmDigest'),1):
            self.plan[k]='sha256:'+str(i)*64
        self.env={'A6_WINDOW_ID':self.win,'A6_IMAGE_SHA':self.sha,'A6_BACKUP_DESTINATION':'/fixed/data'}
        self.proof={'windowId':self.win,'imageSha':self.sha,'rollbackV3Aware':True,
                    'planSha256':digest(self.plan),'manifestSha256':'c'*64,'restoreManifestSha256':'c'*64}
        self.report={'deployComplete':True,'hold':'true','blocked':[],'next':None,'datomicRestored':False,'steps':STEPS}
        self.journal={'binding':self.plan,'windowId':self.win,'deployComplete':True,'holdRestored':True,
                      'blocked':[],'pending':None,'lastCompleted':'validate_game','steps':STEPS,'postV3':{'plan':self.plan}}
        self.conf={'expectedPreview':'d'*64,'approvalMessageId':'fixture','announcement':{}}
        self.calls=[]
        self.open='open'
        self.ready='READY'
        class Hold:
            def read(self):return 'true'
        self.hold=Hold()

    def run_process(self,args,**kwargs):
        self.calls.append((args,kwargs))
        cmd=args[1:]
        if cmd[0]=='inspect':
            service=cmd[1].split('-')[-1]
            expected={
              'RELEASE_ANNOUNCER_ENABLED':'true','RELEASE_ANNOUNCEMENT_GROUP_BATCH':'true',
              'RELEASE_ANNOUNCEMENT_WINDOW_ID':self.win,'RELEASE_ANNOUNCEMENT_IMAGE_SHA':self.sha}
            out=json.dumps([
                {'Name':'/'+cmd[1],'Id':service+'id','Image':self.plan[service+'Digest'],
                 'Config':{'Env':[k+'='+v for k,v in expected.items()]+['SECRET=not-for-ingress']},
                 'State':{'Health':{'Status':'healthy'}}},
                {'Name':'/'+cmd[2],'Image':self.plan['rollback'+service.capitalize()+'Digest'],
                 'State':{'Status':'exited'}}
            ])
        elif cmd[0:2]==['exec','-i']:
            self.assertNotIn('not-for-ingress',kwargs['input'])
            self.assertEqual(cmd[-1],'/app/scripts/lib/release-intent-ingress.cjs')
            out='{"status":"announcement-queued"}'
        elif cmd[-1].endswith('healthcheck.js'):
            out=json.dumps({'whatsapp':self.ready})
        elif 'node' in cmd and '-p' in cmd:
            out='0.21.1\n'
        else:
            self.fail('unexpected tool: '+str(cmd))
        return subprocess.CompletedProcess(args,0,out,'')

    def run_check(self):
        mod='a6_release_announcement.'
        with patch(mod+'_approved',return_value=self.conf),patch(mod+'post_v3',return_value=self.proof), \
             patch(mod+'WindowLock',return_value=contextlib.nullcontext()), \
             patch(mod+'load',side_effect=lambda *_:copy.deepcopy(self.journal)), \
             patch(mod+'jvm_health',return_value={'phase':self.open}), \
             patch(mod+'node_status',return_value={'phase':self.open}):
            return post_confirmed(self.report,self.env,'/fake',['docker'],self.hold,process=self.run_process)

    def test_exact_receipt_only_queues_after_live_and_backup_checks(self):
        self.assertEqual(self.run_check(),'announcement-queued')
        self.assertEqual(sum(args[1:3]==['exec','-i'] for args,_ in self.calls),1)

    def test_no_queue_if_receipt_unsafe(self):
        self.report['hold']='false'
        self.assertEqual(self.run_check(),'announcement-receipt-pending')
        self.assertEqual(self.calls,[])

    def test_no_queue_if_backup_wrong_or_whatsapp_not_ready(self):
        self.proof['restoreManifestSha256']='more-than-a-mismatch'
        self.assertEqual(self.run_check(),'announcement-backup-pending')
        self.proof['restoreManifestSha256']=self.proof['manifestSha256']
        self.ready='WAITING'
        self.assertEqual(self.run_check(),'announcement-whatsapp-not-ready')
        self.assertFalse(any(args[1:3]==['exec','-i'] for args,_ in self.calls))

if __name__=='__main__':unittest.main()

class PanelAnnouncementTests(unittest.TestCase):
    def test_requires_exact_preview_revision_and_unique_enrolled_groups(self):
        sha, window = 'a'*40, 'gha-123'
        text = '🚀 *Odisseu 0.23.1*\nTexto aprovado e combinado.'
        version = '0.23.1'
        content = hashlib.sha256(text.encode()).hexdigest()
        raw = json.dumps(['all-active-groups',version,content,text],ensure_ascii=False,separators=(',',':'))
        preview = hashlib.sha256(raw.encode()).hexdigest()
        conf = {'imageSha':sha,'expectedPreview':preview,'approvalMessageId':'fixture-approved',
                'announcement':{'chatId':'all-active-groups','release':{
                    'version':version,'approvedText':text,'contentHash':content}},
                'groups':['12345@g.us','23456@g.us']}
        with patch('a6_release_announcement._trusted_config', return_value=conf):
            approved = approved_panel(window,sha,preview)
            self.assertEqual(approved['windowId'],window)
            self.assertEqual(approved['groups'],conf['groups'])
            self.assertEqual(approved['batchScope'],version+'|'+content+'|'+','.join(conf['groups']))
            for other in [('gha-0',sha,preview),(window,'d'*40,preview),(window,sha,'d'*64)]:
                with self.assertRaises(ValueError): approved_panel(*other)
            conf['groups'] = ['12345@g.us','12345@g.us']
            with self.assertRaises(ValueError): approved_panel(window,sha,preview)
            conf['groups'] = ['12345@g.us']
            conf['announcement']['release']['approvedText'] += '!'
            with self.assertRaises(ValueError): approved_panel(window,sha,preview)
