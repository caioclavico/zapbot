from contextlib import contextmanager
import unittest
from unittest.mock import Mock
import protected_test_update_transaction as m


class Book:
    def __init__(self):
        self.locked=False
        self.d={}
    @contextmanager
    def lock(self):
        self.locked=True
        try:
            yield
        finally:
            self.locked=False
    def get(self,n):
        return self.d.get(n)
    def put(self,n,v):
        assert self.locked and n not in self.d
        self.d[n]=v


class TransactionTest(unittest.TestCase):
    def setUp(self):
        self.b=Book(); self.a=Mock(); self.steps=[]
        self.record=dict(environment="test",environmentId="1"*64,originJournalSha256="2"*64,
                         transaction="3"*64,baseGeneration="4"*64,candidateGeneration="5"*64,reviewSha256="6"*64)
        self.a.check_binding.return_value=True
        self.a.can_restore_base.return_value=True
        self.a.observe_base.side_effect=lambda _:not self.steps
        self.a.observe_step.side_effect=lambda _,name:"complete" if name in self.steps else "absent"
        self.a.apply_step_once.side_effect=lambda _,name:self.steps.append(name)
        self.a.restore_base_once.side_effect=lambda _:self.steps.clear()
        self.a.observe_candidate.side_effect=lambda _:self.steps==["stage","activate"]

    def run_update(self,commit=False):
        return m.run_update(self.b,self.a,self.record,commit=commit)

    def test_preview_restores_and_does_not_repeat(self):
        self.assertEqual(self.run_update(),"previous-restored")
        with self.assertRaisesRegex(ValueError,"transaction-already-consumed"):
            self.run_update()
        self.assertEqual(self.a.apply_step_once.call_count,2)
        self.assertEqual(self.a.restore_base_once.call_count,1)

    def test_commit_rechecks_and_does_not_repeat(self):
        self.assertEqual(self.run_update(True),"committed-kept")
        with self.assertRaisesRegex(ValueError,"transaction-already-consumed"):
            self.run_update(True)
        self.assertEqual(self.a.apply_step_once.call_count,2)
        self.a.restore_base_once.assert_not_called()

    def test_crash_absent_step_never_replayed(self):
        def interrupted(_,name):
            if name=="activate":
                raise SystemExit("crash after reserve")
            self.steps.append(name)
        self.a.apply_step_once.side_effect=interrupted
        with self.assertRaises(SystemExit):
            self.run_update(True)
        with self.assertRaisesRegex(m.Pending,"failed-previous-restored"):
            self.run_update(True)
        self.assertEqual(self.a.apply_step_once.call_count,2)
        self.assertEqual(self.a.restore_base_once.call_count,1)

    def test_failed_restore_inconclusive_is_never_replayed(self):
        self.a.restore_base_once.side_effect=TimeoutError("unknown")
        with self.assertRaisesRegex(m.Pending,"restoration-inconclusive"):
            self.run_update()
        with self.assertRaisesRegex(m.Pending,"restoration-inconclusive"):
            self.run_update()
        self.assertEqual(self.a.restore_base_once.call_count,1)

    def test_explicit_idempotent_reconciliation_does_not_repeat_forward_or_restore(self):
        self.a.restore_base_once.side_effect=TimeoutError("unknown")
        self.a.can_reconcile_restore_from_signed_base.return_value=True
        self.a.reconcile_restore_from_signed_base.side_effect=lambda _:self.steps.clear()
        with self.assertRaisesRegex(m.Pending,"restoration-inconclusive"):
            self.run_update()
        self.assertEqual(self.run_update(),"previous-restored")
        self.assertEqual(self.a.apply_step_once.call_count,2)
        self.assertEqual(self.a.restore_base_once.call_count,1)
        self.assertEqual(self.a.reconcile_restore_from_signed_base.call_count,1)

    def test_systemd_verify_failure_restores_before_return(self):
        from subprocess import CalledProcessError
        def blocked(_,step):
            self.steps.append(step)
            if step=="activate":
                raise CalledProcessError(1,["systemd-analyze","verify"])
        self.a.apply_step_once.side_effect=blocked
        with self.assertRaisesRegex(m.Pending,"candidate-failed-previous-restored"):
            self.run_update(commit=True)
        self.assertEqual(self.steps,[])
        self.a.restore_base_once.assert_called_once()
