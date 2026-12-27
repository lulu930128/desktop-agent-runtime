"""Disposable owner fixtures. No service manager, process kill or live desktop endpoints."""
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from types import SimpleNamespace as NS
import threading
import unittest
from unittest.mock import Mock, patch

from kuro_launcher import runtime_health as health
from kuro_launcher.qt_chat_client import QtRuntimeChatClient
from kuro_launcher.qt_control import DesktopControl, classify
from kuro_launcher.runtime_lifecycle import RuntimeLifecycle


class Recovery(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch("kuro_launcher.runtime_lifecycle.inventory", return_value={"launcher":"v1"}))
        self.life = life = RuntimeLifecycle(Path.cwd(), Mock())
        life.phase = "ready"
        life.desired_running = True
        life.activity = dict(uid="qt")
        self.clock = 100.
        stack.enter_context(patch("kuro_launcher.runtime_lifecycle.time", monotonic=lambda:self.clock, time=lambda:self.clock))
        self.ports = {1:11, 2:12, 3:13, 4:14}
        stack.enter_context(patch.object(health, "listener", lambda e:self.ports.get(e[1]) if e else None))
        stack.enter_context(patch.object(health, "pet_enabled", return_value=True))
        self.info = dict(ok=True, backend_pid=11, default_conf_uid="a", agents=[dict(busy=False,client_uid="qt",status="ready")],
                         client_roles={"qt":"qt-primary"}, initialized_presentations=["a","b"])
        self.http = stack.enter_context(patch.object(health, "http_get_json", return_value=self.info))
        self.bridge = stack.enter_context(patch("kuro_launcher.qt_control.bridge_status",return_value=dict(contract=True)))
        self.spawn = stack.enter_context(patch("kuro_launcher.services.start_llm"))
        cfg = NS(root=Path.cwd(), llm_host="localhost", llm_port=1, core_port=2, core_enabled=True,
                 core_mail_enabled=True, bridge_host="localhost", bridge_port=3, pet_control_port=4,
                 pet_control_host="localhost", logs_dir=Path.cwd())
        def proc(pid):
            return Mock(pid=pid,poll=Mock(return_value=None))
        self.shell = dict(instanceId="test", agents=[dict(agentId=a, presentationInstance=a, visible=False,
            renderer=dict(available=True,wsConnected=True),capability=dict(state="hidden",modelReady=True)) for a in "ab"])
        self.c = c = NS(cfg=cfg, lifecycle=life, current_run_id="fixture", log=Mock(),
            core_runtime=Mock(proc=Mock(popen=proc(12)),ready=Mock(return_value={})),
            mail_poller_runtime=Mock(proc=proc(15),boot_revision=Mock(return_value="a"*16),
                                     cadence=Mock(return_value="observing")),
            proc_bridge=Mock(popen=proc(13)), proc_llm=Mock(popen=proc(11)), proc_pet_electron=proc(14),
            llm_launcher_endpoint=Mock(), desktop_agents={a:NS(headless=a=="c") for a in "abc"},
            _read_pet_shell_status=Mock(return_value=self.shell), run_pet_command=Mock(), _stop_bridge_impl=Mock(),
            _ensure_bridge_on_start=Mock(),stop_pet_electron=Mock(), start_preferred_pet=Mock())
        for stop, port in [(c.proc_llm.stop,1),(c.core_runtime.stop,2),(c._stop_bridge_impl,3),(c.stop_pet_electron,4)]:
            stop.side_effect=lambda *a,p=port,**kw:self.ports.pop(p,None)
        self.spawn.return_value=c.proc_llm

    def ticks(self,n=3):
        for _ in range(n):
            health.reconcile(self.c)
            self.clock+=10

    def test_dead_child_requires_fresh_complete_inventory_before_stop_or_spawn(self):
        self.c.proc_llm.popen.poll.return_value = 2
        self.ports.pop(1)
        for value in ("v2", None):
            self.life.check_inputs(self.life.boot_inputs)
            with patch("kuro_launcher.runtime_lifecycle.inventory", return_value={"launcher": value}) as read:
                self.ticks(1)
                read.assert_called_once_with(self.life.root)
            self.assertTrue(self.life.snapshot()["restartRequired"])
            self.c.proc_llm.stop.assert_not_called()
            self.spawn.assert_not_called()

    def test_maintenance_cannot_overwrite_new_boot_or_block_health(self):
        from kuro_launcher.qt_controller import QtLauncherController
        entered, release = threading.Event(), threading.Event()
        def slow(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(4))
            return {"launcher": "obsolete"}
        c = self.c
        c.cfg.tts_mode = "legacy"
        c.reconcile_profile_effect = lambda: True
        with patch("kuro_launcher.runtime_revision.inventory", side_effect=slow), \
             patch("kuro_launcher.asset_inventory.capacity") as capacity:
            worker = threading.Thread(target=QtLauncherController.maintain_runtime, args=(c,))
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                QtLauncherController.reconcile_runtime(c)
                self.http.assert_called_once()
                self.life.boot_id = "different"
            finally:
                release.set()
                worker.join(4)
            self.assertFalse(worker.is_alive())
            capacity.assert_not_called()
            self.assertEqual(self.life.disk_inputs, self.life.boot_inputs)

    def test_bootstrap_budget_recovers_only_after_stability(self):
        for _ in range(3):
            self.life.start(lambda:None,automatic=True)
            self.life.sample("conversation","ready")
            self.clock+=61
            self.life.sample("conversation","ready")
            self.assertEqual(self.life.attempts,0)

    def test_three_stable_recoveries_and_backoff(self):
        for _ in range(3):
            self.http.side_effect=TimeoutError
            self.ticks()
            self.assertEqual(self.life.units["conversation"]["attempts"],1)
            self.ports[1]=11
            self.http.side_effect=None
            self.ticks(7)
            self.assertEqual(self.life.units["conversation"]["attempts"],0)
        self.assertEqual(self.spawn.call_count,3)
        self.c.core_runtime.stop.assert_not_called()
        self.c.stop_pet_electron.assert_not_called()
        self.c.mail_poller_runtime.stop.assert_not_called()
        self.c._stop_bridge_impl.assert_not_called()
        self.http.side_effect=TimeoutError
        self.ticks(16)
        self.assertLessEqual(self.spawn.call_count,6)

    def test_external_disabled_busy_and_revision_fences(self):
        self.c.cfg.bridge_host="remote"
        self.c.cfg.core_enabled=False
        self.ports[1]=999
        self.ticks(4)
        self.assertEqual(self.life.units["conversation"]["state"],"external")
        self.assertEqual(self.life.units["bridge"]["state"],"external")
        self.assertEqual(self.life.units["mail"]["state"],"disabled")
        self.ports[1]=11
        self.http.side_effect=TimeoutError
        self.life.activity["busy"]=True
        self.ticks(4)
        self.life.activity["busy"]=False
        self.life.disk_revision="changed"
        self.ticks(4)
        self.life.disk_revision=self.life.revision
        self.life.desired_running=False
        self.ticks(4)
        self.life.desired_running=True
        self.life.closing=True
        self.ticks(4)
        self.spawn.assert_not_called()
        self.c.proc_llm.stop.assert_not_called()

    def test_dead_children_ignore_stale_busy_but_never_replace_foreign_listener(self):
        self.life.activity["busy"] = True
        self.info["agents"][0]["busy"] = True
        self.c.mail_poller_runtime.proc.poll.return_value = 2
        self.ticks(1)
        self.c.mail_poller_runtime.start.assert_called_once()
        self.c.proc_llm.popen.poll.return_value = 3
        self.ports[1] = 888
        self.ticks(1)
        self.spawn.assert_not_called()
        self.ports.pop(1)
        self.ticks(1)
        self.spawn.assert_called_once()
        self.c.core_runtime.stop.assert_not_called()

    def test_cadence_ignores_denied_refresh(self):
        from kuro_launcher.mail_poller_runtime import MailPollerRuntime
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            cfg = NS(root=Path(folder), open_llm_dir=Path(folder),core_mail_status_path=Path(folder)/"status",
                     core_mail_work_path=Path(folder)/"work")
            owner = MailPollerRuntime(cfg, Mock())
            metrics = dict(lastAttemptOk=True,lastAttemptAt="first")
            import os
            with patch.dict(os.environ,KURO_MAIL_BRIEFING_AUTO="1",KURO_GMAIL_PREFERENCES_FILE=str(cfg.root/"prefs")), \
                 patch("kuro_core.mail_adapter.build_mail_status",return_value=dict(item=dict(metrics=metrics))), \
                 patch("kuro_launcher.mail_poller_runtime.time",monotonic=lambda:self.clock):
                self.assertEqual(owner.cadence(),"observing")
                self.clock+=1810
                self.assertEqual(owner.cadence(),"overdue")
                metrics["lastAttemptOk"]=False
                self.assertEqual(owner.cadence(),"source")
                self.clock+=3600
                self.assertEqual(owner.cadence(),"source")
                (cfg.root/"prefs").write_text('{"autoRefresh":false}')
                self.assertEqual(owner.cadence(),"disabled")

    def test_core_mail_bridge_and_pet_independent(self):
        c=self.c
        c.schedule_delivery=NS(busy=True)
        c.core_runtime.ready.side_effect=TimeoutError
        self.ticks()
        c.core_runtime.stop.assert_not_called()
        c.schedule_delivery.busy=False
        self.ticks(1)
        c.core_runtime.start.assert_called_once()
        c.core_runtime.ready.side_effect=None
        self.ports[2]=12
        c.mail_poller_runtime.boot_revision.return_value=None
        self.ticks()
        c.mail_poller_runtime.start.assert_called_once()
        c.mail_poller_runtime.boot_revision.return_value="x"*16
        self.bridge.return_value=dict(contract=False)
        self.life.suppressed.add("bridge")
        self.ticks()
        c._stop_bridge_impl.assert_not_called()
        self.life.suppressed.clear()
        self.ticks()
        c._ensure_bridge_on_start.assert_called_once()
        self.ports[3]=13
        self.bridge.return_value=dict(contract=True)
        c._read_pet_shell_status.side_effect=TimeoutError
        self.ticks()
        c.start_preferred_pet.assert_called_once()
        self.spawn.assert_not_called()

    def test_nonfocused_renderer_and_missing_qt_handshake(self):
        self.ticks()
        rows=health.presentations(self.c.desktop_agents,self.shell,self.info)
        self.assertEqual(set(rows),{"a","b"})
        self.assertTrue(all(a["ready"] for a in rows.values()))
        self.c.run_pet_command.assert_not_called()
        self.shell["agents"][1]["renderer"]["wsConnected"]=False
        self.ticks()
        self.c.run_pet_command.assert_called_once_with("reload-frontend",dict(
            agentId="b",expectedPresentation="b",expectedInstanceId="test"))
        self.c.stop_pet_electron.assert_not_called()
        self.info.update(client_roles={},controllable_client_uids=["other"])
        self.ticks()
        self.assertEqual(self.life.units["conversation"]["state"],"occupied")
        self.spawn.assert_not_called()
        self.assertEqual(classify(dict(phase="ready",checks=dict(agents=False)),True,False,False)[0],"degraded")

    def test_drain_timeout_continues_same_shutdown(self):
        control=DesktopControl.__new__(DesktopControl)
        control.c=self.c
        control.c.close=Mock()
        control.w=Mock()
        control.w.schedule_delivery.drain.side_effect=[False,True]
        control.stopping=control.closed=False
        control.last=None
        control.worker=lambda fn,finish:finish(fn())
        done=Mock()
        with patch("kuro_launcher.qt_control.record_exit",return_value=[]), patch("kuro_launcher.qt_control.QTimer") as timer:
            control.stop(done)
            control.w.schedule_delivery.begin_stop.assert_called_once()
            control.c.close.assert_not_called()
            self.assertTrue(control.stopping)
            timer.singleShot.call_args.args[-1]()
            self.assertTrue(control.closed)
            control.c.close.assert_called_once()
            done.assert_called_once()


class Connections(unittest.TestCase):
    def test_live_tcp_with_invalid_readiness(self):
        class Wrong(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok":false}')
            def log_message(self,*args):
                pass
        server=ThreadingHTTPServer(("127.0.0.1",0),Wrong)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            import os
            c=NS(llm_launcher_endpoint=lambda path:f"http://127.0.0.1:{server.server_port}"+path)
            state,_=health.probe(c,"conversation",server.server_address,Mock(pid=os.getpid(),poll=lambda:None))
            self.assertEqual(state,"unhealthy")
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_upgrade_is_not_handshake_and_busy_recovers(self):
        client=QtRuntimeChatClient()
        logs=[]
        client.log_event.connect(logs.append)
        for _ in range(3):
            client._ws_app=app=Mock()
            client._on_open(app)
            self.assertFalse(client.connected)
            client._on_close(app,4409,"primary_occupied")
        self.assertTrue(client.primary_occupied)
        self.assertEqual(len(logs),1)
        client._ws_app=app=Mock()
        client._on_open(app)
        client._on_message(app,json.dumps(dict(type="set-model-and-conf",client_uid="uid",conf_uid="a",
                          context_id="ctx",history_protocol="kuro.conversation.history.v1")))
        self.assertTrue(client.history_ready)
        self.assertFalse(client.primary_occupied)
        client.disconnect()
