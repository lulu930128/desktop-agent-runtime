"""JSONL remains canonical. A published intent is replayed under the transcript lock."""
from hashlib import sha256
import json
import os
from collections import OrderedDict

_known = OrderedDict()


def stamp(path):
    info = path.stat()
    return (info.st_dev,info.st_ino,info.st_mtime_ns,info.st_size)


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


def identity(path):
    info = path.stat()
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
    with path.open("r+b") as stream:
        stream.seek(offset)
        tail = stream.read()
        if not data.startswith(tail):
            raise ValueError("unexpected event tail")
        stream.write(data[len(tail):])
        stream.flush()
        os.fsync(stream.fileno())
    marker.unlink()


def publish(owner, event, write):
    recover(owner)
    path = owner.with_suffix(".events.jsonl")
    if not path.exists():
        path.touch(exist_ok=False)
    key = identity(path)
    version = stamp(path)
    cached, seen = _known.pop(path.absolute(), (None,None))
    if cached != version:
        seen = validate(path)
    if event["id"] in seen:
        raise ValueError("duplicate event id")
    offset = version[-1]
    prefix = ""
    if offset:
        with path.open("rb") as stream:
            stream.seek(-1, os.SEEK_END)
            if stream.read(1)!=b"\n":
                prefix = "\n"
    data = prefix+json.dumps(event,ensure_ascii=False,separators=(",",":"))+"\n"
    write(intent(owner),dict(owner=identity(owner),file=key,offset=offset,
                              data=data,hash=sha256(data.encode()).hexdigest()))
    recover(owner)
    seen.add(event["id"])
    _known[path.absolute()] = stamp(path),seen
    if len(_known)>32:
        _known.popitem(last=False)
