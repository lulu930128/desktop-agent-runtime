import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
import uuid

import launcher_qt
from kuro_launcher.config import pet_enabled, set_pet_enabled
from kuro_launcher.procs import ManagedProc
from kuro_launcher.qt_controller import QtLauncherController
from kuro_launcher.runtime_lifecycle import RuntimeLifecycle, source_revision


class Preferences(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "launcher_qt.py").touch()
        self.path = self.root / "kuro_launcher.settings.yaml"
        self.original = b"\xef\xbb\xbf# keep\r\nstartup_profile: {auto_start: true}\r\n"
        self.path.write_bytes(self.original)

    def test_roundtrip_and_revision(self):
        revision = source_revision(self.root)
        self.assertTrue(pet_enabled(self.path))
        set_pet_enabled(self.path, False)
        set_pet_enabled(self.path, False)
        self.assertFalse(pet_enabled(self.path))
        self.assertEqual(source_revision(self.root), revision)
        set_pet_enabled(self.path, True)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.path.write_bytes(self.original + b"other: true")
        self.assertNotEqual(source_revision(self.root), revision)

    def test_invalid_or_failed_replace(self):
        with patch("kuro_launcher.config.os.replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                set_pet_enabled(self.path, False)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.path.write_text('pet_enabled: "false"')
        with self.assertRaises(ValueError):
            pet_enabled(self.path)

    def controller(self):
        c = QtLauncherController.__new__(QtLauncherController)
        c.cfg = NS(root=self.root, tts_mode="legacy", llm_host="localhost", llm_port=1)
        c.lifecycle = RuntimeLifecycle(self.root, Mock())
        c.log = Mock()
        c.launch_pet_electron = Mock(return_value={})
        c.apply_outfit = Mock()
        return c

    def test_reconcile_restarts_llm_without_pet_until_enabled(self):
        c = self.controller()
        c.lifecycle.desired_running = True
        c.lifecycle.phase = "ready"
        set_pet_enabled(self.path, False)
        c._start_profile_impl = Mock(side_effect=lambda **kw: c.start_preferred_pet())
        with patch("kuro_launcher.qt_controller.port_is_open", return_value=False):
            c.reconcile_runtime()
        c._start_profile_impl.assert_called_once()
        c.launch_pet_electron.assert_not_called()
        c.apply_outfit.assert_not_called()
        set_pet_enabled(self.path, True)
        c.start_preferred_pet()
        c.launch_pet_electron.assert_called_once()

    def test_hot_switch_respects_disabled_preference(self):
        c = self.controller()
        c.cfg.bridge_host, c.cfg.bridge_port = "localhost", 2
        c.selected_character = c.selected_project = Mock(return_value=object())
        c.start_desktop_services = c._preload_profile_voice = Mock()
        c._prepare_runtime_profile = Mock(return_value=({}, {}))
        c._try_hot_switch_profile = Mock(return_value=True)
        set_pet_enabled(self.path, False)
        with patch("kuro_launcher.qt_controller.port_is_open", return_value=True):
            self.assertEqual(c.start_profile()["mode"], "hot-switch")
        c.launch_pet_electron.assert_not_called()
        c.apply_outfit.assert_not_called()
        self.assertFalse(pet_enabled(self.path))

    def test_stop_during_start_blocks_late_worker_and_recovery(self):
        c = self.controller()
        entered, release = threading.Event(), threading.Event()
        c._start_profile_impl = Mock(side_effect=lambda **kw: (entered.set(), release.wait(3)))
        c._stop_profile_impl = Mock()
        worker = threading.Thread(target=c.start_profile)
        worker.start()
        self.assertTrue(entered.wait(2))
        c.lifecycle.closing = True
        release.set()
        c.close()
        worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertFalse(c.lifecycle.desired_running)
        self.assertEqual(c.lifecycle.phase, "stopped")
        with self.assertRaises(RuntimeError):
            c.start_profile()
        c.reconcile_runtime()
        c._start_profile_impl.assert_called_once()

    def test_failed_live_non_listener_reenters_normal_cleanup_and_start(self):
        c = self.controller()
        c.lifecycle.phase = "failed"
        c.cfg.tts_mode = "central"
        c.cfg.bridge_host, c.cfg.bridge_port = "localhost", 2
        c.cfg.tts_host, c.cfg.tts_port = "localhost", 3
        c.cfg.logs_dir, c.cfg.llm_url = self.root, "fixture"
        c.current_run_id = None
        c.core_runtime = Mock()
        c.core_runtime.child_environment.return_value = {"KURO_CORE_INSTANCE":"test-session"}
        old = c.proc_llm = Mock()
        old.popen.poll.return_value = None
        c.proc_tts = c.proc_bridge = None
        c.selected_character = c.selected_project = Mock(return_value=object())
        c.start_desktop_services = c._preload_profile_voice = c._check_voice_capability = Mock()
        c._prepare_runtime_profile = Mock(return_value=({}, {}))
        c._wait_for_port_closed = c._wait_for_service_ready = Mock(return_value=(True, "ok"))
        set_pet_enabled(self.path, False)
        with patch("kuro_launcher.qt_controller.port_is_open", side_effect=[False, True, False]), \
                patch("kuro_launcher.qt_controller.get_listening_pid_windows", return_value=None), \
                patch("kuro_launcher.qt_controller.start_llm") as spawn:
            self.assertTrue(c.ensure_profile_running()["ok"])
        old.stop.assert_called_once()
        self.assertEqual(spawn.call_args.kwargs["core_environment"], c.core_runtime.child_environment.return_value)
        self.assertIs(c.proc_llm, spawn.return_value)
        self.assertEqual(c.lifecycle.phase, "ready")
        c.launch_pet_electron.assert_not_called()
        c.stop_pet_electron = Mock()
        c.close()
        self.assertFalse(pet_enabled(self.path))

    def test_verified_ready_child_does_not_switch_profile(self):
        c = self.controller()
        c.lifecycle.phase = "ready"
        c.proc_llm = Mock()
        c.proc_llm.popen.poll.return_value = None
        c.proc_llm.popen.pid = 42
        c.proc_pet_electron = Mock()
        c.proc_pet_electron.poll.return_value = None
        c.start_profile = Mock()
        with patch("kuro_launcher.qt_controller.port_is_open", return_value=True), \
                patch("kuro_launcher.qt_controller.get_listening_pid_windows", return_value=42):
            self.assertTrue(c.ensure_profile_running()["ok"])
        c.start_profile.assert_not_called()

    def test_ready_owned_llm_repairs_only_enabled_missing_pet(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                set_pet_enabled(self.path, enabled)
                c = self.controller()
                c.lifecycle.phase = "ready"
                c.proc_llm = Mock()
                c.proc_llm.popen.poll.return_value = None
                c.proc_llm.popen.pid = 42
                c.proc_pet_electron = None
                c.start_profile = Mock()
                c._try_hot_switch_profile = Mock()
                with patch("kuro_launcher.qt_controller.port_is_open", return_value=True), \
                        patch("kuro_launcher.qt_controller.get_listening_pid_windows", return_value=42):
                    self.assertTrue(c.ensure_profile_running()["ok"])
                self.assertEqual(c.launch_pet_electron.call_count, int(enabled))
                self.assertEqual(c.apply_outfit.call_count, int(enabled))
                c.start_profile.assert_not_called()
                c._try_hot_switch_profile.assert_not_called()
                self.assertIs(pet_enabled(self.path), enabled)

    def test_timeout_keeps_llm_and_pet_handles(self):
        c = self.controller()
        child = Mock(pid=9)
        child.poll.return_value = None
        child.wait.side_effect = subprocess.TimeoutExpired("fixture", 4)
        c.proc_llm = ManagedProc("test", child, None, None, None)
        with patch("kuro_launcher.procs.taskkill_tree"), self.assertRaises(subprocess.TimeoutExpired):
            c.stop_profile(stop_pet=False)
        self.assertIs(c.proc_llm.popen, child)
        c.proc_pet_electron = child
        c._pet_lifecycle_lock = threading.RLock()
        with patch("kuro_launcher.qt_controller.taskkill_tree"), self.assertRaises(subprocess.TimeoutExpired):
            c.stop_pet_electron()
        self.assertIs(c.proc_pet_electron, child)
        child.wait.side_effect = None
        with patch("kuro_launcher.qt_controller.taskkill_tree"):
            c.stop_pet_electron()
        self.assertIsNone(c.proc_pet_electron)


@unittest.skipUnless(os.name == "nt", "Windows desktop transport")
class Commands(unittest.TestCase):
    def setUp(self):
        from kuro_launcher import cli
        self.cli = cli
        for name in ("check_desktop", "discover", "available", "exchange", "spawn"):
            p = patch.object(cli, name)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.discover.return_value = (91, {91: (1, "a"), 92: (91, "b")}, [])
        self.ready = dict(boot="one", state="ready", pid=91, pids={"llm": 92})

    def run_cmd(self, action):
        return self.cli.Command(action, 5).run()

    def test_ready_is_read_only(self):
        self.exchange.return_value = self.ready
        self.assertEqual(self.run_cmd("start")[0], 0)
        self.assertEqual(self.exchange.call_count, 1)
        self.assertEqual(self.exchange.call_args.args[1], "status")
        self.spawn.assert_not_called()

    def test_ack_and_timeout_are_not_ready(self):
        self.exchange.side_effect = [dict(self.ready, state="starting"), {}, TimeoutError()]
        code, receipt = self.run_cmd("start")
        self.assertEqual((code, receipt["state"]), (3, "starting"))
        self.assertTrue(receipt["operation"])

    def test_restart_refuses_unverified_cleanup(self):
        self.exchange.side_effect = [self.ready, {"accepted": True}]
        self.assertNotEqual(self.run_cmd("restart")[0], 0)
        self.spawn.assert_not_called()

    def test_remaining_child_prevents_restart(self):
        self.exchange.side_effect = [self.ready, dict(cleaned=True, boot="one")]
        with patch.object(self.cli, "inventory", return_value=(None, {92: (91, "b")}, [])), \
                patch.object(self.cli.Command, "pause", side_effect=TimeoutError):
            code, receipt = self.run_cmd("restart")
        self.assertEqual((code, receipt["remaining"]), (3, [92]))
        self.spawn.assert_not_called()

    def test_unowned_service_survives_exit_and_restart(self):
        for action in ("stop", "restart"):
            new = dict(self.ready, pid=99, boot="two")
            self.exchange.side_effect = [self.ready, dict(cleaned=True, boot="one"), new, {}, new]
            self.spawn.return_value.pid = 99
            with patch.object(self.cli, "inventory", return_value=(None, {900: (8, "c")}, [900])), \
                    patch.object(self.cli, "instance_present", return_value=False), \
                    patch.object(self.cli, "check_cold_ports"), patch.object(self.cli, "stopped", return_value={"state":"stopped"}):
                code, receipt = self.run_cmd(action)
            self.assertEqual(code, 0, receipt)
            self.assertEqual(receipt["unownedOrUnknown"], [900])
            self.assertEqual(receipt["previous"]["children"], [92])
        self.spawn.assert_called_once()

    def test_reused_bridge_needs_contract_but_not_ownership(self):
        from kuro_launcher import qt_control
        cfg = NS(bridge_port=1, bridge_host="localhost", bridge_url="http://localhost")
        paths = {key: {"post": {}} for key in ("/translate", "/translate_debug", "/render_spoken")}
        with patch.object(qt_control, "get_listening_pid_windows", return_value=900), \
                patch.object(qt_control, "http_get_json", side_effect=[{"paths": paths}, {}]):
            self.assertEqual(qt_control.bridge_status(cfg, None),
                             dict(pid=900, ownership="unowned", contract=True))
            self.assertFalse(qt_control.bridge_status(cfg, None)["contract"])

    def test_wrong_desktop_or_old_owner_never_spawns(self):
        self.check_desktop.side_effect = self.cli.Refused("desktop_identity_mismatch")
        self.assertNotEqual(self.run_cmd("start")[0], 0)
        self.check_desktop.side_effect = None
        self.available.return_value = False
        self.assertNotEqual(self.run_cmd("start")[0], 0)
        self.spawn.assert_not_called()
        self.exchange.assert_not_called()

    def test_offline_stop_persists_without_spawn(self):
        self.discover.return_value = (None, {}, [])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.yaml"
            path.write_text("startup_profile: {}")
            with patch.object(self.cli, "SETTINGS", path), patch.object(self.cli, "offline_pet", return_value="stopped"):
                self.assertEqual(self.run_cmd("pet-stop")[0], 0)
                self.assertFalse(pet_enabled(path))
                self.assertEqual(self.run_cmd("stop")[1]["result"], "already-stopped")
        self.spawn.assert_not_called()

    def test_bad_arguments_single_json(self):
        p = subprocess.run([sys.executable, "-m", "kuro_launcher.cli", "pet", "--json"],
                           capture_output=True, text=True)
        self.assertEqual((p.returncode, json.loads(p.stdout)["exit"]), (2, 2))

    def test_exit_record_rejects_survivor_but_not_reused_pid(self):
        from kuro_launcher import desktop_ipc
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "exit.json"
            path.write_text(json.dumps({"tracked": {"9": "original"}}))
            with patch.object(desktop_ipc, "EXIT_RECORD", path):
                self.assertEqual(desktop_ipc.pending_exit({9: (1, "original")}), [9])
                self.assertFalse(desktop_ipc.pending_exit({9: (1, "replacement")}))

    def test_discovery_rejects_multiple_and_cross_session_owners(self):
        from kuro_launcher import desktop_ipc as ipc
        owner = NS(ProcessId=8, SessionId=ipc.SESSION, ExecutablePath=str(ipc.PYTHON))
        wmi = Mock()
        with patch.object(ipc.win32com.client, "GetObject", return_value=wmi), \
                patch.object(ipc, "process_rows", return_value={}):
            wmi.ExecQuery.side_effect = [[owner, owner], []]
            with self.assertRaisesRegex(ipc.Refused, "multiple_owners"):
                ipc.inventory()
            owner.SessionId += 1
            wmi.ExecQuery.side_effect = [[owner]]
            with self.assertRaisesRegex(ipc.Refused, "other_session"):
                ipc.inventory()

    def test_status_retries_racing_sample_without_mutation(self):
        self.exchange.side_effect = [dict(state="unknown", reason="lifecycle_busy"), self.ready]
        with patch.object(self.cli.Command, "pause"):
            self.assertEqual(self.run_cmd("status")[0], 0)
        self.assertEqual([call.args[1] for call in self.exchange.call_args_list], ["status", "status"])

    def test_real_pipe_roundtrip(self):
        from kuro_launcher.qt_web_host import register_candidate_scheme
        from PySide6.QtWidgets import QApplication, QWidget
        from kuro_launcher import qt_control
        if not QApplication.instance():
            register_candidate_scheme()
        app = QApplication.instance() or QApplication([])
        w = QWidget()
        w.controller = NS(lifecycle=NS(boot_id="fixture", revision="x", closing=False))
        w.work_web_candidate = NS(owner_port=NS(run_worker=None))
        name = "KuroTest" + uuid.uuid4().hex
        with patch.object(qt_control, "PIPE", name):
            control = qt_control.DesktopControl(w)
            script = (f"import time,uuid,json;import kuro_launcher.desktop_ipc as d;d.PIPE='{name}';"
                      f"print(json.dumps(d.exchange({os.getpid()},'hide',uuid.uuid4().hex,time.monotonic()+5)))")
            with subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE) as child:
                while child.poll() is None:
                    app.processEvents()
                    time.sleep(.01)
                self.assertEqual(child.returncode, 0)
                self.assertFalse(json.loads(child.stdout.read())["visible"])
            control.server.close()
            w.deleteLater()
