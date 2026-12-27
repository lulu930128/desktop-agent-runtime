"""JSONL remains canonical. A published intent is replayed under the transcript lock."""
from hashlib import sha256
import json
import os
from collections import OrderedDict

_known = OrderedDict()


def _version(info):
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size


def stamp(path):
    return _version(path.stat())


def lines(stream, limit):
    if limit is None:
        return list(stream)
    # Read backwards in chunks. Split only on LF, even inside UTF-8.
    position = stream.seek(0,os.SEEK_END)
    chunks = []
    remaining = max(1,limit)
    while position and remaining >= 0:
        length = min(65536,position)
        position -= length
        stream.seek(position)
        chunk = stream.read(length)
        chunks.append(chunk)
        remaining -= chunk.count(b"\n")
    return b"".join(reversed(chunks)).rstrip(b"\n").split(b"\n")[-max(1,limit):]



def intent(owner):
    return owner.with_suffix(".events.pending")


def identity(path, info=None):
    info = info or path.stat()
    if path.is_symlink() or info.st_nlink != 1:
        raise ValueError("redirected event source")
    return [info.st_dev, info.st_ino]


def validate(path):
    seen = set()
    with path.open("rb") as stream:
        for raw in stream:
            if not raw.strip():
                continue
            row = json.loads(raw)
            if not isinstance(row,dict) or (row.get("id") and row["id"] in seen):
                raise ValueError("invalid or duplicate event")
            if row.get("id"):
                seen.add(row["id"])
    return seen


def _finish(stream, offset, data):
    """Both cold replay and a live commit require the same exact tail and fence."""
    size = stream.seek(0, os.SEEK_END)
    if size != offset and (not stream.readable() or not offset <= size <= offset + len(data)):
        raise ValueError("unexpected event length")
    tail = b""
    if size != offset:
        stream.seek(offset)
        tail = stream.read(len(data) + 1)
    if not data.startswith(tail):
        raise ValueError("unexpected event tail")
    stream.write(data[len(tail):])
    stream.flush()
    os.fsync(stream.fileno())


def recover(owner):
    marker = intent(owner)
    if not marker.exists():
        return
    identity(marker)
    record = json.loads(marker.read_bytes())
    path = owner.with_suffix(".events.jsonl")
    offset = record["offset"]
    data = record["data"].encode()
    if (identity(owner)!=record["owner"] or identity(path)!=record["file"]
            or not 0 <= offset <= path.stat().st_size <= offset+len(data)
            or sha256(data).hexdigest()!=record["hash"]):
        raise ValueError("event recovery conflict")
    if not data.endswith(b"\n") or not isinstance(json.loads(data), dict):
        raise ValueError("invalid event intent")
    with path.open("r+b") as stream:
        _finish(stream, offset, data)
    marker.unlink()


class PendingEvent(OSError):
    """The intent was published. Reconcile this ID, never send a new one."""


def publish(owner, event, write):
    """Caller holds the recovered History lock."""
    path = owner.with_suffix(".events.jsonl")
    try:
        info = path.stat()
    except FileNotFoundError:
        path.touch(exist_ok=False)
        info = path.stat()
    key = identity(path, info)
    version = _version(info)
    absolute = path.absolute()
    cached, seen = _known.pop(absolute, (None, None))
    if cached != version:
        seen = validate(path)
    if event["id"] in seen:
        raise ValueError("duplicate event id")
    offset = version[-1]
    marker = intent(owner)
    published = False
    try:
        prefix = ""
        # A matching local commit always ended in LF. Cold inputs can
        # include a valid legacy last record without a terminator.
        if offset and cached != version:
            with path.open("rb") as stream:
                stream.seek(-1, os.SEEK_END)
                if stream.read(1) != b"\n":
                    prefix = "\n"
        # Warm append needs no read access. Omit O_CREAT: a disappearing
        # source must fail, even between validation and opening the handle.
        flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "ab") as stream:
            if _version(os.fstat(stream.fileno())) != version:
                raise ValueError("unexpected event handle")
            line = prefix + json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
            data = line.encode()
            owner_key = identity(owner)
            write(marker, dict(owner=owner_key, file=key, offset=offset,
                               data=line, hash=sha256(data).hexdigest()))
            published = True
            if stamp(path) != version or identity(owner) != owner_key:
                raise ValueError("event source changed before append")
            _finish(stream, offset, data)
        final = stamp(path)
        if final[:2] != version[:2] or final[-1] != offset + len(data):
            raise ValueError("unexpected event publication")
        marker.unlink()
    except Exception as exc:
        if published or marker.exists():
            raise PendingEvent from exc
        raise
    seen.add(event["id"])
    _known[absolute] = final, seen
    if len(_known)>32:
        _known.popitem(last=False)
