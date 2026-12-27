"""RF2 AC-03. Exercise the installed children without a desktop, user data or real ports."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import launcher_qt  # vendored imports only
from kuro_launcher import log_lifecycle as logs
from kuro_launcher.core_runtime import CoreRuntime
from kuro_launcher.procs import spawn_process
from kuro_launcher.qt_controller import QtLauncherController
from kuro_launcher.runtime_logging import setup_runtime_logging
from kuro_launcher.utils import build_logs_dir

ROOT = Path(__file__).resolve().parents[1]
ELECTRON = ROOT / "pet-electron/node_modules/electron/dist/electron.exe"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Clock(datetime):
    offset = 0

    @classmethod
    def now(cls):
        return datetime.now() + timedelta(days=cls.offset)


class Capture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.logs = self.root / "primary"
        self.cfg = SimpleNamespace(root=self.root, logs_dir=self.logs, open_llm_dir=self.root / "llm")
        self.ui = QtLauncherController.__new__(QtLauncherController)
        config = patch.multiple(logs, SPOOL=self.root / "local", datetime=Clock)
        config.start()
        self.addCleanup(config.stop)
        Clock.offset = 0

    def test_launcher_tee_tracks_fallback_then_reconnect(self):
        self.logs.touch()
        with patch.object(sys, "stdout"), patch.object(sys, "stderr"):
            path = setup_runtime_logging(build_logs_dir(self.logs, "launcher-qt", aggregate_daily=True))
            self.assertTrue(path.is_relative_to(logs.spool(self.logs)))
            self.logs.unlink()
            print("after recovery")
            target = sys.stdout.stream_b.current_path
            self.assertTrue(target.is_relative_to(self.logs))
            self.assertIn("after recovery", target.read_text("utf8"))

    def test_silent_child_cannot_claim_older_daily_output(self):
        old = build_logs_dir(self.logs, "bridge", aggregate_daily=True) / "bridge.combined.log"
        old.parent.mkdir(parents=True)
        old.write_text("old failure", encoding="utf8")
        proc = spawn_process("bridge", [sys.executable, "-c", "pass"], self.root,
                             self.logs, aggregate_daily=True)
        self.addCleanup(proc.stop)
        self.assertEqual(proc.popen.wait(timeout=10), 0)
        self.assertEqual(self.ui._recent_process_log_excerpt(proc), "")
        self.assertIsNone(proc.combined_path)
        self.assertEqual(proc.diagnostic_location, "no captured output")
        ready, message = self.ui._wait_for_service_ready("bridge", "127.0.0.1", 1, proc, timeout_s=1)
        self.assertFalse(ready)
        self.assertIn("no captured output", message)
        self.assertNotIn("old failure", message)

    def test_burst_drain_after_error_exit(self):
        command = [sys.executable, "-c",
                   "import sys\nfor n in range(2048): print('event-%04d '%n+'x'*96)\n"
                   "sys.stderr.buffer.write(b'failure-\\xff');sys.exit(7)"]
        child = spawn_process("llm", command, self.root, self.logs, run_id="burst")
        self.addCleanup(child.stop)
        self.assertEqual(child.popen.wait(timeout=15), 7)
        self.assertTrue(child.close())
        self.assertEqual(child.combined_path, child.err_path)
        lines = child.out_path.read_text("utf8").splitlines()
        self.assertEqual([line.split("event-")[1][:4] for line in lines if "event-" in line],
                         [f"{n:04d}" for n in range(2048)])
        self.assertTrue(any("[STDERR] failure-\ufffd" in line for line in lines))
        with patch.object(Path, "read_text", side_effect=AssertionError("whole-file read")):
            tail = self.ui._recent_process_log_excerpt(child, max_lines=3)
            self.assertIn("event-2047", tail)
            self.assertEqual(len(tail.splitlines()), 3)
        from kuro_launcher.procs import capture_failures
        before = capture_failures()["excerpt"]
        with patch.object(Path, "open", side_effect=PermissionError):
            failure = self.ui._startup_diagnostics(child)
        self.assertIn(str(child.combined_path), failure)
        self.assertIn("excerpt unavailable", failure)
        self.assertEqual(capture_failures()["excerpt"], before + 1)

    def wait_log(self, child, key):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if key in self.ui._recent_process_log_excerpt(child):
                return
            self.assertIsNone(child.popen.poll())
            time.sleep(.025)
        self.fail(f"missing diagnostic {key}")

    def exercise(self, child):
        pid = child.popen.pid

        def emit(n):
            (self.root / str(n)).touch()
            self.wait_log(child, f"rf2-{pid}-{n}")
            self.assertIsNone(child.popen.poll())

        Clock.offset = -1
        emit(1)
        first = child.combined_path
        Clock.offset = 0
        emit(2)
        self.assertNotEqual(child.combined_path.parent, first.parent)
        self.assertTrue(first.is_file())
        with patch.object(logs, "LIMIT", 4):
            emit(3)
        self.assertTrue(list(child.combined_path.parent.glob("*.closed")))
        parked = self.root / "parked"
        self.logs.rename(parked)
        self.logs.touch()
        try:
            emit(4)
            self.assertTrue(child.combined_path.is_relative_to(logs.spool(self.logs)))
            self.assertEqual(logs.maintain(self.cfg, apply=True)["state"], "offline")
        finally:
            self.logs.unlink()
            parked.rename(self.logs)
        self.assertEqual(logs.maintain(self.cfg, apply=True)["copied"], 1)
        self.assertEqual(logs.maintain(self.cfg, apply=True)["copied"], 0)
        self.assertTrue(child.combined_path.is_relative_to(self.logs / "offline"))
        self.wait_log(child, f"rf2-{pid}-4")
        emit(5)
        content = "".join(p.read_text("utf8") for p in self.logs.rglob("*") if p.is_file())
        for n in range(1, 6):
            self.assertEqual(content.count(f"rf2-{pid}-{n}"), 1)
        print(f"AC03 child={child.name} pid={pid} seq=1..5 exact, copied=1/0")

    @unittest.skipUnless((ROOT / "envs/kuro-llm310/python.exe").is_file(), "installed Core Python")
    def test_core_service(self):
        # Inject deterministic diagnostic writes only into this child. Its real
        # Core service must still pass the production PID and instance checks.
        (self.root / "sitecustomize.py").write_text("""
import os, time, threading
from pathlib import Path
def probe():
    for i in range(1, 6):
        while not Path(__file__).with_name(str(i)).exists():
            time.sleep(.02)
        print(f"rf2-{os.getpid()}-{i}", flush=True)
threading.Thread(target=probe, daemon=True).start()
""", encoding="utf8")
        core = CoreRuntime(SimpleNamespace(core_enabled=True, core_port=free_port(),
            core_db_path=self.root / "core.sqlite3", root=ROOT, env_llm=ROOT / "envs/kuro-llm310",
            logs_dir=self.logs), lambda msg: None)
        self.addCleanup(core.stop)
        with patch.dict(os.environ, PYTHONPATH=str(self.root)):
            self.assertTrue(core.start())
        self.exercise(core.proc)
        self.assertEqual(core.ready()["pid"], core.proc.popen.pid)

    @unittest.skipUnless(ELECTRON.is_file(), "installed Electron")
    def test_electron_main(self):
        # Empty presentation roster prevents window creation and backend access.
        # Run the real main entry with its own single-instance lock and logger.
        (self.root / "package.json").write_text('{"name":"rf2-isolated","main":"index.js"}')
        (self.root / "index.js").write_text("""
const fs = require('node:fs'), path = require('node:path');
const {app} = require('electron');
const src = """ + json.dumps(str(ROOT / "pet-electron/src")) + """;
process.env.KURO_PRESENTATIONS = '[]';
require(path.join(src,'main.js'));
const log = require(path.join(src,'main-process/pet-logger')).createPetLogger(app);
let n = 1;
setInterval(() => {
    if (fs.existsSync(path.join(__dirname,'end'))) app.quit();
    if (fs.existsSync(path.join(__dirname,String(n)))) log('rf2-'+process.pid+'-'+n++);
}, 20);
""", encoding="utf8")
        self.ui.cfg = SimpleNamespace(llm_url="http://127.0.0.1:1", llm_host="127.0.0.1", llm_port=1,
            pet_control_host="127.0.0.1", pet_control_port=free_port(), logs_dir=self.logs,
            pet_electron_dir=self.root)
        self.ui.log = lambda msg: None
        self.ui.presentation_state = lambda: {"presentation": {}}
        self.ui._pet_electron_runtime = lambda: (ELECTRON, "")
        popen = subprocess.Popen
        def isolated(command, **kwargs):
            command.insert(1, f"--user-data-dir={self.root / 'userdata'}")
            return popen(command, **kwargs)
        with patch.object(subprocess, "Popen", isolated):
            proc = self.ui._spawn_pet_electron_locked()
        try:
            self.wait_log(self.ui._pet_output, "control-server-ready")
            self.exercise(self.ui._pet_output)
        finally:
            (self.root / "end").touch()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=4)
            self.ui._reconcile_tracked_pet_process()
        self.assertEqual(proc.returncode, 0)
        self.assertIsNone(self.ui._pet_output)
