"""Run under ProjectTestTemp. Measure one muted, hidden Electron main process."""
import json
import os
from pathlib import Path
import subprocess
import time

import psutil


def main():
    root = Path(__file__).resolve().parents[1]
    temp = Path(os.environ["PROJECT_TEST_TEMP"]).resolve()
    if temp.parent != root / "temp":
        raise ValueError("isolated project temp required")
    cmd = [root / "pet-electron/node_modules/electron/dist/electron.exe", f"--user-data-dir={temp}",
           "--mute-audio", "--disable-background-networking", Path(__file__).with_name("pi_shell_electron.cjs").resolve()]
    ready = temp / "measuring"
    with subprocess.Popen(cmd, cwd=temp, env=dict(os.environ, PI_SHELL_IDLE="1"),
                          creationflags=subprocess.CREATE_NO_WINDOW) as child:
        while not ready.is_file() and child.poll() is None:
            time.sleep(.025)
        if not ready.is_file():
            raise RuntimeError("Electron did not start measurement")
        process = psutil.Process(child.pid)
        started = time.perf_counter()
        io = process.io_counters()
        cpu = process.cpu_times()
        time.sleep(5)
        after = process.io_counters()
        finish = process.cpu_times()
        elapsed = time.perf_counter() - started
        rss = process.memory_info().rss
        if child.wait(timeout=90):
            raise RuntimeError("native checks failed")
    report = json.loads((temp / "shell-native.json").read_bytes())
    report.update(seconds=elapsed, cpuMs=1000*(finish.user-cpu.user+finish.system-cpu.system),
                  endRss=rss, readBytes=after.read_bytes-io.read_bytes, writeBytes=after.write_bytes-io.write_bytes)
    print(json.dumps(report))
    (temp / "shell-idle.json").write_text(json.dumps(report))


if __name__ == "__main__":
    main()
