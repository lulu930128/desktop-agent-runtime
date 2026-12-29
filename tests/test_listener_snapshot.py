import os
import socket
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from kuro_launcher import utils, runtime_health as health
from kuro_launcher.qt_controller import QtLauncherController


@unittest.skipUnless(os.name == "nt", "Windows TCP ownership")
class ListenerSample(unittest.TestCase):
    def test_real_dual_stack_and_scope(self):
        with socket.socket() as v4, socket.socket(socket.AF_INET6) as v6:
            v4.bind(("127.0.0.1", 0))
            v6.bind(("::1", 0))
            v4.listen()
            v6.listen()
            with patch.object(utils, "_tcp_owners", wraps=utils._tcp_owners) as sample, \
                    patch.object(subprocess, "check_output", side_effect=AssertionError), utils.listener_snapshot():
                for sock in (v4, v6):
                    host, port = sock.getsockname()[:2]
                    self.assertEqual(health.listener((host, port)), os.getpid())
                self.assertEqual(sample.call_count, 1)
        self.assertIsNone(utils.get_listening_pid_windows(port, host))

    def test_ambiguous_or_unavailable_is_not_owned(self):
        rows = [("::", 1, 7), ("0.0.0.0", 1, 8)]
        with patch.object(utils, "_tcp_owners", return_value=rows), utils.listener_snapshot():
            self.assertIsNone(utils.get_listening_pid_windows(1, "localhost"))
            self.assertEqual(utils.get_listening_pid_windows(1, "127.0.0.1"), 8)
            self.assertEqual(utils.get_listening_pid_windows(1, "::1"), 7)
        with patch.object(utils, "_tcp_owners", side_effect=OSError), \
                patch.object(subprocess, "check_output", side_effect=["TCP [::1]:7 [::]:0 LISTENING 41", OSError]), \
                patch.object(health, "port_is_open", return_value=True):
            self.assertEqual(health.listener(("::1", 7)), 41)
            self.assertEqual(health.listener(("::1", 7)), -1)

    def test_replacement_blocks_recovery_and_disabled_is_not_probed(self):
        endpoint = ("127.0.0.1", 7)
        life = Mock(phase="ready", closing=False, desired_running=True, suppressed={"conversation", "pet"},
                    activity={}, external=set())
        life.snapshot.return_value = dict(restartRequired=False)
        life.sample.return_value = True
        proc = Mock(pid=41)
        proc.poll.return_value = None
        cfg = NS(root=Path("."), llm_host=endpoint[0], llm_port=1, core_enabled=False,
                 core_port=2, bridge_host=endpoint[0], bridge_port=7, pet_control_host=endpoint[0], pet_control_port=3)
        c = NS(cfg=cfg, lifecycle=life, current_run_id="test", proc_bridge=NS(popen=proc))
        with patch.object(utils, "_tcp_owners", side_effect=[[(*endpoint,41)], [(*endpoint,42)]]) as sample, \
                patch.object(health, "pet_enabled", return_value=False), patch.object(health, "mail_enabled", return_value=False), \
                patch("kuro_launcher.qt_control.http_get_json", side_effect=OSError):
            cfg.bridge_url = "fixture"
            health.reconcile(c)
            self.assertEqual(sample.call_count, 2)
            life.recover.assert_not_called()
            life.sample.assert_any_call("core", "disabled")

    def test_untracked_tts_is_not_a_kill_target(self):
        with patch("kuro_launcher.qt_controller.taskkill_tree") as kill:
            QtLauncherController._stop_tts_impl(NS(cfg=NS(tts_mode="legacy"), proc_tts=None), kill_external=True)
            kill.assert_not_called()

    def test_notification_cursor_forwarding(self):
        c = Mock()
        QtLauncherController.read_schedule_notifications(c, cursor="a+b=")
        c._core_request.assert_called_once_with("/v1/schedule/notifications?cursor=a%2Bb%3D")
