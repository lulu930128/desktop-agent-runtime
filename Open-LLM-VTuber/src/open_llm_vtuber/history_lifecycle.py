"""Pair the event file with its canonical transcript across a process exit.

The atomic rename/unlink of the transcript is the commit point. Recovery only
repairs the paired event file. It never unlinks or rewrites any transcript.
"""
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path

from .character_memory_repository import store_lock
from . import event_append, history_transcript
from .history_transcript import forget, stamp

PENDING = ".history-pair.pending"


def _file(directory, name):
    if (not isinstance(name, str) or not name.endswith(".json") or name != Path(name).name
            or any(c in name for c in "\\/:") or Path(name).is_reserved()):
        raise ValueError("Invalid paired history name")
    path = directory / name
    if path.is_symlink() or path.with_suffix(".events.jsonl").is_symlink():
        raise ValueError("Paired history path redirects")
    return path


def _signature(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular history file")
    return [*stamp(path.stat()), hashlib.sha256(path.read_bytes()).hexdigest()]


def _event_paths(source, target):
    original = source.with_suffix(".events.jsonl")
    other = target.with_suffix(".events.jsonl") if target else source.parent / ".history-pair.staged"
    return original, other


def _settle(marker, source, target, op):
    original, other = _event_paths(source, target)
    if source.exists():
        if _signature(source) != op["transcript"] or (target and target.exists()):
            raise ValueError("Paired history collision")
        if original.exists():
            if other.exists() or _signature(original) != op["events"]:
                raise ValueError("Paired events collision")
        elif _signature(other) == op["events"]:
            os.rename(other, original)
        else:
            raise ValueError("Unexpected paired events")
    elif target:
        if (original.exists() or _signature(target) != op["transcript"]
                or _signature(other) != op["events"]):
            raise ValueError("Unexpected rename destination")
    elif other.exists():
        if _signature(other) != op["events"] or original.exists():
            raise ValueError("Unexpected staged events")
        other.unlink()
    marker.unlink()


class MissingHistorySource(ValueError):
    """A published intent has lost its source. Never treat it as an empty chat."""


def recover_locked(path):
    """Caller already holds the transcript lock. Never acquire another lock here."""
    try:
        history_transcript.recover_locked(path)
        event_append.recover(path)
    except FileNotFoundError as exc:
        raise MissingHistorySource("History recovery source missing") from exc


@contextmanager
def locked(path, *, wait=True):
    """Join a paired operation before taking a consistent single-history snapshot."""
    while True:
        recover(path.parent)
        with store_lock(path, wait=wait):
            # A rename may have crashed while we waited. Release this lock
            # before going back for the directory lock.
            if (path.parent / PENDING).exists():
                continue
            recover_locked(path)
            yield
            return


@contextmanager
def _locked(source, target):
    paths = {source, target} if target else {source}
    with ExitStack() as locks:
        for path in sorted(paths):
            locks.enter_context(store_lock(path, wait=True))
            recover_locked(path)
            forget(path)
            pending = path.parent / ".index-pending"
            pending.mkdir(exist_ok=True)
            (pending / path.name).touch()
        yield


def _recover(marker):
    if not marker.exists():
        return
    if marker.is_symlink():
        raise ValueError("Redirected history operation")
    try:
        op = json.loads(marker.read_bytes())
        source = _file(marker.parent, op["source"])
        target = _file(marker.parent, op["target"]) if op["target"] is not None else None
        if op["version"] != 1 or source == target:
            raise ValueError("Invalid history operation")
        with _locked(source, target):
            _settle(marker, source, target, op)
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("Invalid history operation") from exc


def recover(directory):
    marker = Path(directory) / PENDING
    if marker.exists():
        with store_lock(marker, wait=True):
            _recover(marker)


@contextmanager
def changing(source, target=None):
    if source != _file(source.parent, source.name):
        raise ValueError("Invalid source")
    if target and (target != _file(source.parent, target.name) or target == source):
        raise ValueError("Invalid target")
    marker = source.parent / PENDING
    with store_lock(marker, wait=True):
        _recover(marker)
        with _locked(source, target):
            yield


def commit(source, target, write):
    """Caller has both path locks. An uncertain partial operation keeps the marker."""
    marker = source.parent / PENDING
    original, other = _event_paths(source, target)
    if other.exists() or other.is_symlink() or (target and target.exists()):
        raise FileExistsError("History destination occupied")
    if not source.is_file():
        return 0
    if not original.exists():
        if target:
            os.rename(source, target)
        else:
            source.unlink()
        return 1
    op = dict(version=1, source=source.name, target=target.name if target else None,
              transcript=_signature(source), events=_signature(original))
    write(marker, op)
    try:
        os.rename(original, other)
        if target:
            os.rename(source, target)
        else:
            source.unlink()
    finally:
        _settle(marker, source, target, op)
    return 2
