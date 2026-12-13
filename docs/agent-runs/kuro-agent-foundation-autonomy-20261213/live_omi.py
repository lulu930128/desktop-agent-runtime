"""Opt-in, real read through the installed MCP and a disposable Launcher Core host."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
from time import monotonic, sleep
from types import SimpleNamespace

import httpx

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "Open-LLM-VTuber/src"), str(ROOT / "Open-LLM-VTuber")]
from kuro_launcher.core_runtime import CoreRuntime
from kuro_launcher.qt_controller import QtLauncherController


@contextmanager
def host(directory):
    with socket.socket() as available:
        available.bind(("127.0.0.1", 0))
        port = available.getsockname()[1]
    token = secrets.token_hex(32)
    instance = "omi-test-" + secrets.token_hex(10)
    args = [sys.executable, "-B", "-X", "utf8", str(ROOT / "kuro_core_service.py"),
            "--db", str(directory / "work.sqlite3"), "--instance", instance,
            "--port", str(port), "--timezone", "Asia/Taipei"]
    env = {k: v for k, v in os.environ.items() if not k.startswith("KURO_") or k == "KURO_TOOL_POLICY_PATH"}
    env["KURO_CORE_TOKEN"] = token
    proc = subprocess.Popen(args, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False,
                      headers={"Authorization": f"Bearer {token}"}) as client:
        verified = False
        try:
            started = monotonic()
            while monotonic() - started < 15 and proc.poll() is None:
                try:
                    status = client.get("/status").raise_for_status().json()
                except httpx.ConnectError:
                    sleep(.1)
                    continue
                assert status["instanceId"] == instance and status["pid"] == proc.pid
                from kuro_launcher.runtime_revision import inventory
                assert status["bootInputs"] == inventory(ROOT, ("core",))
                verified = True
                break
            assert verified
            controller = QtLauncherController.__new__(QtLauncherController)
            controller.core_runtime = CoreRuntime(SimpleNamespace(core_enabled=True, core_port=port), lambda _: None)
            controller.core_runtime.token = token
            yield controller, client
        finally:
            try:
                if verified and proc.poll() is None:
                    client.post("/shutdown", json={}).raise_for_status()
                    assert proc.wait(20) == 0
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(8)


def await_source(controller, client, restored):
    started = monotonic()
    times = []
    while monotonic() - started < 150:
        before = monotonic()
        today = controller.read_today()
        times.append(monotonic() - before)
        row = next(r for r in today["sourceOverview"] if r["sourceId"] == "omi")
        view = client.get("/v1/integrations/omi").raise_for_status().json()
        d = view["details"]
        if d.get("lastResultAt") and not d["inProgress"] and view["availability"] == row["availability"]:
            print(json.dumps(dict(
                restored=restored, seconds=round(monotonic()-started, 3), todayReads=len(times),
                todayMaxMs=round(max(times)*1000, 2), used=d["queriesUsedToday"],
                availability=view["availability"], freshness=view["freshness"],
                observedAt=view["observedAt"], evidenceCount=row["evidenceCount"],
                noRefresh=d.get("noRefreshVerified"), counts="breadth" in d, limits=view["limitations"],
                contract=d.get("contract"), tool=d.get("tool"), reason=d["reason"],
            )), flush=True)
            assert d["queriesUsedToday"] == 1 and d["noRefreshVerified"]
            assert d["reason"] == "daily_budget_reached" and d["idempotencyVerified"]
            assert d["contract"] == "omi.decision.v4" and row["evidenceCount"] == 1
            assert view["evidence"][0]["actionKind"] == "none"
            assert row["observedAt"] == view["observedAt"] and row["freshness"] == view["freshness"]
            assert row["receivedAt"] == view["receivedAt"]
            assert restored == ("breadth" not in d)
            return d["operationId"], d["responseSha256"], d["executionId"]
        sleep(.25)
    raise TimeoutError("omi_read_failed")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--live", action="store_true", required=True)
    p.add_argument("--cancel", action="store_true")
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="omi-acceptance-") as temp:
        folder = Path(temp)
        with host(folder) as (qt, client):
            before = qt.read_assistant_settings()
            assert not before["settings"]["omi"]["enabled"]
            assert client.get("/v1/integrations/omi").json()["details"]["reason"] == "disabled"
            proposed = before["settings"]
            proposed["omi"].update(enabled=True, intervalMinutes=5, dailyQueryBudget=1)
            loaded = qt.update_assistant_settings(proposed, before["revision"])
            assert loaded["runtime"]["executionAvailable"]
            if args.cancel:
                start = monotonic()
                while not qt.read_assistant_settings()["runtime"]["omi"]["inProgress"]:
                    assert monotonic() - start < 8
                    sleep(.1)
                sleep(3)
                assert qt.read_assistant_settings()["runtime"]["omi"]["inProgress"]
                stopped = monotonic()
            else:
                proof = await_source(qt, client, False)
        if args.cancel:
            print("cancel_stop_seconds", round(monotonic() - stopped, 3), flush=True)
        with host(folder) as (qt, client):
            if not args.cancel:
                assert proof == await_source(qt, client, True)
            else:
                start = monotonic()
                while True:
                    state = client.get("/v1/integrations/omi").raise_for_status().json()
                    if state["details"].get("lastResultAt"):
                        break
                    assert monotonic() - start < 5
                    sleep(.1)
                print("cancel_restart", state["limitations"], state["details"]["queriesUsedToday"])
                assert state["details"]["queriesUsedToday"] == 1 and "cancelled" in state["limitations"]
            loaded = qt.read_assistant_settings()
            settings = loaded["settings"]
            settings["omi"]["enabled"] = False
            qt.update_assistant_settings(settings, loaded["revision"])
            assert not client.get("/v1/integrations/omi").json()["evidence"]
            print("same_receipt_after_restart_and_disabled_read_pass", flush=True)


if __name__ == "__main__":
    main()
