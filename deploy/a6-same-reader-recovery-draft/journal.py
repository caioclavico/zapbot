"""Private append-only record store for a separately admitted transaction."""
import json
import os
import re
import stat
import tempfile
from pathlib import Path

KEY = re.compile(r"[a-z0-9.-]{1,140}\Z")
MAX = 16384


class Journal:
    def __init__(self, path, uid=0):
        self.path = Path(path)
        self.uid = uid
        self._dir()

    def _dir(self):
        s = self.path.lstat()
        if (self.path.resolve(strict=True) != self.path or not stat.S_ISDIR(s.st_mode)
                or s.st_uid != self.uid or stat.S_IMODE(s.st_mode) != 0o700):
            raise ValueError("same-runtime-journal-directory")
        return s.st_dev, s.st_ino

    def _file(self, key):
        if not KEY.fullmatch(key) or key.startswith(".") or ".." in key:
            raise ValueError("same-runtime-journal-key")
        return self.path / (key + ".json")

    @staticmethod
    def _wire(value):
        return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()

    def get(self, key):
        before = self._dir()
        try:
            fd = os.open(self._file(key), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            if self._dir() != before:
                raise ValueError("same-runtime-journal-directory-changed")
            return None
        with os.fdopen(fd, "rb") as r:
            s = os.fstat(r.fileno())
            if (not stat.S_ISREG(s.st_mode) or s.st_uid != self.uid
                    or stat.S_IMODE(s.st_mode) != 0o600 or not 0 < s.st_size <= MAX):
                raise ValueError("same-runtime-journal-record")
            data = r.read(MAX+1)
        value = json.loads(data)
        if value is None or self._wire(value) != data or self._dir() != before:
            raise ValueError("same-runtime-journal-noncanonical")
        return value

    def put(self, key, value):
        target = self._file(key)
        before = self._dir()
        data = self._wire(value)
        if value is None or len(data) > MAX:
            raise ValueError("same-runtime-journal-size")
        old = self.get(key)
        if old is None:
            fd, name = tempfile.mkstemp(prefix=".journal-stage-", dir=self.path)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                if self._dir() != before:
                    raise ValueError("same-runtime-journal-directory-changed")
                try:
                    os.link(name, target)
                except FileExistsError:
                    pass
            finally:
                os.unlink(name)
        d = os.open(self.path, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            st = os.fstat(d)
            if (st.st_dev, st.st_ino) != before:
                raise ValueError("same-runtime-journal-directory-changed")
            os.fsync(d)
        finally:
            os.close(d)
        if self.get(key) != value:
            raise ValueError("same-runtime-journal-conflicting-record")
