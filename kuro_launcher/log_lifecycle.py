"""Launcher log routing. Never retire open streams or evidence by age."""
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import threading
import time
from uuid import uuid4
from weakref import WeakSet

PRIMARY = Path("E:/data/desktop-agent-runtime/logs/launcher_logs")
LOCAL = Path(__file__).resolve().parents[1] / "launcher_logs"
SPOOL = LOCAL / "offline"
LOCK = threading.RLock()
LIMIT = 10_000_000
# Only live readers need notification when their file is renamed or backfilled.
_sinks = WeakSet()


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


def _relocate(old, new):
    with LOCK:
        for sink in _sinks:
            if sink.has_output and sink.current_path == old:
                sink.current_path = new


def open_log(path, root, mode, *, offline=False):
    def acquire(target):
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.resolve() != target.absolute():
            raise OSError("redirected log")
        if target.exists():
            info = target.stat()
            if info.st_nlink != 1:
                raise OSError("linked log")
            if info.st_size >= LIMIT or datetime.fromtimestamp(info.st_mtime).date() != datetime.now().date():
                if target.name.startswith("debug_") and target.suffix == ".log":
                    closed = target.with_suffix("." + str(time.time_ns()) + ".log")
                else:
                    closed = target.with_name(target.name + "." + uuid4().hex + ".closed")
                target.rename(closed)
                _relocate(target, closed)
        if mode == "ab":
            return target.open(mode)
        return target.open(mode, encoding="utf8", errors="replace")
    if offline:
        return acquire(fallback(path, root))
    try:
        return acquire(path)
    except OSError:
        return acquire(fallback(path,root))


@contextmanager
def append(path, root=None):
    with LOCK, open_log(path, root or primary(), "a") as stream:
        yield stream


class Sink:
    def __init__(self, path, root=None, *, dated=False):
        self.path = path
        self.root = root or primary()
        self.dated = dated
        self.current_path = self._target()
        self.has_output = False
        self.closed = False
        with LOCK:
            _sinks.add(self)

    def _target(self):
        if not self.dated:
            return self.path
        from .utils import build_logs_dir
        service, *parts = self.path.relative_to(self.root).parts
        if len(parts) >= 3 and re.fullmatch(r"\d{4}_\d{1,2}", parts[0]) and re.fullmatch(r"\d{2}", parts[1]):
            parts = parts[2:]
        return build_logs_dir(self.root, service, aggregate_daily=True, now=datetime.now()).joinpath(*parts)

    def write(self, value):
        with LOCK:
            if self.closed:
                raise ValueError("log sink closed")
            path = self._target()
            stream = open_log(path, self.root, "a")
            try:
                with stream:
                    written = stream.write(value)
            except OSError:
                # A drive that disappeared after open may fail on flush.
                if Path(stream.name) != path:
                    raise
                with open_log(path, self.root, "a", offline=True) as stream:
                    written = stream.write(value)
            self.current_path = Path(stream.name)
            self.has_output = self.has_output or written > 0
            return written

    def close(self):
        with LOCK:
            self.closed = True

    def flush(self):
        pass


def _digest(stream):
    digest = sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


def _checksum(path):
    if path.resolve() != path.absolute() or path.stat().st_nlink != 1:
        raise ValueError("redirected log")
    with path.open("rb") as stream:
        return _digest(stream)


def verified_copy(source, target, expected, *, operation=None):
    """Caller holds the closed source. Distinct bytes never replace an archive."""
    if target.resolve() != target.absolute():
        raise ValueError("redirected log target")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and _checksum(target) != expected:
        target = target.with_name(target.name + "." + expected)
    if target.resolve() != target.absolute():
        raise ValueError("redirected archive")
    if not target.exists():
        part = target.with_name("." + (operation or uuid4().hex) + ".part")
        # Never overwrite or promote debris left by an interrupted copy.
        if part.exists():
            part = target.with_name("." + uuid4().hex + ".part")
        with part.open("xb") as f:
            shutil.copyfileobj(source, f)
            f.flush()
            os.fsync(f.fileno())
        if _checksum(part) != expected:
            raise ValueError("copy changed")
        part.rename(target)
    if _checksum(target) != expected:
        raise ValueError("archive conflict")
    return target


def closed_copy(path, target, expected, *, retire=False, operation=None, before_copy=None):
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
        if _digest(source) != expected:
            raise ValueError("source changed")
        source.seek(0)
        if before_copy:
            before_copy(os.fstat(fd))
        dest = verified_copy(source, target, expected, operation=operation)
        if retire:
            flag = ctypes.c_int(1)
            if not ctypes.windll.kernel32.SetFileInformationByHandle(
                    ctypes.c_void_p(msvcrt.get_osfhandle(fd)), 4, ctypes.byref(flag), 4):
                raise ctypes.WinError()
    if retire:
        with LOCK:
            if not path.exists():
                _relocate(path, dest)
    return dest


def _protected(p):
    # Cited by docs/agent-runs/kuro-shared-mcp-routing-20261031/Progress.md.
    return (p.name.startswith("debug_2026-10-31") or p.with_suffix(".hold").exists()
            or p.with_name(p.name[:16] + ".hold").exists())


def expired(root, now, *, gaps=None):
    for p in root.glob("debug_*.log"):
        try:
            if (re.fullmatch(r"debug_[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[.0-9_-]+)?\.log", p.name)
                    and not _protected(p) and p.is_file() and p.stat().st_mtime < now - 30*86400):
                yield p, _checksum(p)
        except (OSError, ValueError):
            if gaps is None:
                raise
            gaps.add(str(p))


def _journal(cfg):
    journal = getattr(cfg, "root", cfg.open_llm_dir) / "local_state/lifecycle/logs.jsonl"
    if (journal.resolve() != journal.absolute()
            or (journal.exists() and journal.stat().st_nlink != 1)):
        raise OSError("redirected operation journal")
    return journal


def _emit(cfg, row, state, destination):
    journal = _journal(cfg)
    journal.parent.mkdir(parents=True, exist_ok=True)
    with journal.open("ab+") as handle:
        if handle.tell():
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                handle.write(b"#interrupted\n")
        record = dict(row, state=state, destination=str(destination), at=time.time())
        handle.write((json.dumps(record) + "\n").encode())
        handle.flush()
        os.fsync(handle.fileno())


def _operation(source, version, digest):
    return sha256(repr((str(source), version.st_ino, version.st_mtime_ns, digest)).encode()).hexdigest()


def archive_one(cfg, source, target, digest, reason):
    """Plan under the exclusive handle so a busy, still growing log has no stale plan."""
    version = source.stat()
    operation = _operation(source, version, digest)
    row = dict(id=operation, source=str(source), reason=reason, sha256=digest, size=version.st_size)
    planned = False

    def plan(held):
        nonlocal planned
        if held.st_nlink != 1 or _operation(source, held, digest) != operation:
            raise ValueError("log identity changed")
        if reason == "expired_debug" and _protected(source):
            raise ValueError("log on hold")
        _emit(cfg, row, "planned", target)
        planned = True

    try:
        dest = closed_copy(source, target, digest, retire=True, operation=operation, before_copy=plan)
    except Exception:
        if planned:
            _emit(cfg, row, "unconfirmed", target)
        raise
    _emit(cfg, row, "verified", dest)


def receipt_row(line, *, metrics_only=False):
    """Validate journal measurements before either reconciliation or aggregation."""
    row = json.loads(line)
    if (not line.endswith(b"\n") or not isinstance(row, dict)
            or type(row.get("size")) is not int or row["size"] < 0
            or row.get("state") not in ("planned", "unconfirmed", "verified")):
        raise ValueError("invalid log receipt")
    if metrics_only and set(row) == {"state", "reason", "size"}:
        return row
    if (not all(isinstance(row[k], str) for k in
                ("id", "state", "source", "destination", "sha256", "reason"))
            or not all(re.fullmatch("[0-9a-f]{64}", row[k]) for k in ("id", "sha256"))):
        raise ValueError("invalid log identity")
    return row


def _outstanding(cfg):
    """Read old and new journal rows. Unknown records never grant permission to retire."""
    journal = _journal(cfg)
    pending = {}
    malformed = 0
    if journal.exists():
        with journal.open("rb") as stream:
            for line in stream:
                try:
                    row = receipt_row(line)
                    if row["state"] == "verified":
                        pending.pop(row["id"], None)
                    else:
                        pending[row["id"]] = row
                except (ValueError, KeyError, TypeError):
                    malformed += 1
    return pending.values(), malformed


def _target(cfg, source, reason, digest):
    root = cfg.logs_dir
    if reason == "backfill":
        return root / "offline" / source.relative_to(spool(root))
    if reason == "expired_debug" and source.parent in (cfg.open_llm_dir / "logs", root / "debug"):
        return root / "recovery" / digest / source.name
    raise ValueError("unknown log origin")


def _recover(cfg, row):
    """Only attest an interrupted retirement when the exact archive can be read back."""
    source = Path(row["source"])
    digest = row["sha256"]
    target = _target(cfg, source, row["reason"], digest)
    if (target != Path(row["destination"]) or ".." in source.parts
            or source.resolve() != source.absolute()):
        raise ValueError("operation path mismatch")
    try:
        version = source.stat()
    except FileNotFoundError:
        for dest in (target, target.with_name(target.name + "." + digest)):
            if dest.is_file() and dest.stat().st_size == row["size"] and _checksum(dest) == digest:
                _emit(cfg, row, "verified", dest)
                _relocate(source, dest)
                return True
        raise ValueError("missing archive evidence")
    if _operation(source, version, digest) != row["id"] or _checksum(source) != digest:
        raise ValueError("unconfirmed source changed")
    # The normal spool / expiry pass will re-check policy and resume with this id.
    return False


def _files(folder, gaps):
    """Skip junctions and symlinks, including nested directory redirects."""
    def failed(exc):
        gaps.add(exc.filename)

    if not folder.is_dir():
        return
    if folder.resolve() != folder.absolute():
        gaps.add(str(folder))
        return
    for parent, dirs, files in os.walk(folder, onerror=failed):
        for name in [*dirs, *files]:
            path = Path(parent) / name
            try:
                info = path.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise ValueError
                if stat.S_ISREG(info.st_mode):
                    yield path, info
            except (ValueError, OSError):
                gaps.add(str(path))
                if name in dirs:
                    dirs.remove(name)


def _retention(cfg, ready, gaps):
    """Candidate volume only. No inferred expiry for instance or recovery files."""
    groups = {}

    def count(category, info):
        group = groups.setdefault(category, dict(files=0, bytes=0))
        group["files"] += 1
        group["bytes"] += info.st_size

    with LOCK:
        active = {sink.current_path for sink in _sinks if sink.has_output and not sink.closed}
        ended = {sink.current_path for sink in _sinks if sink.has_output and sink.closed}
    root = cfg.logs_dir
    folders = [spool(root), cfg.open_llm_dir / "logs"]
    if ready:
        folders.append(root)
    for folder in folders:
        for path, info in _files(folder, gaps):
            service = path.relative_to(folder).parts[0]
            if path.suffix == ".part":
                group = "partial"
            elif folder == folders[0]:
                group = "spool"
            elif service == "recovery":
                group = "recovery"
            elif service == "offline":
                group = "backfilled"
            elif path.suffix == ".hold" or (path.name.startswith("debug_") and _protected(path)):
                group = "protected"
            elif path in active:
                group = "active"
            elif path.suffix == ".closed":
                group = "closed"
            elif service in ("core", "pet-electron") and re.fullmatch("[a-f0-9]{32}\\.log", path.name):
                group = "endedInstance" if path in ended else "instanceReview"
            elif path.name.startswith("debug_"):
                group = "debug"
            else:
                group = "other"
            count(group, info)
    journal = _journal(cfg)
    if journal.is_file():
        count("receipt", journal.stat())
    return groups


def maintain(cfg, *, apply=False):
    root = cfg.logs_dir
    local = spool(root)
    ready = online(root) if apply else root.is_dir()
    moved = retired = released = recovered = 0
    outstanding, malformed = _outstanding(cfg)
    pending, blocked, gaps = set(), set(), set()
    for row in outstanding:
        source = Path(row["source"])
        pending.add(source)
        if ready and apply:
            try:
                if _recover(cfg, row):
                    recovered += 1
                    pending.discard(source)
            except (OSError, ValueError):
                blocked.add(source)
    for p, _ in _files(local, gaps):
        if p.suffix == ".part":
            continue
        pending.add(p)
        if not ready or not apply or p in blocked:
            continue
        try:
            digest = _checksum(p)
            archive_one(cfg, p, _target(cfg, p, "backfill", digest), digest, "backfill")
            pending.discard(p)
            moved += 1
        except Exception:
            continue
    debug = [cfg.open_llm_dir / "logs"]
    if ready:
        debug.append(root / "debug")
    candidates = [(p, h) for folder in debug for p, h in expired(folder, time.time(), gaps=gaps)]
    for p, h in candidates:
        pending.add(p)
        if not ready or not apply or p in blocked:
            continue
        try:
            info = p.stat()
            if _protected(p) or info.st_mtime >= time.time() - 30*86400:
                continue
            archive_one(cfg, p, _target(cfg, p, "expired_debug", h), h, "expired_debug")
            retired += 1
            released += info.st_size
            pending.discard(p)
        except Exception:
            continue
    retention = _retention(cfg, ready, gaps)
    partial = retention.get("partial", {}).get("files", 0)
    remaining = len(pending | blocked) + len(gaps) + malformed + partial
    return dict(state="offline" if not ready else "pending" if remaining else "ready",
                drive=root.drive, override=bool(os.getenv("KURO_LAUNCHER_LOGS_DIR","").strip()),
                pending=remaining, copied=moved, retired=retired, retiredBytes=released,
                recovered=recovered, unconfirmed=len(blocked), partial=partial,
                journalErrors=malformed, gaps=len(gaps), retention=retention,
                expiredDebug=len(candidates), checked=int(time.time()))
