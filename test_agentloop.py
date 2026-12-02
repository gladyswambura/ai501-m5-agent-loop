"""Append-only audit log. Every line carries the hash of the line before it,
so changing, removing or re-ordering any line breaks the chain and is detected.
Each line is also a JSON log: ISO-8601 UTC time, trace id, latency in microseconds, status.
"""
import hashlib
import json
import os
import threading
import uuid
from datetime import datetime, timezone

GENESIS = "0" * 64


def _digest(prev, body):
    return hashlib.sha256((prev + json.dumps(body, sort_keys=True, separators=(",", ":"))).encode()).hexdigest()


def read(path):
    """Return (events, good_bytes, torn). A half-written last line is ignored."""
    events, good, torn = [], 0, False
    if not os.path.exists(path):
        return events, 0, False
    with open(path, "rb") as f:
        data = f.read()
    pos = 0
    while pos < len(data):
        end = data.find(b"\n", pos)
        if end == -1:
            torn = True
            break
        try:
            events.append(json.loads(data[pos:end]))
        except ValueError:
            torn = True
            break
        pos = end + 1
        good = pos
    return events, good, torn


def verify(path):
    """Return (ok, number_of_events, first_bad_seq)."""
    events, _, _ = read(path)
    prev = GENESIS
    for i, e in enumerate(events):
        body = {k: v for k, v in e.items() if k not in ("hash", "prev")}
        if e.get("prev") != prev or e.get("hash") != _digest(prev, body) or e.get("seq") != i:
            return False, len(events), i
        prev = e["hash"]
    return True, len(events), None


class AuditLog:
    def __init__(self, path, sync_every=1, resume=False):
        self.path, self.sync_every = path, sync_every
        self._lock = threading.Lock()
        self._prev, self._seq, self._since_sync = GENESIS, 0, 0
        if resume and os.path.exists(path):
            events, good, _ = read(path)
            with open(path, "r+b") as f:       # cut off a half-written last line
                f.truncate(good)
            if events:
                self._prev, self._seq = events[-1]["hash"], len(events)
        elif os.path.exists(path):
            os.remove(path)
        self._f = open(path, "ab")

    def append(self, status, latency_us=0, trace_id=None, **fields):
        with self._lock:
            body = {"seq": self._seq,
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "trace_id": trace_id or uuid.uuid4().hex[:16],
                    "latency_us": int(latency_us), "status": status, **fields}
            event = dict(body, prev=self._prev, hash=_digest(self._prev, body))
            self._f.write((json.dumps(event, sort_keys=True) + "\n").encode())
            self._f.flush()
            self._since_sync += 1
            if self._since_sync >= self.sync_every:
                os.fsync(self._f.fileno())
                self._since_sync = 0
            self._prev, self._seq = event["hash"], self._seq + 1
            return event

    def close(self):
        with self._lock:
            self._f.flush()
            os.fsync(self._f.fileno())
            self._f.close()
