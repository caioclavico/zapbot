"""Focused package inventory unit tests, not a host install."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock
import stat
import protected_test_supervisor as supervisor


class ImplementationInventory(TestCase):
    def test_reports_all_missing_extra_and_invalid_together(self):
        with TemporaryDirectory() as root:
            package=Path(root).resolve()
            required=frozenset({"authority.py","observer.py","service.py","contract.py"})
            for name in ("observer.py","service.py","private-extra-name"):
                (package/name).write_bytes(name.encode())
            parent_state=SimpleNamespace(st_uid=0,st_mode=stat.S_IFDIR|0o755)
            def read_private(path,limit):
                if path.name=="observer.py":
                    raise ValueError("wrong permissions")
                return b"unchecked changed bytes"
            signed={"implementation":{n:"9"*64 for n in required}}
            with mock.patch.object(supervisor,"IMPLEMENTATION",required), \
                 mock.patch.object(Path,"lstat",return_value=parent_state), \
                 mock.patch.object(supervisor.a,"private",side_effect=read_private):
                result=supervisor.implementation_inventory(signed,package)
                self.assertEqual(result,{"missing":["authority.py","contract.py"],
                    "unexpectedCount":1,"invalid":["observer.py","service.py"]})

    def test_manifest_cannot_add_or_drop_provider(self):
        with TemporaryDirectory() as root:
            package=Path(root).resolve()
            parent_state=SimpleNamespace(st_uid=0,st_mode=stat.S_IFDIR|0o755)
            with mock.patch.object(Path,"lstat",return_value=parent_state):
                for signed in ({"implementation":{}},
                     {"implementation":dict.fromkeys(supervisor.IMPLEMENTATION|{"other.py"},"9"*64)}):
                    with self.assertRaisesRegex(ValueError,"implementation-not-reviewed"):
                        supervisor.implementation_inventory(signed,package)
