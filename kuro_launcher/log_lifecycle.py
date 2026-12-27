"""Launcher log routing. Never retire open streams or evidence by age."""
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import threading
import time
from uuid import uuid4

PRIMARY = Path("E:/data/desktop-agent-runtime/logs/launcher_logs")
LOCAL = Path(__file__).resolve().parents[1] / "launcher_logs"
SPOOL = LOCAL / "offline"
LOCK = threading.RLock()
LIMIT = 10_000_000


def online():
    try:
        import win32api
        return (win32api.GetVolumeInformation("E:/")[1] & 0xffffffff) == 3397388197 and PRIMARY.is_dir() and PRIMARY.resolve() == PRIMARY
    except Exception:
        return False


def route(path):
    if path.is_relative_to(SPOOL) and online():
        return PRIMARY / path.relative_to(SPOOL)
    if path.is_relative_to(PRIMARY) and not online():
        return SPOOL / path.relative_to(PRIMARY)
    return path


@contextmanager
def append(path):
    with LOCK:
        target = route(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            info = target.stat()
            if info.st_size >= LIMIT or datetime.fromtimestamp(info.st_mtime).date() != datetime.now().date():
                if target.name.startswith("debug_") and target.suffix == ".log":
                    target.rename(target.with_suffix("." + str(time.time_ns()) + ".log"))
                else:
                    target.rename(target.with_name(target.name + "." + uuid4().hex + ".closed"))
        with target.open("a", encoding="utf8", errors="replace") as stream:
            yield stream


class Sink:
    def __init__(self, path):
        self.path = path

    def write(self, value):
        with append(self.path) as file:
            return file.write(value)

    def flush(self):
        pass


def verified_copy(source, target, expected):
    """Caller holds the closed source. Distinct bytes never replace an archive."""
    if target.resolve() != target.absolute():
        raise ValueError("redirected log target")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and sha256(target.read_bytes()).hexdigest() != expected:
        target = target.with_name(target.name + "." + expected)
    if target.resolve() != target.absolute():
        raise ValueError("redirected archive")
    if not target.exists():
        part = target.with_name("." + uuid4().hex + ".part")
        with part.open("xb") as f:
            shutil.copyfileobj(source, f)
            f.flush()
            os.fsync(f.fileno())
        if sha256(part.read_bytes()).hexdigest() != expected:
            raise ValueError("copy changed")
        part.rename(target)
    if target.resolve() != target.absolute() or sha256(target.read_bytes()).hexdigest() != expected:
        raise ValueError("archive conflict")
    return target


def closed_copy(path, target, expected, *, retire=False):
    # Windows share mode zero excludes writers and readers. Delete by the
    # verified handle so a path swap cannot delete a replacement.
    import ctypes
    import win32file
    import msvcrt
    if path.resolve() != path.absolute() or path.stat().st_nlink != 1:
        raise ValueError("redirected log")
    handle = win32file.CreateFile(str(path), 0x80000000 | (0x10000 if retire else 0),
                                  0, None, 3, 0x00200000, None)
    fd = msvcrt.open_osfhandle(handle.Detach(), os.O_RDONLY | os.O_BINARY)
    with os.fdopen(fd, "rb") as source:
        if sha256(source.read()).hexdigest() != expected:
            raise ValueError("source changed")
        source.seek(0)
        dest = verified_copy(source, target, expected)
        if retire:
            flag = ctypes.c_int(1)
            if not ctypes.windll.kernel32.SetFileInformationByHandle(
                    ctypes.c_void_p(msvcrt.get_osfhandle(fd)), 4, ctypes.byref(flag), 4):
                raise ctypes.WinError()
        return dest


def expired(root, now):
    for p in root.glob("debug_*.log"):
        if (re.fullmatch(r"debug_[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[.0-9_-]+)?\.log", p.name)
                and p.resolve() == p.absolute() and p.is_file() and p.stat().st_nlink == 1
                and p.stat().st_mtime < now - 30*86400 and not p.with_suffix(".hold").exists()):
            yield p, sha256(p.read_bytes()).hexdigest()


def maintain(cfg):
    ready = online()
    pending = moved = 0
    if SPOOL.is_dir():
        for p in SPOOL.rglob("*"):
            if not p.is_file():
                continue
            if not ready or p.resolve() != p.absolute():
                pending += 1
                continue
            try:
                closed_copy(p, PRIMARY / "offline" / p.relative_to(SPOOL), sha256(p.read_bytes()).hexdigest(), retire=True)
                moved += 1
            except Exception:
                pending += 1
    roots = [cfg.open_llm_dir / "logs", cfg.logs_dir / "debug"]
    count = sum(1 for root in roots for _ in expired(root, time.time()))
    return dict(state="offline" if not ready else "pending" if pending else "ready",
                pending=pending, copied=moved, expiredDebug=count, checked=int(time.time()))
