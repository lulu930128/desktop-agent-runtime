"""Launcher-owned capability state and bounded recovery, independent of the UI."""
import json
import os
from pathlib import Path
import threading
import time
import uuid

from .runtime_revision import inventory, revision, source_revision as source_revision


class RuntimeLifecycle:
    def __init__(self, root: Path, log):
        self.lock = threading.RLock()
        self.root, self.log = root, log
        self.boot_id = uuid.uuid4().hex
        self.scan_cache = {}
        self.boot_inputs = inventory(root)
        self.disk_inputs = self.boot_inputs
        self.revision = revision(self.boot_inputs)
        self.disk_revision = self.revision
        self.closing = False
        self.desired_running = False
        self.phase = 'stopped'
        self.reason = ''
        self.attempts = 0
        self.retry_at = 0.0
        self.checked_at = 0.0
        self.units = {}
        self.suppressed = set()
        self.external = set()
        self.activity = {}
        self.voice = {'state': 'unknown', 'reason': '尚未檢查語音服務'}

    def sample(self, name, state, *, now=None):
        """Require consecutive observations. A quick restart isn't stable recovery."""
        now = time.monotonic() if now is None else now
        row = self.units.setdefault(name, dict(attempts=0, failures=0, retryAt=0., healthySince=None))
        row["state"] = state
        if state == "ready":
            row["failures"] = 0
            if row["healthySince"] is None:
                row["healthySince"] = now
            if now - row["healthySince"] >= 60:
                row.update(attempts=0, retryAt=0.)
                if name == "conversation":
                    self.attempts = self.retry_at = 0
            return False
        row["healthySince"] = None
        if state not in ("unhealthy", "exited"):
            row["failures"] = 0
            return False
        row["failures"] += 1
        return (state == "exited" or row["failures"] >= 3) and now >= row["retryAt"]

    def recover(self, name, operation):
        row = self.units[name]
        if self.closing or not self.desired_running or time.monotonic() < row["retryAt"]:
            return
        row.update(attempts=row["attempts"]+1, failures=0, state="recovering")
        try:
            operation()
        except Exception as exc:
            row["state"] = "failed"
            self.log(f"[runtime] {name} recovery failed: {type(exc).__name__}")
        finally:
            row["retryAt"] = time.monotonic() + min(900, 30 * 2**min(5, row["attempts"]-1))

    def check_inputs(self, values):
        self.disk_inputs = values
        self.disk_revision = revision(values)

    def verify_recovery(self):
        """Re-read all inputs under the existing lifecycle lock before a repair."""
        if self.closing or not self.desired_running or self.snapshot()["restartRequired"]:
            return False
        boot = self.boot_id
        values = inventory(self.root)
        if self.closing or boot != self.boot_id or not self.desired_running:
            return False
        self.check_inputs(values)
        return not self.snapshot()["restartRequired"]

    def record(self, phase, reason=''):
        self.phase, self.reason = phase, reason
        event = {'event': 'runtime-state', 'boot_id': self.boot_id,
                 'phase': phase, 'reason': reason, 'attempts': self.attempts,
                 'time': time.time()}
        line = '[runtime] ' + json.dumps(event, ensure_ascii=False)
        print(line, flush=True)
        self.log(line)

    def start(self, operation, *, automatic=False):
        if not self.lock.acquire(blocking=False):
            return {'ok': True, 'pending': True, 'mode': 'already-starting'}
        try:
            if self.closing:
                raise RuntimeError("owner_stopping")
            if automatic and (not self.desired_running or time.monotonic() < self.retry_at):
                return {'ok': False, 'skipped': True}
            if not automatic:
                self.desired_running = True
                self.attempts = 0
                self.retry_at = 0
                self.units.clear()
            else:
                self.attempts += 1
                if self.attempts >= 2:
                    self.retry_at = time.monotonic() + min(900, 120 * 2**min(3, self.attempts-2))
            self.record('starting')
            try:
                result = operation()
            except Exception as exc:
                self.retry_at = max(self.retry_at, time.monotonic() + (15 if self.attempts == 0 else 60))
                self.record('failed', str(exc)[:800])
                raise
            if self.closing or not self.desired_running:
                self.desired_running = False
                return {'ok': False, 'skipped': True}
            self.record('ready')
            # Do not reset the automatic restart budget on short-lived success.
            return result
        finally:
            self.lock.release()

    def snapshot(self):
        return {'contractVersion': 1, 'pid': os.getpid(), 'bootId': self.boot_id,
                'sourceRevision': self.revision, 'diskRevision': self.disk_revision,
                'restartRequired': self.revision != self.disk_revision or None in self.disk_inputs.values(),
                'desiredRunning': self.desired_running, 'phase': self.phase,
                'reason': self.reason, 'recoveryAttempts': self.attempts,
                'recoveryExhausted': self.attempts >= 2 and time.monotonic() < self.retry_at,
                'checkedAt': self.checked_at, 'voice': dict(self.voice),
                'units': {name: dict(row) for name, row in self.units.copy().items()}}
