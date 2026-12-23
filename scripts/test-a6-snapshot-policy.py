"""Synthetic policy renewal tests; never contacts a real VM or GCE API."""
import base64
import copy
import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import a6_snapshot_policy as policy
from a6_production_contract import VM
from a6_restore_disk_observation import AUDITOR, VERIFIER
from a6_rollback_replacement import Book, wire
from a6_snapshot_backup import GCE

OLD = '1'*64
NEW = '2'*64
PIN = '3'*64
DISK = 'odisseu-core'

class ComputeFixture:
    def __init__(self):
        self.project, self.zone = VM['project'], VM['zone']
        self.base = GCE + 'projects/' + self.project + '/zones/' + self.zone + '/'
        self.prod = {'id':'12345','name':VM['instance'],'selfLink':self.base+'instances/'+VM['instance'],
                     'zone':self.base.rstrip('/'),'status':'RUNNING','serviceAccounts':[{'email':'prod@example'}],
                     'disks':[{'boot':True,'source':self.base+'disks/'+DISK,'mode':'READ_WRITE','type':'PERSISTENT'}]}
        self.verify = {'id':'45678','name':VERIFIER,'selfLink':self.base+'instances/'+VERIFIER,
                       'zone':self.base.rstrip('/'),'status':'TERMINATED',
                       'serviceAccounts':[{'email':AUDITOR+'@'+self.project+'.iam.gserviceaccount.com'}]}
        self.disk_row = {'id':'67890','name':DISK,'selfLink':self.base+'disks/'+DISK,'status':'READY',
                         'users':[self.prod['selfLink']]}
        self.meta = dict(VM,instanceId='12345')
        self.calls = []
    def _get(self,path):
        self.calls.append(path)
        if path == 'zones/'+self.zone+'/instances/'+VM['instance']:
            return copy.deepcopy(self.prod)
        if path == 'zones/'+self.zone+'/instances/'+VERIFIER:
            return copy.deepcopy(self.verify)
        raise AssertionError(path)
    def disk(self,name):
        self.calls.append(('disk',name))
        return copy.deepcopy(self.disk_row)

class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.root.chmod(0o700)
        self.owner = os.geteuid()
        self.path = self.root/policy.POLICY
        self.prior = {'generation':OLD,'sourceDisk':DISK,'verifierPublicSha256':PIN}
        self.path.write_bytes(wire(self.prior));self.path.chmod(0o600)
        self.evidence = {'generation':NEW,'adminBundleRevision':'a'*40,'sourceDiskId':'67890',
                         'verifierInstanceId':'45678','baselineSha256':'b'*64}
        self.state = True
        self.obs = lambda p: dict(self.evidence)
        self.key = lambda d,p: PIN
    def renew(self):
        return policy._reenroll_locked(self.root,owner=self.owner,observe=self.obs,
                                        stable=lambda:self.state,key_hash=self.key)
    def test_update_generation_only_and_append_prior_receipt(self):
        result=self.renew()
        self.assertTrue(result['changed']); self.assertEqual(result['generation'],NEW)
        now=Book(self.root,owner=self.owner).read(policy.POLICY)
        self.assertEqual(now,dict(self.prior,generation=NEW))
        receipts=list(self.root.glob('policy-renewal-*'));self.assertEqual(len(receipts),1)
        rec=Book(self.root,owner=self.owner).read(receipts[0].name)
        self.assertEqual(rec['priorPolicy'],self.prior)
        self.assertEqual(rec['priorPolicySha256'],policy.sha(wire(self.prior)))
        self.assertEqual(rec['newPolicySha256'],policy.sha(wire(now)))
        self.assertFalse(self.renew()['changed']);self.assertEqual(len(list(self.root.glob('policy-renewal-*'))),1)
    def test_guard_lost_before_change(self):
        self.state=False
        with self.assertRaises(policy.SnapshotPolicyError):self.renew()
        self.assertEqual(self.path.read_bytes(),wire(self.prior)); self.assertEqual(list(self.root.glob('policy-renewal-*')),[])
    def test_drift_fails_closed(self):
        i=iter([self.evidence,dict(self.evidence,sourceDiskId='99999')]); self.obs=lambda p:next(i)
        with self.assertRaises(policy.SnapshotPolicyError):self.renew()
        self.assertEqual(self.path.read_bytes(),wire(self.prior))
    def test_key_drift_fails_closed(self):
        i=iter([PIN,'9'*64]); self.key=lambda d,p:next(i)
        with self.assertRaises(policy.SnapshotPolicyError):self.renew()
        self.assertEqual(self.path.read_bytes(),wire(self.prior))
    def test_policy_unknown_fields_refused(self):
        self.path.write_bytes(wire(dict(self.prior,extra=True)))
        with self.assertRaises(policy.SnapshotPolicyError):self.renew()
    def test_crash_after_receipt_resumes_without_rewriting_receipt(self):
        with patch.object(policy,'_replace_policy',side_effect=OSError('interrupted')):
            with self.assertRaises(OSError): self.renew()
        rec=list(self.root.glob('policy-renewal-*'))[0]; data=rec.read_bytes()
        self.assertEqual(self.path.read_bytes(),wire(self.prior))
        self.assertTrue(self.renew()['changed']); self.assertEqual(rec.read_bytes(),data)
    def test_receipt_conflict_never_overwrites(self):
        with patch.object(policy,'_replace_policy',side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):self.renew()
        rec=list(self.root.glob('policy-renewal-*'))[0]; data=rec.read_bytes()
        self.evidence['sourceDiskId']='changed'
        with self.assertRaises(ValueError):self.renew()
        self.assertEqual(rec.read_bytes(),data);self.assertEqual(self.path.read_bytes(),wire(self.prior))
    def test_unsafe_permissions_and_symlink_refused(self):
        self.path.chmod(0o644)
        with self.assertRaises(policy.SnapshotPolicyError):self.renew()
        self.path.unlink(); target=self.root/'target';target.write_bytes(wire(self.prior));target.chmod(0o600)
        self.path.symlink_to(target)
        with self.assertRaises(OSError):self.renew()
        self.assertEqual(target.read_bytes(),wire(self.prior))
    def test_missing_lock_never_created_and_authorization_before_observation(self):
        p=self.root/'missing.lock'
        with self.assertRaises(OSError):
            with policy._existing_lock(p,self.owner,{0o600},self.owner,parent_private=True):pass
        self.assertFalse(p.exists())
        with patch.object(policy.os,'geteuid',return_value=0),patch.object(policy,'github_hold') as gh:
            with self.assertRaises(policy.SnapshotPolicyError):policy.reenroll_snapshot_policy(authorization='bad')
            gh.assert_not_called()
    def test_canonical_provider_identity_read_only(self):
        f=ComputeFixture(); evidence=policy._provider_evidence(f,DISK,f.meta)
        self.assertEqual(evidence['verifierInstanceId'],'45678')
        self.assertEqual(len(f.calls),3)
    def test_pinned_public_key_ed25519_and_exact_hash(self):
        key = self.root/policy.PUBLIC_KEY
        der = bytes.fromhex("302a300506032b6570032100") + bytes(range(32))
        pem = b"-----BEGIN PUBLIC KEY-----\n" + base64.b64encode(der) + b"\n-----END PUBLIC KEY-----\n"
        key.write_bytes(pem); key.chmod(0o600)
        pinned = dict(self.prior,verifierPublicSha256=policy.sha(pem))
        openssl = "/usr/bin/openssl"
        if sys.platform == "darwin":
            available = [p for p in ("/opt/homebrew/opt/openssl@3/bin/openssl", "/usr/local/opt/openssl@3/bin/openssl") if Path(p).is_file()]
            if not available:
                self.skipTest("local macOS OpenSSL 3 fixture parser unavailable")
            openssl = available[0]
        self.assertEqual(policy._key_hash(self.root,pinned,owner=self.owner,_openssl=openssl),policy.sha(pem))
        key.write_bytes(pem+b"\n")
        with self.assertRaises(policy.SnapshotPolicyError):policy._key_hash(self.root,pinned,owner=self.owner)
        wrong = b"not an Ed25519 PEM"
        key.write_bytes(wrong)
        with self.assertRaises(policy.SnapshotPolicyError):policy._key_hash(self.root,dict(pinned,verifierPublicSha256=policy.sha(wrong)),owner=self.owner)
    def test_locked_policy_drift_after_history_never_commits(self):
        import a6_rollback_replacement as replacement
        seal = replacement.Book.seal
        def changed(book,name,receipt):
            result = seal(book,name,receipt)
            self.state = False
            return result
        with patch.object(replacement.Book,'seal',changed),self.assertRaises(policy.SnapshotPolicyError):self.renew()
        self.assertEqual(self.path.read_bytes(),wire(self.prior))
        self.assertEqual(len(list(self.root.glob('policy-renewal-*'))),1)
    def test_source_disk_or_other_holder_mismatch_refused(self):
        for mutate in (lambda f:f.prod['disks'].append(dict(f.prod['disks'][0])),
                       lambda f:f.prod['disks'][0].update(mode='READ_ONLY'),
                       lambda f:f.disk_row['users'].append(f.verify['selfLink']),
                       lambda f:f.disk_row.update(status='CREATING')):
            f=ComputeFixture();mutate(f)
            with self.subTest(mutate=mutate),self.assertRaises(policy.SnapshotPolicyError):policy._provider_evidence(f,DISK,f.meta)
    def test_verifier_identity_missing_ambiguous_or_same_as_source_refused(self):
        for mutate in (lambda f:f.verify.update(id=f.prod['id']),lambda f:f.verify.update(serviceAccounts=[]),
                       lambda f:f.verify.update(name='other'),lambda f:f.prod.update(serviceAccounts=f.verify['serviceAccounts'])):
            f=ComputeFixture();mutate(f)
            with self.subTest(mutate=mutate),self.assertRaises(policy.SnapshotPolicyError):policy._provider_evidence(f,DISK,f.meta)
    def test_metadata_instance_mismatch_refused(self):
        f=ComputeFixture();f.meta['instanceId']='888'
        with self.assertRaises(policy.SnapshotPolicyError):policy._provider_evidence(f,DISK,f.meta)

if __name__=='__main__':unittest.main()
