"""Crash-recoverable appends to the canonical, ordinary JSON History array.

Writers and repair hold store_lock(transcript). A small, fsynced intent is
published before touching the array. It names no destination path. Recovery
can only finish the same append against the same file and immutable body.
Readers optimistically take a stable snapshot or join the writer lock.
"""
from __future__ import annotations

from bisect import insort
from collections import deque
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import threading

from .character_memory_repository import store_lock


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _header(metadata, width=0):
    line = b"[\t" + _encode(metadata)
    if not width:
        # Allow title/preview edits to grow. This is alignment, not a content limit.
        width = max(2048, (len(line) * 2 + 2047) // 2048 * 2048)
    if len(line) >= width:
        return None
    return line.ljust(width - 1) + b"\n"


def snapshot(rows):
    return _header(rows[0]) + b"".join(b"," + _encode(row) + b"\n" for row in rows[1:]) + b"]"


def journal(path):
    return path.parent / ".append-pending" / path.name


def stamp(info):
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size


def order(row):
    try:
        timestamp = datetime.fromisoformat(str(row.get("timestamp") or "").replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        timestamp = 0.0
    # Array order resolves ties. Sorting equal times by role would move a
    # later question in front of the answer to an earlier question.
    return timestamp


class Cursor:
    """One active writer per character. Keep IDs and recent projections only."""

    def __init__(self, path, info, raw, rows):
        self.path = path.absolute()
        self.version = stamp(info) if info else ()
        self.meta = rows[0] if rows and rows[0].get("role") == "metadata" else {}
        self.width = raw.find(b"\n") + 1 if raw.startswith(b"[\t") else 0
        if not (self.width and self.meta and raw.endswith(b"\n]")
                and _header(self.meta, self.width) == raw[:self.width]):
            self.width = 0
        self.body = hashlib.sha256(raw[self.width:-1]) if self.width else None
        self.count = 0
        self.keys = set()
        self.first = None
        self.human = {}
        self.recent = deque(maxlen=4)  # episode_messages looks back three entries
        self.visible = []
        for row in rows:
            self.observe(row)

    def observe(self, row):
        role = row.get("role")
        if role == "metadata":
            return
        self.count += 1
        if row.get("turn_id"):
            self.keys.add((role, row["turn_id"]))
        if role == "human":
            self.human = row
            if self.first is None and isinstance(row.get("content"), str):
                self.first = row
        self.recent.append(row)
        if role != "system":
            # Windows can stamp multiple rows with the same time. Retain the
            # actual top entries in stable timestamp/source order, including edits.
            insort(self.visible, (order(row), self.count, row))
            if len(self.visible) > 500:  # Existing maximum timeline projection
                self.visible.pop(0)


_active: dict[Path, Cursor] = {}
_guard = threading.Lock()


def forget(path):
    path = path.absolute()
    with _guard:
        current = _active.get(path.parent)
        if current and current.path == path:
            del _active[path.parent]


def _current(path, info):
    path = path.absolute()
    current = _active.get(path.parent)
    if info and current and current.path == path and current.version == stamp(info):
        return current
    return None


def recent(path, *, listing=False, human_turn="", limit=500):
    """None requests a cold read. Never hand out mutable state from the writer."""
    info = path.stat()
    with _guard:
        current = _current(path, info)
        if not current or journal(path).exists():
            return None
        if human_turn:
            if current.human.get("turn_id") == human_turn:
                return deepcopy(current.human)
            return None
        if listing:
            return deepcopy([current.meta] + ([current.first] if current.first else []) + list(current.recent)[-1:])
        return deepcopy([row for _, _, row in current.visible[-max(1, limit):]])


def for_append(path, info, role, turn):
    """Caller holds the writer lock. Only a cold open or replay scans old rows."""
    with _guard:
        current = _current(path, info)
    if current and (not turn or (role, turn) not in current.keys):
        return current, None
    raw = path.read_bytes() if info else b"[]"
    rows = json.loads(raw)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Invalid History source; preserving original")
    return Cursor(path, info, raw, rows), rows


def _apply(stream, header, offset, addition):
    stream.seek(offset)
    stream.write(addition)
    stream.seek(0)
    stream.write(header)
    stream.flush()
    os.fsync(stream.fileno())


def publish(path, cursor, rows, metadata, row, atomic_write):
    """On legacy/empty documents or header growth, use atomic replacement once."""
    header = _header(metadata, cursor.width) if cursor.width else None
    if header is None or path.stat().st_nlink != 1:
        if rows is None:
            rows = json.loads(path.read_bytes())
        if rows and rows[0].get("role") == "metadata":
            rows[0] = metadata
        else:
            rows.insert(0, metadata)
        if row is not None:
            rows.append(row)
        atomic_write(path, rows)
        current = Cursor(path, path.stat(), path.read_bytes(), rows)
        with _guard:
            _active[current.path.parent] = current
        return current

    marker = journal(path)
    if path.is_symlink() or marker.parent.is_symlink():
        raise ValueError("History append path redirects")
    marker.parent.mkdir(exist_ok=True)
    offset = cursor.version[-1] - 1
    addition = b"," + _encode(row) + b"\n]" if row is not None else b"]"
    payload = dict(version=1, file=path.name, disk=cursor.version[0], inode=cursor.version[1],
                   offset=offset, width=cursor.width, body=cursor.body.hexdigest(),
                   before=cursor.meta, after=metadata, row=row)
    with path.open("r+b") as stream:
        if stamp(os.fstat(stream.fileno())) != cursor.version or marker.exists():
            raise ValueError("History source changed during append")
        atomic_write(marker, dict(payload=payload, digest=hashlib.sha256(_encode(payload)).hexdigest()))
        _apply(stream, header, offset, addition)
    marker.unlink()
    info = path.stat()
    with _guard:
        cursor.body.update(addition[:-1])
        cursor.version = stamp(info)
        cursor.meta = metadata
        if row is not None:
            cursor.observe(row)
        _active[cursor.path.parent] = cursor
    return cursor


def recover_locked(path):
    """Complete an interrupted, published append. Never recreate deleted files."""
    marker = journal(path)
    if not marker.exists():
        return False
    if path.is_symlink() or marker.is_symlink() or marker.parent.is_symlink():
        raise ValueError("History append path redirects")
    forget(path)
    try:
        record = json.loads(marker.read_bytes())
        job = record["payload"]
        if (hashlib.sha256(_encode(job)).hexdigest() != record["digest"]
                or job["version"] != 1 or job["file"] != path.name
                or job["before"]["role"] != "metadata" or job["after"]["role"] != "metadata"
                or (job["row"] is not None and not isinstance(job["row"], dict))):
            raise ValueError("Invalid History append intent")
        width, offset = job["width"], job["offset"]
        with path.open("r+b") as stream:
            info = os.fstat(stream.fileno())
            if ((info.st_dev, info.st_ino) != (job["disk"], job["inode"])
                    or info.st_nlink != 1 or not 0 < width <= offset < info.st_size):
                raise ValueError("History append target changed")
            before, header = _header(job["before"], width), _header(job["after"], width)
            addition = b"," + _encode(job["row"]) + b"\n]" if job["row"] is not None else b"]"
            # Only the header and closing bracket are mutable. Verify the
            # complete preceding message sequence, even after a partial write.
            actual = stream.read(width)
            body = hashlib.sha256(stream.read(offset - width)).hexdigest()
            tail = stream.read()
            if (not before or not header or body != job["body"]
                    or not all(b in (x, y) for b, x, y in zip(actual, before, header))
                    or (tail != b"]" and not addition.startswith(tail))):
                raise ValueError("History append source differs; retaining both for repair")
            _apply(stream, header, offset, addition)
        marker.unlink()
        return True
    except (IndexError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError("Invalid History append intent") from exc


def read_rows(path):
    path = Path(path)
    marker = journal(path)
    before = path.stat()
    if not marker.exists():
        raw = path.read_bytes()
        if stamp(before) == stamp(path.stat()) and not marker.exists():
            return json.loads(raw)
    with store_lock(path, wait=True):
        recover_locked(path)
        return json.loads(path.read_bytes())
