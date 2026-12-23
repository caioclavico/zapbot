from contextlib import nullcontext
import unittest
from unittest.mock import Mock, patch
import protected_test_recovery_coordinator as c


class OrderTest(unittest.TestCase):
    def test_uncertain_step_never_progresses(self):
        for stop in ("drain","retire-reader","retire-claim","start","deliver"):
            order=[]
            attempt="a"*64
            b={"environment":"test","attempt":attempt}
            db={}
            class Book:
                locked=False
                def lock(self):
                    return nullcontext()
                def get(self,k):
                    return db.get(k)
            book=Book()
            authority=Mock()
            authority.recovery_operation_lock.return_value=nullcontext()
            authority.observe_no_legacy_lane.return_value=True
            authority.observe_locked_test_binding.return_value=b
            authority.rotate_opener_once_or_observe.side_effect=lambda _:order.append("rotate")
            dispatcher=Mock(b=book,host=authority)
            dispatcher.load.return_value=("attempt."+attempt,b)
            dispatcher.scene.return_value=b
            def run(_attempt,step):
                order.append(step)
                if step==stop:
                    raise c.Pending("specific-uncertain")
                return "test-dispatch-confirmed"
            dispatcher.run.side_effect=run
            transport=Mock(book=book,binding=b)
            transport.lease.matches_native_handoff.return_value=True
            with patch.object(c.os,"geteuid",return_value=0),patch.object(c.opener,"checked_retirements"), \
                 patch.object(c.opener,"attest",side_effect=lambda *_:order.append("attest")):
                with self.assertRaisesRegex(c.Pending,"specific-uncertain"):
                    c.run_protected_recovery(dispatcher,authority,transport,attempt)
            expected=["drain","retire-reader","retire-claim","rotate","attest","start","deliver"]
            self.assertEqual(order,expected[:expected.index(stop)+1])
            authority.prepare_renewal_witness.assert_not_called()
            dispatcher.conclude.assert_not_called()

    def test_prepares_pending_only_after_delivery_and_protected_broker_close(self):
        attempt="a"*64
        b={"environment":"test","attempt":attempt,"session":"b"*64}
        p="attempt."+attempt
        db={}
        book=Mock(locked=False)
        book.lock.side_effect=lambda:nullcontext()
        book.get.side_effect=db.get
        h=Mock()
        h.recovery_operation_lock.return_value=nullcontext()
        h.observe_no_legacy_lane.return_value=True
        h.observe_locked_test_binding.return_value=b
        h.observe_protected_broker_exit_complete.return_value=True
        h.prepare_renewal_witness.return_value={"status":"test-runtime-renewal-pending-signature","sha256":"c"*64}
        d=Mock(b=book,host=h)
        d.load.return_value=(p,b)
        d.scene.return_value=b
        t=Mock(book=book,binding=b)
        t.lease.matches_native_handoff.return_value=True
        seen=[]
        def run(_,name):
            seen.append(name)
            db[p+".step."+name+".reserved"]={"runtime":b,"step":name,"attempt":attempt}
            db[p+".step."+name+".confirmed"]={"attempt":attempt,"step":name,
                "session":b["session"],"evidenceSha256":"9"*64}
            if name=="start":
                db[p+".opener-rotation.pre-restart"]={"present":True}
            return "test-dispatch-confirmed"
        d.run.side_effect=run
        t.close_after_protected_exit.side_effect=lambda _:seen.append("cleanup")
        def prepare(_):
            seen.append("prepare")
            return h.prepare_renewal_witness.return_value
        expected=h.prepare_renewal_witness.return_value
        h.prepare_renewal_witness.side_effect=prepare
        with patch.object(c.os,"geteuid",return_value=0),patch.object(c.opener,"checked_retirements"), \
             patch.object(c.opener,"attest",side_effect=lambda *_:seen.append("attest")):
            self.assertEqual(c.run_protected_recovery(d,h,t,attempt),expected)
        self.assertEqual(seen,["drain","retire-reader","retire-claim","attest","start","deliver","cleanup","prepare"])
        d.conclude.assert_not_called()
