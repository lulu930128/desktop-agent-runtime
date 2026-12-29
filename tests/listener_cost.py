"""Measure same-process Windows listeners. No launcher, external HTTP or model."""
import os
import socket
import statistics
import subprocess
import threading
import time
from pathlib import Path
from contextlib import ExitStack
from types import SimpleNamespace as NS
from unittest.mock import patch

from kuro_launcher import qt_control as control, runtime_health as health, utils


def run():
    with ExitStack() as stack:
        ports = []
        for _ in range(4):
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            ports.append(sock.getsockname()[1])
        cfg = NS(root=Path(os.environ["PROJECT_TEST_TEMP"]), core_enabled=True,
                 llm_host="127.0.0.1", bridge_host="127.0.0.1", pet_control_host="127.0.0.1",
                 llm_port=ports[0], core_port=ports[1], bridge_port=ports[2], pet_control_port=ports[3],
                 bridge_url="fixture")
        proc = NS(pid=os.getpid(), poll=lambda: None)
        unit = NS(popen=proc)
        life = NS(lock=threading.RLock(), phase="ready", desired_running=True, closing=False, revision="x",
                  disk_revision="x", boot_inputs={}, voice={}, activity={}, external=set(), suppressed=set(),
                  snapshot=lambda: dict(units={}, restartRequired=False), sample=lambda *_: False)

        def pet():
            assert utils.get_listening_pid_windows(ports[3], "127.0.0.1") == proc.pid
            return dict(renderer=dict(available=True, wsConnected=True))

        c = NS(cfg=cfg, lifecycle=life, proc_llm=unit, proc_bridge=unit, proc_tts=None, proc_pet_electron=proc,
               core_runtime=NS(proc=unit, ready=lambda: {}, request=lambda *_: {}), mail_poller_runtime=NS(proc=None),
               desktop_agents={}, current_run_id="fixture", llm_launcher_endpoint=lambda _: "fixture", _read_pet_shell_status=pet)
        for module in (health, control):
            stack.enter_context(patch.object(module, "mail_enabled", return_value=False))
            stack.enter_context(patch.object(module, "pet_enabled", return_value=True))
            stack.enter_context(patch.object(module, "http_get_json", return_value=dict(
                ok=True, backend_pid=proc.pid, agents=[], default_conf_uid="fixture",
                paths={k:{"post":{}} for k in ("/translate", "/translate_debug", "/render_spoken")})))
        for field, result in (("inventory", {}), ("adoption", {"state":"aligned"}), ("hot_settings", {})):
            stack.enter_context(patch.object(control, field, side_effect=lambda *_, value=result, **kw: value.copy()))
        net = stack.enter_context(patch.object(subprocess, "check_output", wraps=subprocess.check_output))
        for phase in ("locked", "status"):
            costs = []
            net.reset_mock()
            for _ in range(10):
                start = time.perf_counter()
                if phase == "locked":
                    with life.lock:
                        health.reconcile(c)
                else:
                    assert all(control.observe(c)["checks"].values())
                costs.append((time.perf_counter()-start)*1000)
            print(phase, "n", len(costs), "netstat", net.call_count, "median_ms", round(statistics.median(costs), 3),
                  "max_ms", round(max(costs), 3), flush=True)


if __name__ == "__main__":
    run()
