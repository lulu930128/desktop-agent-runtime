"""Launcher log routing. Never retire open streams or evidence by age."""
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import json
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


def primary():
    return Path(os.environ.get("KURO_LAUNCHER_LOGS_DIR","").strip() or PRIMARY).absolute()


def spool(root):
    return SPOOL / sha256(str(root).casefold().encode()).hexdigest()[:16]


def online(root):
    try:
        root.mkdir(parents=True, exist_ok=True)
        return root.resolve() == root
    except OSError:
        return False


def fallback(path, root):
    if not path.is_relative_to(root):
        raise OSError("outside log root")
    return spool(root) / path.relative_to(root)


def open_log(path, root, mode):
    def acquire(target):
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.resolve() != target.absolute():
            raise OSError("redirected log")
        if mode == "ab":
            return target.open(mode)
        if target.exists():
            info = target.stat()
            if info.st_size >= LIMIT or datetime.fromtimestamp(info.st_mtime).date() != datetime.now().date():
                if target.name.startswith("debug_") and target.suffix == ".log":
                    target.rename(target.with_suffix("." + str(time.time_ns()) + ".log"))
                else:
                    target.rename(target.with_name(target.name + "." + uuid4().hex + ".closed"))
        return target.open(mode, encoding="utf8", errors="replace")
    try:
        return acquire(path)
    except OSError:
        return acquire(fallback(path,root))


@contextmanager
def append(path, root=None):
    with LOCK, open_log(path, root or primary(), "a") as stream:
        yield stream


class Sink:
    def __init__(self, path, root=None):
        self.path = path
        self.root = root or primary()

    def write(self, value):
        try:
            with append(self.path,self.root) as file:
                return file.write(value)
        except OSError:
            with LOCK:
                target = fallback(self.path,self.root)
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("a",encoding="utf8",errors="replace") as file:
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
        # Cited by docs/agent-runs/kuro-shared-mcp-routing-20261031/Progress.md.
        if p.name == "debug_2026-10-31.log":
            continue
        if (re.fullmatch(r"debug_[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[.0-9_-]+)?\.log", p.name)
                and p.resolve() == p.absolute() and p.is_file() and p.stat().st_nlink == 1
                and p.stat().st_mtime < now - 30*86400 and not p.with_suffix(".hold").exists()):
            yield p, sha256(p.read_bytes()).hexdigest()


def archive_one(cfg, source, target, digest, reason):
    """The receipt precedes retirement. An incomplete line never authorizes a replay."""
    folder = getattr(cfg,"root",cfg.open_llm_dir) / "local_state/lifecycle"
    folder.mkdir(parents=True,exist_ok=True)
    if folder.resolve()!=folder.absolute():
        raise OSError("redirected operation journal")
    journal = folder/"logs.jsonl"
    if journal.resolve()!=journal.absolute():
        raise OSError("redirected operation journal")
    version=source.stat()
    operation=sha256(repr((str(source),version.st_ino,version.st_mtime_ns,digest)).encode()).hexdigest()
    with journal.open("a",encoding="utf8") as handle:
        def emit(state, destination):
            handle.write(json.dumps(dict(id=operation,state=state,source=str(source),destination=str(destination),
                          reason=reason,sha256=digest,size=version.st_size,at=time.time()))+"\n")
            handle.flush()
            os.fsync(handle.fileno())
        emit("planned",target)
        try:
            dest=closed_copy(source,target,digest,retire=True)
        except Exception:
            emit("unconfirmed",target)
            raise
        emit("verified",dest)


def maintain(cfg, *, apply=False):
    root = cfg.logs_dir
    local = spool(root)
    ready = online(root) if apply else root.is_dir()
    pending = moved = retired = released = 0
    if local.is_dir():
        for p in local.rglob("*"):
            if not p.is_file():
                continue
            if not ready or p.resolve() != p.absolute() or not apply:
                pending += 1
                continue
            try:
                archive_one(cfg,p, root / "offline" / p.relative_to(local), sha256(p.read_bytes()).hexdigest(), "backfill")
                moved += 1
            except Exception:
                pending += 1
    candidates = [(p,h) for folder in (cfg.open_llm_dir/"logs",root/"debug")
                  for p,h in expired(folder,time.time())]
    if apply and ready:
        for p,h in candidates:
            try:
                size = p.stat().st_size
                if p.with_suffix(".hold").exists() or p.stat().st_mtime >= time.time()-30*86400:
                    continue
                archive_one(cfg,p,root/"recovery"/h/p.name,h,"expired_debug")
                retired += 1
                released += size
            except Exception:
                continue
    pending += len(candidates)-retired
    return dict(state="offline" if not ready else "pending" if pending else "ready",
                drive=root.drive, override=bool(os.getenv("KURO_LAUNCHER_LOGS_DIR","").strip()),
                pending=pending, copied=moved, retired=retired, retiredBytes=released,
                expiredDebug=len(candidates), checked=int(time.time()))
