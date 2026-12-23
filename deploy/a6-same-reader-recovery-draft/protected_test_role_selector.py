"""Single protected pointer to retained immutable signed role envelopes."""
import base64
import os
import tempfile

import environment_acceptance as a
from protected_test_role_transition import Signed, _hex


class RoleSelector:
    def __init__(self, book):
        self.book = book
        self.root = a.ROOT / "genesis" / "role-bindings"

    def _verify_directory(self):
        a.need(self.book.locked and self.book.root == a.ROOT / "genesis" / "same-node-dispatch",
               "test-role-selector-dispatch-must-be-locked")
        a.private_dir(self.root)
        a.private_dir(self.root / "retained")

    def _file(self, key):
        a.need(_hex(key), "test-role-selector-id-invalid")
        return self.root / "retained" / (key + ".json")

    @staticmethod
    def _encode(bundle):
        return a.enc({"raw": base64.b64encode(bundle.raw).decode("ascii"),
                      "sig": base64.b64encode(bundle.sig).decode("ascii")})

    def _read_bundle(self, key):
        raw = a.private(self._file(key), 32768)
        blob = a.obj(raw)
        a.need(blob.keys() == {"raw", "sig"}, "test-role-selector-envelope-shape")
        bundle = Signed(*(base64.b64decode(blob[k], validate=True) for k in ("raw","sig")))
        a.need(len(bundle.sig) == 64 and self._encode(bundle) == raw and bundle.digest() == key,
               "test-role-selector-envelope-divergent")
        return bundle

    def retain(self, bundle):
        self._verify_directory()
        key = bundle.digest()
        try:
            a.write_new(self._file(key), self._encode(bundle))
        except FileExistsError:
            pass
        a.need(self._read_bundle(key) == bundle, "test-role-selector-retained-divergent")

    def retained(self, bundle):
        self._verify_directory()
        return self._read_bundle(bundle.digest()) == bundle

    def read(self):
        self._verify_directory()
        raw = a.private(self.root / "selected", 65)
        key = raw.decode("ascii").rstrip("\n")
        a.need(raw == (key+"\n").encode("ascii"), "test-role-selector-pointer-divergent")
        return self._read_bundle(key)

    def compare_and_select(self, expected, target):
        self._verify_directory()
        a.need(self.read() == expected and self.retained(target),
               "test-role-selector-unexpected-current")
        # Same-filesystem rename makes the signed pair switch indivisibly.
        fd, name = tempfile.mkstemp(prefix=".pending-role-", dir=self.root)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write((target.digest()+"\n").encode("ascii"))
                handle.flush()
                os.fsync(handle.fileno())
            a.need(self.read() == expected, "test-role-selector-pointer-changed")
            os.replace(name, self.root / "selected")
            fd = os.open(self.root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            try:
                os.unlink(name)
            except FileNotFoundError:
                pass
