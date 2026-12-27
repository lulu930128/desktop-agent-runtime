"""Windows RF2 comparison. Run in ProjectTestTemp with the Launcher Python."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

import win32process

from kuro_launcher import runtime_revision as revision
from kuro_launcher.qt_controller import QtLauncherController
from kuro_launcher.runtime_lifecycle import RuntimeLifecycle


BASE = "2bc45e571e2790745a66436193623dd5c8fb0a4e"


def baseline(name):
    path = f"{BASE}:kuro_launcher/{name}.py"
    source = subprocess.check_output(["git", "show", path])
    namespace = dict(__name__="kuro_launcher." + name, __package__="kuro_launcher")
    exec(compile(source, path, "exec"), namespace)
    return SimpleNamespace(**namespace)


def read_bytes():
    return win32process.GetProcessIoCounters(-1)["ReadTransferCount"]


def run():
    output = Path(os.environ["PROJECT_TEST_TEMP"])
    old = baseline("runtime_revision")
    previous = baseline("qt_controller").QtLauncherController
    rows = []
    fixture = output / "fixture"
    source = fixture / "kuro_launcher"
    source.mkdir(parents=True)
    for i in range(500):
        (source / f"{i}.py").write_bytes(b"x" * 32768)
    target = source / "0.py"
    # No provider calls, no maintenance writes. Measure entry to the health
    # path, not actual network RTT. Both variants receive identical files.
    with ThreadPoolExecutor(max_workers=2) as pool, patch("kuro_launcher.asset_inventory.capacity"):
        for mode in ("checkout", "changing"):
            root = Path.cwd() if mode == "checkout" else fixture
            life = RuntimeLifecycle(root, lambda _: None)
            c = QtLauncherController.__new__(QtLauncherController)
            c.cfg = SimpleNamespace(root=root, tts_mode="legacy")
            c.lifecycle = life
            c._next_log_check = float("inf")
            for i in range(8):
                if mode == "changing":
                    target.write_bytes(bytes([65 + i]) * 32768)
                pair = {}
                for variant in (("before", "after") if i % 2 == 0 else ("after", "before")):
                    metrics = {}
                    def scan(*args, **kwargs):
                        if variant == "before":
                            return old.inventory(root)
                        return current(*args, **kwargs, metrics=metrics)

                    current = revision.inventory
                    health = []
                    def probe():
                        health.append((time.perf_counter() - start) * 1000)
                        return True

                    c.reconcile_profile_effect = probe
                    with patch.object(revision, "inventory", scan):
                        read, cpu, start = read_bytes(), time.process_time(), time.perf_counter()
                        if variant == "before":
                            pool.submit(previous.reconcile_runtime, c).result()
                        else:
                            check = pool.submit(c.reconcile_runtime)
                            pool.submit(c.maintain_runtime).result()
                            check.result()
                        elapsed = (time.perf_counter() - start) * 1000
                        used = (time.process_time() - cpu) * 1000
                        transferred = read_bytes() - read
                    pair[variant] = life.disk_inputs
                    rows.append(dict(mode=mode, index=i, version=variant, elapsedMs=elapsed,
                                     cpuMs=used, readBytes=transferred, healthMs=health[0],
                                     metrics=metrics, inputs=life.disk_inputs))
                if pair["before"] != pair["after"] or None in pair["after"].values():
                    raise AssertionError("inventory mismatch or incomplete inputs")
                if mode == "changing" and i and rows[-1]["inputs"] == rows[-3]["inputs"]:
                    raise AssertionError("change not detected")
    result = dict(python=sys.version, cpu=platform.processor(), windows=platform.platform(),
                  baseline=BASE, rows=rows)
    (output / "revision.json").write_text(json.dumps(result), encoding="utf8")
    for mode in ("checkout", "changing"):
        for version in ("before", "after"):
            warm = [r for r in rows if r["index"] and r["version"] == version and r["mode"] == mode]
            print(mode, version, {k: round(statistics.median(r[k] for r in warm), 3)
                                  for k in ("elapsedMs", "cpuMs", "readBytes", "healthMs")})


if __name__ == "__main__":
    run()
