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
        self.voice = {'state': 'unknown', 'reason': '尚未檢查語音服務'}

    def check_inputs(self, values):
        self.disk_inputs = values
        self.disk_revision = revision(values)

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
            if automatic and (not self.desired_running or self.attempts >= 2 or time.monotonic() < self.retry_at):
                return {'ok': False, 'skipped': True}
            if not automatic:
                self.desired_running = True
                self.attempts = 0
            else:
                self.attempts += 1
            self.record('starting')
            try:
                result = operation()
            except Exception as exc:
                self.retry_at = time.monotonic() + (15 if self.attempts == 0 else 60)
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
                'recoveryExhausted': self.attempts >= 2,
                'checkedAt': self.checked_at, 'voice': dict(self.voice)}
