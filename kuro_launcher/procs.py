import os
from datetime import datetime
from .log_lifecycle import Sink
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, TextIO

from .diagnostics import diagnostic_line
from .utils import taskkill_tree, build_logs_dir, strip_ansi_and_ctrl, windows_hidden_subprocess_kwargs


def _no_color_env(base: Dict[str, str]) -> Dict[str, str]:
    """Best-effort to disable colored logs / rich progress bars."""
    env = dict(base)
    env.setdefault("NO_COLOR", "1")
    env.setdefault("TERM", "dumb")
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("LOGURU_COLORIZE", "0")
    env.setdefault("RICH_DISABLE", "1")
    env.setdefault("CLICOLOR", "0")
    env.setdefault("FORCE_COLOR", "0")
    return env


@dataclass
class ManagedProc:
    name: str
    popen: subprocess.Popen
    out_path: Path
    err_path: Path
    combined_path: Path

    def stop(self):
        if self.popen and self.popen.poll() is None:
            taskkill_tree(self.popen.pid)
            self.popen.wait(timeout=4)


def _pump_stream(stream, out_f: TextIO, combined_f: TextIO, prefix: str):
    """Read lines from stream and write sanitized lines to out_f and combined_f."""
    try:
        for raw in iter(stream.readline, ""):
            if raw == "":
                break
            line = diagnostic_line(strip_ansi_and_ctrl(raw))
            if not line:
                continue
            try:
                if out_f is not None:
                    out_f.write(line)
                    out_f.flush()
            except Exception:
                pass
            try:
                combined_f.write(f"[{datetime.now().astimezone().isoformat()}][{prefix}] {line}")
                combined_f.flush()
            except Exception:
                import sys
                if sys.__stderr__:
                    print("Launcher diagnostic spool unavailable", file=sys.__stderr__)
    finally:
        try:
            stream.close()
        except Exception:
            pass


def spawn_process(
    name: str,
    cmd: List[str],
    cwd: Path,
    logs_root: Path,
    env: Optional[Dict[str, str]] = None,
    *,
    run_id: Optional[str] = None,
    aggregate_daily: bool = False,
) -> ManagedProc:
    """Spawn a child process and multiplex stdout/stderr into one diagnostic log.

    Logging dir:
      - aggregate_daily=True  => logs_root/name/YYYY/MM/DD
      - aggregate_daily=False => logs_root/name/YYYY/MM/DD/run_id (run_id required)
    """
    log_dir = build_logs_dir(Path(logs_root), name, run_id=run_id, aggregate_daily=aggregate_daily)

    combined_path = log_dir / f"{name}.combined.log"
    combined_f = Sink(combined_path, Path(logs_root))
    out_path = err_path = combined_path
    out_f = err_f = None

    env_final = _no_color_env(env or os.environ.copy())

    p = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env_final,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        universal_newlines=True,
        **windows_hidden_subprocess_kwargs(),
    )

    if p.stdout is not None:
        threading.Thread(target=_pump_stream, args=(p.stdout, out_f, combined_f, "STDOUT"), daemon=True).start()
    if p.stderr is not None:
        threading.Thread(target=_pump_stream, args=(p.stderr, err_f, combined_f, "STDERR"), daemon=True).start()

    return ManagedProc(name=name, popen=p, out_path=out_path, err_path=err_path, combined_path=combined_path)
