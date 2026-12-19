from __future__ import annotations

import json
import os
import hashlib
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from loguru import logger


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


class MemorySnapshot(dict):
    """Read revision kept outside serialized user data."""
    disk_digest: str | None = None


@contextmanager
def store_lock(path: Path, *, wait: bool = False):
    """Process-safe byte lock. Fail fast by default, queue only explicit waiters."""
    lock_path = path.with_suffix(path.suffix + ".lock")
    with lock_path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            native = None
            if wait:
                # LK_LOCK polls once per second. A synchronous LockFileEx on
                # the same range wakes with the preceding writer's release.
                try:
                    import win32file
                    import win32con
                    import pywintypes
                except ImportError:
                    pass  # Stand-alone Python installs without the Qt dependencies
                else:
                    native = msvcrt.get_osfhandle(handle.fileno()), pywintypes.OVERLAPPED()
                    try:
                        win32file.LockFileEx(native[0], win32con.LOCKFILE_EXCLUSIVE_LOCK, 1, 0, native[1])
                    except pywintypes.error as exc:
                        raise OSError("Could not lock memory storage") from exc
            if native is None:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
                except OSError:
                    raise ValueError("Memory store is busy; reload before retrying.") from None
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except OSError:
                raise ValueError("Memory store is busy; reload before retrying.") from None
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                if native is not None:
                    win32file.UnlockFileEx(native[0], 1, 0, native[1])
                else:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


class SharedNamespace(str):
    """Created only by the scope resolver, never by a character name."""


def memory_namespaces(character_id: str, project_id: str = ""):
    namespaces = [character_id, SharedNamespace("shared/user")]
    if project_id:
        digest = hashlib.sha256(project_id.encode("utf-8")).hexdigest()
        namespaces.append(SharedNamespace("shared/project/" + digest))
    return namespaces


def scope_visible(namespace, level, owner, project_id, history_uid):
    """Match a canonical store and its declared owner before retrieval or display."""
    if namespace == "shared/user":
        return level == "global_user" and owner == "local-user"
    if str(namespace).startswith("shared/"):
        return bool(level == "project" and project_id and owner == project_id and
                    namespace == memory_namespaces("", project_id)[-1])
    if level == "project":
        # Older role stores used the character ID when the project was unknown.
        return bool(project_id and owner == project_id and owner != namespace)
    if level == "thread":
        return bool(history_uid and owner == history_uid)
    if level == "global_user":
        return owner == "local-user"
    return bool(namespace and level in ("character", "", None) and owner in (None, "", namespace))


def _instant(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid memory timestamp")
    # The original local store used wall-clock ISO strings without an offset.
    # Keep the recorded local date for inclusive as-of day comparisons.
    when = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    return when if when.tzinfo else when.astimezone()


@dataclass(frozen=True)
class MemoryVisibility:
    """One read boundary shared by the initial lookup and any linked facts."""

    project_id: str = ""
    history_uid: str = ""
    allowed_scope: str | None = None
    cutoff: str = ""
    historical: bool = False
    now: datetime = field(default_factory=lambda: datetime.now().astimezone())

    def namespaces(self, actor):
        # Older character stores may contain scoped facts. Only shared
        # namespaces are homogeneous and can be skipped as a whole.
        for namespace in memory_namespaces(actor, self.project_id):
            if isinstance(namespace, SharedNamespace) and self.allowed_scope is not None:
                if self.allowed_scope != ("global_user" if namespace == "shared/user" else "project"):
                    continue
            yield namespace

    def scope(self, namespace, level, owner):
        if self.allowed_scope is not None and self.allowed_scope != (level or "character"):
            return False
        return scope_visible(namespace, level, owner, self.project_id, self.history_uid)

    def time(self, valid_from, created_at, valid_to):
        try:
            start = _instant(created_at if valid_from in (None, "") else valid_from)
            end = _instant(valid_to)
            if self.cutoff:
                day = date.fromisoformat(self.cutoff)
                return start is not None and start.date() <= day and (end is None or day < end.date())
            # A pre-existing, undated manual fact can still appear in an
            # unbounded read. A dated fact must have become effective.
            return ((start is None or start <= self.now)
                    and (self.historical or end is None or self.now < end))
        except (ValueError, OverflowError, OSError, TypeError):
            return False

    def visible(self, namespace, entry):
        return self.scope(namespace, entry.get("scope_level"), entry.get("scope_id")) and self.time(
            entry.get("valid_from"), entry.get("created_at"), entry.get("valid_to"))


class CharacterMemoryRepository:
    """Filesystem-backed store for character long-term memories.

    The repository owns path safety, default store shape, and atomic JSON writes.
    Higher layers should treat the returned dict as the canonical persistence
    format until a database-backed repository replaces this implementation.
    """

    def __init__(self, root_env_var: str = "KURO_MEMORY_ROOT", *, root: Path | None = None) -> None:
        self._root_env_var = root_env_var
        self._root = root

    def root(self) -> Path:
        if self._root is not None:
            return self._root
        root = os.getenv(self._root_env_var, "").strip()
        return Path(root) if root else Path("memories")

    def safe_path_component(self, value: str) -> str:
        safe = os.path.basename((value or "").strip())
        if not safe or safe != value.strip() or safe in {".", ".."}:
            raise ValueError("Invalid memory path component.")
        if any(ch in safe for ch in '<>:"/\\|?*') or any(ord(ch) < 32 for ch in safe):
            raise ValueError(f"Invalid characters in memory path component: {value}")
        return safe

    def store_path(self, conf_uid: str) -> Path:
        if isinstance(conf_uid, SharedNamespace):
            return self.root().joinpath(*conf_uid.split("/"), "long_term.json")
        safe_conf_uid = self.safe_path_component(conf_uid)
        return self.root() / "characters" / safe_conf_uid / "long_term.json"

    def empty_store(self, conf_uid: str) -> dict[str, Any]:
        now = _now_iso()
        return MemorySnapshot({
            "version": 1,
            "scope": "character",
            "conf_uid": conf_uid,
            "created_at": now,
            "updated_at": now,
            "entries": [],
        })

    @staticmethod
    def _validate_snapshot(conf_uid: str, data: dict[str, Any]) -> None:
        if type(data.get("version")) is not int or data["version"] != 1:
            raise ValueError("Unsupported memory store version.")
        if data.get("conf_uid") != conf_uid:
            raise ValueError("Memory store namespace mismatch.")
        if not isinstance(data.get("entries"), list) or not all(isinstance(e, dict) for e in data["entries"]):
            raise ValueError("Invalid memory entries; refusing an empty replacement.")

    def load(self, conf_uid: str) -> dict[str, Any]:
        path = self.store_path(conf_uid)
        if not path.exists():
            return self.empty_store(conf_uid)

        try:
            raw = path.read_bytes()
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            logger.error("Failed to load character memory store; raw error omitted.")
            raise ValueError("Memory store could not be read; refusing an empty replacement.") from None

        if not isinstance(data, dict):
            raise ValueError("Invalid memory store; refusing an empty replacement.")

        data.setdefault("version", 1)
        data.setdefault("scope", "character")
        data.setdefault("conf_uid", conf_uid)
        data.setdefault("created_at", _now_iso())
        data.setdefault("updated_at", data.get("created_at") or _now_iso())
        self._validate_snapshot(conf_uid, data)
        snapshot = MemorySnapshot(data)
        snapshot.disk_digest = hashlib.sha256(raw).hexdigest()
        return snapshot

    def save(self, conf_uid: str, data: dict[str, Any]) -> None:
        self._validate_snapshot(conf_uid, data)
        path = self.store_path(conf_uid)
        path.parent.mkdir(parents=True, exist_ok=True)
        with store_lock(path):
            current = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
            if current != getattr(data, "disk_digest", None):
                raise ValueError("Memory changed since read; reload before saving.")
            data["updated_at"] = _now_iso()
            payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
            fd, temporary = tempfile.mkstemp(prefix=".memory-", dir=path.parent)
            try:
                with os.fdopen(fd, "wb") as out:
                    out.write(payload)
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(temporary, path)
                if isinstance(data, MemorySnapshot):
                    data.disk_digest = hashlib.sha256(payload).hexdigest()
            finally:
                Path(temporary).unlink(missing_ok=True)
