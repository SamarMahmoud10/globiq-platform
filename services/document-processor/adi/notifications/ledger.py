"""Local send ledger: duplicate prevention, message-id tracking and delivery status. One small JSON file per send key, outside the repository.

The claim of a key is atomic (exclusive file creation under a lock file), so two processes cannot both start the same send. The ledger stores the recipient only masked and
a hash of it; it never stores the message body or any credential.
"""
import hashlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from ..config import mask_number

ATTEMPTING = "ATTEMPTING"
OPERATOR_NOT_SENT, OPERATOR_SENT = "OPERATOR_CONFIRMED_NOT_SENT", "OPERATOR_CONFIRMED_SENT"
# A new send for the same key is refused in these states. FAILED (definite refusal) and OPERATOR_CONFIRMED_NOT_SENT allow a deliberate new attempt.
BLOCKING = {ATTEMPTING, "ACCEPTED", "DELIVERED", "AMBIGUOUS", OPERATOR_SENT}
LOCK_STALE_S = 60


def send_key(provider_name, recipient, content_sha256):
    return hashlib.sha256(("%s\n%s\n%s" % (provider_name, recipient, content_sha256)).encode("utf-8")).hexdigest()[:32]


class Ledger:
    def __init__(self, state_dir, clock=time.time):
        self.dir = Path(state_dir) / "notifications"
        self.clock = clock

    def _path(self, key):
        if not key or not all(c in "0123456789abcdef" for c in key):
            raise ValueError("bad ledger key")
        return self.dir / (key + ".json")

    def _stamp(self):
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.clock()))

    @contextmanager
    def _lock(self, key):
        self.dir.mkdir(parents=True, exist_ok=True)
        lock = self.dir / (key + ".lock")
        for _ in range(100):
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                break
            except FileExistsError:
                try:
                    if self.clock() - lock.stat().st_mtime > LOCK_STALE_S:
                        lock.unlink()
                        continue
                except OSError:
                    pass
                time.sleep(0.05)
        else:
            raise RuntimeError("the ledger is locked by another process")
        try:
            yield
        finally:
            try:
                lock.unlink()
            except OSError:
                pass

    def get(self, key):
        try:
            return json.loads(self._path(key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _write(self, key, entry):
        p = self._path(key)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(entry, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, p)

    def claim(self, key, provider, recipient, content_sha256, data_class, kind):
        """-> (entry, None) when this caller may send, or (None, existing_entry) when a blocking entry exists."""
        with self._lock(key):
            old = self.get(key)
            if old and old["state"] in BLOCKING:
                return None, old
            history = (old or {}).get("history", [])
            if old:
                history.append({"at": old.get("updated_at"), "state": old["state"], "error_code": old.get("error_code", "")})
            entry = {"key": key, "provider": provider, "recipient_masked": mask_number(recipient), "recipient_hash": hashlib.sha256(recipient.encode()).hexdigest()[:16],
                     "content_sha256": content_sha256, "data_class": data_class, "kind": kind, "state": ATTEMPTING, "attempts": (old or {}).get("attempts", 0) + 1,
                     "message_sid": "", "provider_status": "", "delivery": "", "error_code": "", "error": "", "created_at": self._stamp(), "updated_at": self._stamp(),
                     "history": history[-10:]}
            self._write(key, entry)
            return entry, None

    def update(self, key, **fields):
        with self._lock(key):
            entry = self.get(key)
            if entry is None:
                raise KeyError("unknown ledger key")
            entry.update(fields)
            entry["updated_at"] = self._stamp()
            self._write(key, entry)
            return entry

    def find_by_sid(self, sid):
        if not sid or not self.dir.is_dir():
            return None
        for p in sorted(self.dir.glob("*.json")):
            try:
                e = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if e.get("message_sid") == sid:
                return e
        return None

    def all(self):
        out = []
        if self.dir.is_dir():
            for p in sorted(self.dir.glob("*.json")):
                try:
                    out.append(json.loads(p.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    pass
        return out
