import os
from datetime import datetime
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from . import log_lifecycle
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


_FAILURES = dict(read=0, write=0, drain=0, excerpt=0)
_FAILURE_LOCK = threading.Lock()
_READ_CHUNK = 64 * 1024


def capture_failures():
    with _FAILURE_LOCK:
        return _FAILURES.copy()


def record_capture_failure(stage):
    with _FAILURE_LOCK:
        _FAILURES[stage] += 1
        first = _FAILURES[stage] == 1
    if first and sys.__stderr__:
        try:
            print(f"Launcher diagnostic capture failure ({stage})", file=sys.__stderr__)
        except Exception:
            pass


class ManagedProc:
    """One owned handle and its readers. Compatibility paths share the live sink."""
    def __init__(self, name, popen, out_path=None, err_path=None, combined_path=None, *, sink=None):
        self.name, self.popen = name, popen
        self._path = combined_path
        self._sink = sink
        self._readers = []
        if sink is not None:
            streams = [(popen.stdout, "STDOUT"), (popen.stderr, "STDERR")]
            self._lock = threading.Lock()
            self._remaining = sum(stream is not None for stream, _ in streams)
            for stream, prefix in streams:
                if stream is not None:
                    reader = threading.Thread(target=self._read, args=(stream, prefix),
                                              name=f"{name}-{prefix}", daemon=True)
                    reader.start()
                    self._readers.append(reader)

    @property
    def combined_path(self):
        if self._sink is None:
            return self._path
        return self._sink.current_path if self._sink.has_output else None

    out_path = err_path = combined_path

    @property
    def diagnostic_location(self):
        return str(self.combined_path or "no captured output")

    def _read(self, stream, prefix):
        try:
            _pump_stream(stream, self._sink, prefix)
        except Exception:
            record_capture_failure("read")
        finally:
            with self._lock:
                self._remaining -= 1
                if not self._remaining:
                    self._sink.close()

    def close(self):
        # A grandchild can inherit a pipe. Never close it under a blocked reader
        # or hold the launcher beyond the existing child shutdown budget.
        deadline = time.monotonic() + 4
        for reader in self._readers:
            reader.join(max(0, deadline - time.monotonic()))
            if reader.is_alive():
                record_capture_failure("drain")
                return False
        return True

    def stop(self):
        if self.popen and self.popen.poll() is None:
            taskkill_tree(self.popen.pid)
            self.popen.wait(timeout=4)
        self.close()


def _pump_stream(stream, sink, prefix):
    """Drain one pipe per reader. Redact whole records before batching a read.

    Never publish a partial credential or spool unredacted bytes to disk.
    Keep only the current unfinished line across reads, including through EOF.
    """
    pending = bytearray()

    def emit(batch):
        try:
            sink.write("".join(batch))
        except Exception:
            record_capture_failure("write")

    try:
        while True:
            chunk = stream.read1(_READ_CHUNK)
            if not isinstance(chunk, bytes):
                raise TypeError("expected binary diagnostic pipe")
            rows = chunk.split(b"\n")
            remainder = rows.pop() if chunk else b""
            if not rows:
                pending.extend(remainder)
                continue
            if pending:
                pending.extend(rows[0])
                rows[0] = pending
                pending = bytearray()
            pending.extend(remainder)
            batch, size = [], 0
            for raw in rows:
                line = diagnostic_line(strip_ansi_and_ctrl(raw.decode("utf8", "replace")))
                if not line:
                    continue
                record = f"[{datetime.now().astimezone().isoformat()}][{prefix}] {line}\n"
                length = len(record.encode("utf8")) + (os.name == "nt")
                if batch and size + length > log_lifecycle.LIMIT:
                    emit(batch)
                    batch, size = [], 0
                batch.append(record)
                size += length
            if batch:
                emit(batch)
            if not chunk:
                return
    finally:
        stream.close()


def spawn_diagnostic(name, cmd, path, root, *, merged=False, **kwargs):
    sink = log_lifecycle.Sink(path, root, dated=True)
    child = None
    try:
        child = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT if merged else subprocess.PIPE, **kwargs)
        return ManagedProc(name, child, sink=sink)
    except Exception:
        if child is not None:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=4)
        sink.close()
        raise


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
      - aggregate_daily=True  => logs_root/name/YYYY_M/DD
      - aggregate_daily=False => logs_root/name/YYYY_M/DD/run_id
    """
    log_dir = build_logs_dir(Path(logs_root), name, run_id=run_id, aggregate_daily=aggregate_daily)

    combined_path = log_dir / f"{name}.combined.log"
    env_final = _no_color_env(env or os.environ.copy())
    return spawn_diagnostic(
        name, cmd, combined_path, Path(logs_root),
        cwd=str(cwd),
        env=env_final,
        **windows_hidden_subprocess_kwargs(),
    )
