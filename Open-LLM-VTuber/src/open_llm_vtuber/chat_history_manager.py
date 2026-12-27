import os
import re
import json
from .mcpp.privacy import safe_text
from . import history_transcript as transcript
from . import history_lifecycle as lifecycle
from functools import lru_cache, wraps
from pathlib import Path
import tempfile
import uuid
from datetime import datetime
from typing import Literal, List, TypedDict, Optional
from loguru import logger


class HistoryMessage(TypedDict):
    role: Literal["human", "ai"]
    timestamp: str
    content: str
    # Optional display information for the message
    name: Optional[str]
    avatar: Optional[str]


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def _compact_text(content: str, max_len: int = 80) -> str:
    if not isinstance(content, str):
        return ""
    compact = " ".join(content.replace("\r", " ").replace("\n", " ").split())
    compact = compact.strip(" \t\r\n\"'`")
    if len(compact) <= max_len:
        return compact
    return compact[: max_len - 1].rstrip(" ，、。,.!?！？；;:：") + "…"


def _derive_history_title(content: str) -> str:
    return _compact_text(content, max_len=28)


def _build_metadata(now_str: Optional[str] = None) -> dict:
    timestamp = now_str or _now_iso()
    return {
        "role": "metadata",
        "timestamp": timestamp,
        "created_at": timestamp,
        "updated_at": timestamp,
        "last_opened_at": timestamp,
        "last_message_at": "",
        "title": "",
        "summary_short": "",
        "last_preview": "",
        "auto_title": True,
        "message_count": 0,
    }


def _ensure_metadata_entry(history_data: list) -> dict:
    timestamp = _now_iso()
    if history_data and history_data[0].get("role") == "metadata":
        metadata = history_data[0]
    else:
        metadata = _build_metadata(timestamp)
        history_data.insert(0, metadata)

    metadata.setdefault("timestamp", timestamp)
    metadata.setdefault("created_at", metadata.get("timestamp", timestamp))
    metadata.setdefault("updated_at", metadata.get("created_at", timestamp))
    metadata.setdefault("last_opened_at", metadata.get("created_at", timestamp))
    metadata.setdefault("last_message_at", "")
    metadata.setdefault("title", "")
    metadata.setdefault("summary_short", "")
    metadata.setdefault("last_preview", "")
    metadata.setdefault("auto_title", True)
    metadata.setdefault("message_count", 0)
    return metadata


def _is_safe_filename(filename: str) -> bool:
    """Validate filename for safety and allowed characters"""
    if not filename or len(filename) > 255:
        return False

    # Allow alphanumeric, hyphen, underscore, and common unicode characters
    # Block any filesystem special characters, control characters, and path separators
    pattern = re.compile(r"^[\w\-_\u0020-\u007E\u00A0-\uFFFF]+$")
    return bool(pattern.match(filename))


def _sanitize_path_component(component: str) -> str:
    """Sanitize and validate a path component"""
    # Remove any path components, get just the basename
    sanitized = os.path.basename(component.strip())

    if sanitized != component.strip() or sanitized in {".",".."} or not _is_safe_filename(sanitized):
        raise ValueError(f"Invalid characters in path component: {component}")

    return sanitized


def _ensure_conf_dir(conf_uid: str) -> str:
    """Ensure the directory for a specific conf exists and return its path"""
    if not conf_uid:
        raise ValueError("conf_uid cannot be empty")

    safe_conf_uid = _sanitize_path_component(conf_uid)
    base_dir = os.path.join("chat_history", safe_conf_uid)
    os.makedirs(base_dir, exist_ok=True)
    return base_dir


def _get_safe_history_path(conf_uid: str, history_uid: str) -> str:
    """Get sanitized path for history file"""
    safe_conf_uid = _sanitize_path_component(conf_uid)
    safe_history_uid = _sanitize_path_component(history_uid)
    base_dir = os.path.join("chat_history", safe_conf_uid)
    full_path = os.path.normpath(os.path.join(base_dir, f"{safe_history_uid}.json"))
    if not full_path.startswith(base_dir):
        raise ValueError("Invalid path: Path traversal detected")
    return full_path


def _write_history(filepath, data):
    path = Path(filepath)
    fd, name = tempfile.mkstemp(prefix=".history-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            if (isinstance(data, list) and len(data) > 1 and isinstance(data[0], dict)
                    and data[0].get("role") == "metadata" and path.parent.parent.name == "chat_history"):
                stream.write(transcript.snapshot(data))
            else:
                stream.write(json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _indexed_change(operation):
    """Publish intent before changing the source. Reconciliation shares this lock."""
    @wraps(operation)
    def changed(conf_uid, history_uid, *args, **kwargs):
        if not conf_uid or not history_uid:
            return operation(conf_uid, history_uid, *args, **kwargs)
        path = Path(_get_safe_history_path(conf_uid, history_uid))
        path.parent.mkdir(parents=True, exist_ok=True)
        with lifecycle.locked(path):
            pending = path.parent / ".index-pending"
            pending.mkdir(exist_ok=True)
            (pending / path.name).touch()
            return operation(conf_uid, history_uid, *args, **kwargs)
    return changed


HISTORY_CATEGORIES = ("normal", "acceptance", "archived")


def history_category(metadata):
    value = metadata.get("history_category")
    if value in HISTORY_CATEGORIES:
        return value
    return "acceptance" if metadata.get("history_origin") == "acceptance" else "normal"


def is_acceptance(metadata):
    # Origin is sticky even across archive -> explicit restore to normal.
    return metadata.get("history_origin") == "acceptance" or history_category(metadata) == "acceptance"


def create_new_history(conf_uid: str, *, origin="normal") -> str:
    """Create a new history file with a unique ID and return the history_uid"""
    if not conf_uid:
        logger.warning("No conf_uid provided")
        return ""

    if origin not in ("normal", "acceptance"):
        raise ValueError("Invalid history origin")
    # Use uuid.uuid4().hex to generate a UUID without hyphens
    # New format: UUID_YYYY-MM-DD_HH-MM-SS
    history_uid = f"{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}_{uuid.uuid4().hex}"
    conf_dir = _ensure_conf_dir(conf_uid)  # conf_uid is sanitized here

    now_str = _now_iso()

    # Create history file with empty metadata
    try:
        filepath = os.path.join(conf_dir, f"{history_uid}.json")
        initial_data = [dict(_build_metadata(now_str), conversation_id=uuid.uuid4().hex)]
        if origin == "acceptance":
            initial_data[0].update(history_category=origin, history_origin=origin)
        _write_history(filepath, initial_data)
    except Exception as e:
        logger.error('Failed to create new history file; payload details omitted.')
        return ""

    logger.debug(f"Created new history file with empty metadata: {filepath}")
    return history_uid


@_indexed_change
def store_message(
    conf_uid: str,
    history_uid: str,
    role: Literal["human", "ai"],
    content: str,
    name: str | None = None,
    avatar: str | None = None,
    *,
    turn_id: str = "",
    completion: str = "",
    project_id: str = "",
    formation_rule: str | None = None,
    capture_live_source: bool = False,
    experience_refs: tuple[str, ...] | None = None,
    require_existing: bool = False,
):
    """Store a message in a specific history file

    Args:
        conf_uid: Configuration unique identifier
        history_uid: History unique identifier
        role: Message role ("human" or "ai")
        content: Message content
        name: Optional display name (default None)
        avatar: Optional avatar URL (default None)
    """
    if not conf_uid or not history_uid:
        if not conf_uid:
            logger.warning("Missing conf_uid")
        if not history_uid:
            logger.warning("Missing history_uid")
        return

    filepath = _get_safe_history_path(conf_uid, history_uid)
    logger.debug(f"Storing {role} message to {filepath}")

    path = Path(filepath)
    previous_stat = path.stat() if path.exists() else None
    if require_existing and previous_stat is None:
        raise FileNotFoundError("Selected conversation is no longer available")
    try:
        cursor, history_data = transcript.for_append(path, previous_stat, role, turn_id)
    except (ValueError, OSError, TypeError):
        raise ValueError("Unreadable history; preserving original file") from None

    original_content = content
    content = safe_text(content)
    if turn_id and (role, turn_id) in cursor.keys:
        for index in range(len(history_data)-1, -1, -1):
            prior = history_data[index]
            if prior.get("turn_id") != turn_id or prior.get("role") != role:
                continue
            if (prior.get("content"), prior.get("completion", ""), prior.get("project_id", "")) != (content, completion, project_id):
                raise ValueError("Conflicting History turn identity")
            previous = next((r.get("turn_id", "") for r in reversed(history_data[:index]) if r.get("role") == "human"), "")
            return {"previous_turn_id": previous, "observed_at": prior.get("timestamp", "")}
    previous = cursor.human.get("turn_id", "")
    metadata = _ensure_metadata_entry([dict(cursor.meta)] if cursor.meta else [])
    if not metadata.get("conversation_id"):
        metadata["conversation_id"] = uuid.uuid4().hex
    previous_title = metadata.get("title", "")

    now_str = _now_iso()
    new_item = {
        "message_id": uuid.uuid4().hex,
        "role": role,
        "timestamp": now_str,
        "content": content,
    }

    excluded = is_acceptance(metadata)
    if excluded:
        new_item["memory_excluded"] = True
        formation_rule = None
    if turn_id:
        new_item.update(turn_id=turn_id, completion=completion, project_id=project_id)
        if role == "human" and capture_live_source and not excluded:
            from . import personal_experience
            from .character_memory_manager import _contains_sensitive_data, infer_memory_delete_plan
            # Do not wait for a completed reply or the formation worker to suppress
            # an opted-out statement. An interrupted turn may never have either.
            if infer_memory_delete_plan(content).skip_write:
                new_item["memory_excluded"] = True
            elif original_content == content and not _contains_sensitive_data(content):
                try:
                    grant = personal_experience.capture_grant(conf_uid, project_id, now_str)
                except (OSError, ValueError, KeyError, TypeError):
                    logger.warning("Personal source configuration unavailable; preserving history")
                    grant = None
                if grant:
                    new_item["central_grant"] = grant
                    new_item["source_history_id"] = history_uid
        elif role == "ai" and not excluded:
            if experience_refs is not None:
                new_item["experience_refs"] = list(experience_refs)
            source = {}
            if previous == turn_id:
                source = cursor.human
            elif ("human", turn_id) in cursor.keys:
                rows = history_data or json.loads(path.read_bytes())
                source = next((r for r in reversed(rows)
                               if r.get("turn_id") == turn_id and r.get("role") == "human"), {})
            if source.get("memory_excluded"):
                new_item["memory_excluded"] = True
            grant = source.get("central_grant")
            if grant:
                new_item["central_grant"] = grant
                formation_rule = None

    # Add optional display information if provided
    if name is not None:
        new_item["name"] = name
    if avatar is not None:
        new_item["avatar"] = avatar

    metadata["updated_at"] = now_str
    metadata["last_message_at"] = now_str
    metadata["message_count"] = cursor.count + 1
    metadata["last_preview"] = _compact_text(content, max_len=88)

    first_human = cursor.first or (new_item if role == "human" else None)
    if first_human:
        if not metadata.get("title"):
            title = _derive_history_title(first_human.get("content", ""))
            if title:
                metadata["title"] = title
                metadata["auto_title"] = True
        if not metadata.get("summary_short"):
            metadata["summary_short"] = _compact_text(
                first_human.get("content", ""), max_len=72
            )

    created_intent = None
    if role == "human" and new_item.get("central_grant"):
        created_intent = personal_experience.stage(
            conf_uid, history_uid, turn_id, project_id, now_str, new_item["central_grant"], text=content
        )
    if role == "ai" and completion == "complete" and formation_rule is not None:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", turn_id):
            raise ValueError("Invalid formation turn identity")
        pending = Path(filepath).parent / ".formation-pending"
        pending.mkdir(exist_ok=True)
        marker = pending / (turn_id + ".json")
        job = {"history":history_uid, "turn":turn_id, "project_id":project_id, "policy_digest":formation_rule}
        if marker.exists():
            if json.loads(marker.read_bytes()) != job:
                raise ValueError("Conflicting formation operation")
        else:
            _write_history(marker, job)
            created_intent = marker
    try:
        cursor = transcript.publish(path, cursor, history_data, metadata, new_item, _write_history)
    except (OSError, ValueError, TypeError):
        # We still own the transcript lock. Only undo a new intent on a known
        # pre-replace failure. Never discard a prior retry or an uncertain commit.
        if created_intent is not None:
            try:
                path = Path(filepath)
                unchanged = (not path.exists() if previous_stat is None
                             else os.path.samestat(previous_stat, path.stat()))
                if unchanged and not transcript.journal(path).exists():
                    created_intent.unlink(missing_ok=True)
            except OSError:
                logger.warning("History publish failed; formation intent requires reconciliation")
        raise
    if role == "human" and new_item.get("central_grant"):
        personal_experience.notify_worker()
    try:
        from .conversation_history_index import _CONVERSATION_HISTORY_INDEX
        from .memory_episode import history_title
        _CONVERSATION_HISTORY_INDEX.record_append(
            conf_uid, history_uid, previous_stat, path, list(cursor.recent),
            history_title(first_human, metadata.get("title", "")),
            history_title(first_human, previous_title), start=cursor.count - len(cursor.recent), excluded=excluded or history_category(metadata) != "normal")
    except Exception as exc:
        logger.warning("History index append pending ({})", type(exc).__name__)
    logger.debug(f"Successfully stored {role} message")
    return {"previous_turn_id": previous, "observed_at": now_str}


def read_memory_source(root: Path, actor: str, history: str, turn: str):
    """Explicit management read of one referenced user statement, including renamed histories."""
    import sqlite3
    from contextlib import closing
    root=Path(root).resolve()
    if not (actor and history and turn):
        return None
    candidates=[history]
    directory = (root / _get_safe_history_path(actor, history)).parent
    lifecycle.recover(directory)
    from uuid import UUID
    try:
        identity = str(UUID(turn))
    except ValueError:
        identity = None
    if identity:
        location = directory / ".formation-receipts" / "locations" / (identity + ".json")
        if location.is_file():
            candidates.extend(json.loads(location.read_bytes())["histories"])
    db = root/"memories/conversation_history.sqlite3"
    if db.is_file():
        try:
            with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
                candidates.extend(row[0] for row in conn.execute(
                    "SELECT DISTINCT history_uid FROM conversation_messages WHERE conf_uid=? AND json_extract(message_json,'$.turn_id')=?",
                    (actor,turn)))
        except sqlite3.Error:
            pass  # The canonical original path is still independently readable.
    for uid in dict.fromkeys(candidates):
        path = root / _get_safe_history_path(actor,uid)
        if path.parent.is_dir():
            with lifecycle.locked(path):
                if not path.is_file():
                    continue
                current = transcript.recent(path, human_turn=turn)
                rows = transcript.recent(path, listing=True) if current else None
                if rows is None:
                    rows = json.loads(path.read_bytes())
                if rows and is_acceptance(rows[0]):
                    continue
                if current:
                    rows = [current]
            for row in rows:
                if row.get("role") in {"human","user"} and row.get("turn_id")==turn:
                    return {"history":uid,"observed_at":row.get("timestamp",""),"project_id":row.get("project_id",""),
                            "text":row.get("content",""), "central_grant":row.get("central_grant"),
                            "source_history_id":row.get("source_history_id") or history}
    return None


def _listing(path):
    with lifecycle.locked(path):
        return transcript.recent(path, listing=True) or json.loads(path.read_bytes())


def _history_info(history_uid, messages):
    metadata = _ensure_metadata_entry(messages)

    latest_message = next((m for m in reversed(messages) if m["role"] != "metadata"), None)
    first_human = next(
        (
            msg
            for msg in messages
            if msg.get("role") == "human"
            and isinstance(msg.get("content"), str)
        ),
        None,
    )
    seed = (first_human or latest_message or {}).get("content", "")
    title = str(metadata.get("title") or "").strip() or _derive_history_title(seed) or "新對話"
    summary_short = str(metadata.get("summary_short") or "").strip() or _compact_text(seed, max_len=72)

    last_preview = str(metadata.get("last_preview") or "").strip()
    if not last_preview and latest_message:
        last_preview = _compact_text(
            latest_message.get("content", ""), max_len=88
        )

    sort_ts = (
        str(metadata.get("updated_at") or "").strip()
        or (
            latest_message["timestamp"]
            if latest_message and latest_message.get("timestamp")
            else ""
        )
        or str(metadata.get("timestamp") or "").strip()
    )
    return {
        "uid": history_uid,
        "category": history_category(metadata),
        "title": title,
        "summary_short": summary_short,
        "last_preview": last_preview,
        "latest_message": latest_message,
        "timestamp": sort_ts or None,
        "created_at": metadata.get("created_at"),
        "updated_at": metadata.get("updated_at"),
        "last_opened_at": metadata.get("last_opened_at"),
        "is_empty": latest_message is None,
    }


@lru_cache(maxsize=512)
def _summary_at(path, stamp):
    """Caller holds lifecycle.locked. Retain display fields only, never the latest raw message."""
    messages = transcript.recent(path, listing=True) or json.loads(path.read_bytes())
    info = _history_info(path.stem, [row for row in messages if row["role"] in ("metadata", "human", "ai")])
    return {k: info[k] for k in ("uid", "category", "title", "summary_short", "last_preview", "timestamp")}


def get_metadata(conf_uid: str, history_uid: str) -> dict:
    """Get metadata from history file"""
    if not conf_uid or not history_uid:
        return {}

    filepath = _get_safe_history_path(conf_uid, history_uid)
    if not Path(filepath).parent.is_dir():
        return {}

    try:
        history_data = _listing(Path(filepath))
        if history_data and history_data[0]["role"] == "metadata":
            return history_data[0]
    except Exception as e:
        logger.error('Failed to get metadata; payload details omitted.')
    return {}


@_indexed_change
def classify_history(conf_uid, history_uid, previous, category):
    if previous not in HISTORY_CATEGORIES or category not in HISTORY_CATEGORIES or previous == category:
        raise ValueError("Invalid classification")
    path = Path(_get_safe_history_path(conf_uid, history_uid))
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise FileNotFoundError
    rows = json.loads(path.read_bytes())
    meta = _ensure_metadata_entry(rows)
    if history_category(meta) != previous:
        raise HistoryChanged
    if category == "acceptance" and not is_acceptance(meta):
        # A pre-existing formation operation must be reconciled by its owner.
        # Relabeling cannot revoke a grant already staged or delivered.
        pending = path.parent / ".formation-pending"
        if any(json.loads(marker.read_bytes()).get("history") == history_uid
               for marker in pending.glob("*.json")):
            raise HistoryChanged
    if is_acceptance(meta) or category == "acceptance":
        meta["history_origin"] = "acceptance"
    meta["history_category"] = category
    _write_history(path, rows)
    return category


@_indexed_change
def update_metadate(conf_uid: str, history_uid: str, metadata: dict) -> bool:
    """Set metadata in history file

    Updates existing metadata with new fields, preserving existing ones.
    If no metadata exists, creates new metadata entry.
    """
    if not conf_uid or not history_uid:
        return False

    filepath = _get_safe_history_path(conf_uid, history_uid)
    if not os.path.exists(filepath) or {"role", "history_category", "history_origin"}.intersection(metadata):
        return False

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            history_data = json.load(f)

        if history_data and history_data[0]["role"] == "metadata":
            # Update existing metadata while preserving other fields
            if "conversation_id" in metadata and metadata["conversation_id"] != history_data[0].get("conversation_id"):
                return False
            history_data[0].update(metadata)
        else:
            # Create new metadata with timestamp if none exists
            new_metadata = {
                "role": "metadata",
                "timestamp": datetime.now().isoformat(timespec="seconds"),
            }
            new_metadata.update(metadata)  # Add new fields
            history_data.insert(0, new_metadata)

        _write_history(filepath, history_data)

        logger.debug(f"Updated metadata for history {history_uid}")
        return True
    except Exception as e:
        logger.error('Failed to set metadata; payload details omitted.')
    return False


def touch_history_opened(conf_uid: str, history_uid: str) -> bool:
    return update_metadate(
        conf_uid,
        history_uid,
        {
            "last_opened_at": _now_iso(),
        },
    )


def get_history(conf_uid: str, history_uid: str, *, strict: bool = False) -> List[HistoryMessage]:
    """Read chat history for the given conf_uid and history_uid"""
    if not conf_uid or not history_uid:
        if not conf_uid:
            logger.warning("Missing conf_uid")
        if not history_uid:
            logger.warning("Missing history_uid")
        return []

    filepath = _get_safe_history_path(conf_uid, history_uid)
    try:
        return [msg for msg in transcript.read_rows(filepath) if msg["role"] != "metadata"]
    except lifecycle.MissingHistorySource:
        raise
    except Exception:
        if strict:
            raise
        return []


def get_history_timeline(conf_uid: str, history_uid: str, *, limit: int = 120, strict: bool = False) -> list[dict]:
    """Canonical transcript projection including runtime-owned tool/memory events."""
    from .chat_event_manager import read_history_events

    try:
        path = Path(_get_safe_history_path(conf_uid, history_uid))
        with lifecycle.locked(path):
            rows = transcript.recent(path, limit=limit) if limit is not None else None
            if rows is None:
                rows = [row for row in json.loads(path.read_bytes())
                        if row.get("role") not in {"metadata", "system"}]
            events = read_history_events(conf_uid, history_uid, limit=limit, strict=strict, locked=True)
    except lifecycle.MissingHistorySource:
        raise
    except (OSError, ValueError):
        if strict:
            raise
        return []
    return _timeline(rows, events, limit)


def _event_row(event):
    title = str(event.get("title") or event.get("type") or "事件")
    state = str(event.get("status") or "")
    summary = str(event.get("summary") or "")
    return {"role": "event", "timestamp": event.get("timestamp", ""),
            "content": f"{title} · {state}\n{summary}".strip(), "event": event}


def _timeline(rows, events, limit):
    rows.extend(_event_row(event) for event in events)
    rows.sort(key=transcript.order)
    return rows if limit is None else rows[-max(1, min(limit, 500)):]


def history_selection_payload(conf_uid, history_uid):
    """One recovered snapshot for clients requiring messages and unabridged events."""
    from .chat_event_manager import read_history_events
    try:
        path = Path(_get_safe_history_path(conf_uid, history_uid))
    except ValueError as exc:
        raise FileNotFoundError("history_not_found_for_profile") from exc
    if path.stem != history_uid or path.is_symlink() or not path.parent.is_dir():
        raise FileNotFoundError("history_not_found_for_profile")
    with lifecycle.locked(path):
        if not path.is_file() or path.name not in os.listdir(path.parent):
            raise FileNotFoundError("history_not_found_for_profile")
        raw = path.read_bytes()
        events = read_history_events(conf_uid, history_uid, limit=120, strict=True, locked=True)
    rows = json.loads(raw)
    if not isinstance(rows, list) or not all(isinstance(row, dict) and "role" in row for row in rows):
        raise ValueError("Invalid history source")
    messages = [row for row in rows if row["role"] not in {"metadata", "system"}]
    meta = rows[0] if rows and rows[0]["role"] == "metadata" else {}
    return dict(messages=messages, events=events, timeline=_timeline(messages.copy(), events, 120),
                timeline_limit=120, title=meta.get("title", ""))


def get_history_page(conf_uid: str, history_uid: str, *, page: int, revision: str, query: str):
    """Local, explicit access to older entries. Index 0 is the newest page."""
    from .conversation_history_index import _CONVERSATION_HISTORY_INDEX

    if type(page) is not int or page < -1 or not isinstance(revision, str) or not isinstance(query, str):
        raise ValueError("Invalid history page")
    return _CONVERSATION_HISTORY_INDEX.read_page(conf_uid, history_uid, page, revision, query)


def prepare_desktop_selection(conf_uid, history_uid, prepare_memory):
    """Load one coherent conversation for both the UI and the model.

    This runs outside the WS loop. A re-selection of the current conversation
    does not replace the running context or touch the transcript again.
    """
    from .chat_event_manager import read_history_events
    path = Path(_get_safe_history_path(conf_uid, history_uid))
    if not path.parent.is_dir() or path.is_symlink():
        raise FileNotFoundError("history_not_found_for_profile")
    with lifecycle.locked(path):
        if not path.is_file() or path.name not in os.listdir(path.parent):
            raise FileNotFoundError("history_not_found_for_profile")
        info = path.stat()
        raw = path.read_bytes()
        messages = json.loads(raw)
        if not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages):
            raise ValueError("Invalid history source")
        cursor = transcript.Cursor(path, info, raw, messages)
        events = read_history_events(conf_uid, history_uid, limit=120, strict=True, locked=True)
        if prepare_memory is None:
            visible = [row for _, _, row in cursor.visible[-120:]]
            return dict(timeline=_timeline(visible, events, 120), title=cursor.meta.get("title", "")), None
        metadata = _ensure_metadata_entry([dict(cursor.meta)] if cursor.meta else [])
        metadata["last_opened_at"] = _now_iso()
        pending = path.parent / ".index-pending"
        pending.mkdir(exist_ok=True)
        (pending / path.name).touch()
        current = transcript.publish(path, cursor, messages, metadata, None, _write_history)
        visible = [row for _, _, row in current.visible[-120:]]
        try:
            from .conversation_history_index import _CONVERSATION_HISTORY_INDEX
            _CONVERSATION_HISTORY_INDEX.record_touch(conf_uid, history_uid, info, path)
        except Exception as exc:
            logger.warning("History touch pending index reconciliation ({})", type(exc).__name__)

    memory = prepare_memory(messages, [e for e in events[-80:] if e.get("type") in {"omi_evidence", "tool_call"}])
    return dict(timeline=_timeline(visible, events, 120), title=metadata.get("title", "")), memory


def reconcile_deleted(actor, path):
    from .conversation_history_index import _CONVERSATION_HISTORY_INDEX
    _CONVERSATION_HISTORY_INDEX._refresh(actor, path, path.parent / ".index-pending" / path.name)
    # Central experience grants and receipts have an independent lifecycle.
    for marker in (path.parent / ".formation-pending").glob("*.json"):
        if not marker.is_symlink() and json.loads(marker.read_bytes()).get("history") == path.stem:
            marker.unlink(missing_ok=True)


class HistoryChanged(RuntimeError):
    """The prepared erasure no longer describes the recovered transcript."""


def delete_history_path(path: Path, *, expected_source=None) -> int:
    """Remove the paired transcript and events and invalidate derived recall under the same lock."""
    if not path.parent.is_dir():
        return 0
    with lifecycle.changing(path):
        if expected_source is not None and lifecycle._signature(path) != expected_source:
            raise HistoryChanged("History changed since preparation")
        return lifecycle.commit(path, None, _write_history)


def delete_history(conf_uid: str, history_uid: str, *, expected_source=None) -> bool:
    if not conf_uid or not history_uid:
        return False
    try:
        return bool(delete_history_path(Path(_get_safe_history_path(conf_uid,history_uid)),
                                        expected_source=expected_source))
    except (OSError,ValueError):
        logger.error("Failed to delete history; details omitted.")
        return False


def get_history_list(conf_uid: str, *, strict: bool = False, category="normal") -> List[dict]:
    """Get list of histories with their latest messages."""
    return _history_list(conf_uid, strict=strict, category=category)


def history_summaries(conf_uid, category, query, include):
    """The Web listing needs no raw last message or automatic resume key."""
    needle = query.casefold().strip()
    from .conversation_history_index import _CONVERSATION_HISTORY_INDEX
    for _ in range(3):
        stamps = {}
        try:
            rows = _history_list(conf_uid, strict=True, category=category, stamps=stamps, include=include)
            if not needle:
                return rows
            pending = {row["uid"]: stamps[row["uid"]] for row in rows
                       if not any(needle in row[k].casefold() for k in ("title", "summary_short", "last_preview"))}
            hits = _CONVERSATION_HISTORY_INDEX.match_bodies(conf_uid, pending, needle) if pending else set()
            # The batch may have raced a reclassification, append or erasure.
            # Never combine a stale list snapshot with a newer body.
            if any(json.dumps(transcript.stamp(Path(_get_safe_history_path(conf_uid, key)).stat())) != stamp
                   for key, stamp in stamps.items()):
                continue
            return [row for row in rows if row["uid"] not in pending or row["uid"] in hits]
        except (HistoryChanged, FileNotFoundError):
            continue
    raise HistoryChanged


def _history_time(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        # Legacy naive datetimes were written in the machine's local time.
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _resume_key(messages, uid):
    # Read persisted fields before _ensure_metadata_entry invents display defaults.
    meta = messages[0] if messages and messages[0].get("role") == "metadata" else {}
    opened = _history_time(meta.get("last_opened_at"))
    fallback = _history_time(meta.get("updated_at"))
    if fallback is None:
        for row in reversed(messages):
            fallback = _history_time(row.get("timestamp"))
            if fallback is not None:
                break
    if fallback is None:
        fallback = _history_time(meta.get("created_at"))
    if fallback is None:
        date, _, clock = uid.partition("_")
        fallback = _history_time(date + "T" + clock[:8].replace("-", ":"))
    return (opened is not None, opened if opened is not None else float("-inf"),
            fallback if fallback is not None else float("-inf"), uid)


def get_resume_history_uid(conf_uid: str) -> str:
    """Choose only for automatic resume. Keep the public list in update order."""
    keys = {}
    histories = _history_list(conf_uid, strict=False, resume_keys=keys)
    return max((row["uid"] for row in histories), key=keys.get, default="")


def _history_list(conf_uid: str, *, strict: bool, resume_keys=None, category="normal", stamps=None, include=None) -> List[dict]:
    if not conf_uid:
        return []

    histories = []
    conf_dir = _ensure_conf_dir(conf_uid)
    lifecycle.recover(conf_dir)
    try:
        for filename in os.listdir(conf_dir):
            if not filename.endswith(".json"):
                continue

            history_uid = filename[:-5]
            if include is not None and not include(history_uid):
                continue
            filepath = os.path.join(conf_dir, filename)

            try:
                path = Path(filepath)
                if path.is_symlink() or path.parent.is_symlink():
                    raise ValueError("History redirects")
                if stamps is not None:
                    with lifecycle.locked(path):
                        stamp = transcript.stamp(path.stat())
                        info = _summary_at(path.absolute(), stamp)
                        if category == "all" or info["category"] == category:
                            histories.append(info.copy())
                            stamps[history_uid] = json.dumps(stamp)
                    continue
                messages = _listing(path)
                if category != "all" and history_category(messages[0] if messages else {}) != category:
                    continue
                if resume_keys is not None:
                    resume_keys[history_uid] = _resume_key(messages, history_uid)
                history_info = _history_info(history_uid, messages)
                histories.append(history_info)
            except Exception as e:
                logger.error('Error reading history file; payload details omitted.')
                if strict:
                    raise
                continue

        histories.sort(
            key=lambda x: x["timestamp"] if x["timestamp"] else "", reverse=True
        )
        return histories

    except Exception as e:
        logger.error('Error listing histories; payload details omitted.')
        if strict:
            raise
        return []


@_indexed_change
def modify_latest_message(
    conf_uid: str,
    history_uid: str,
    role: Literal["human", "ai", "system"],
    new_content: str,
) -> bool:
    """Modify the latest message in a specific history file if it matches the given role"""
    if not conf_uid or not history_uid:
        logger.warning("Missing conf_uid or history_uid")
        return False

    filepath = _get_safe_history_path(conf_uid, history_uid)
    if not os.path.exists(filepath):
        logger.warning(f"History file not found: {filepath}")
        return False

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            history_data = json.load(f)

        if not history_data:
            logger.warning("History is empty")
            return False

        latest_message = history_data[-1]
        if latest_message["role"] != role:
            logger.warning(
                f"Latest message role ({latest_message['role']}) doesn't match requested role ({role})"
            )
            return False

        latest_message["content"] = safe_text(new_content)
        _write_history(filepath, history_data)

        logger.debug(f"Successfully modified latest {role} message")
        return True

    except Exception as e:
        logger.error('Failed to modify latest message; payload details omitted.')
        return False


def rename_history_file(
    conf_uid: str, old_history_uid: str, new_history_uid: str
) -> bool:
    """Rename a history file with a new history_uid"""
    if not conf_uid or not old_history_uid or not new_history_uid:
        logger.warning("Missing required parameters for rename")
        return False

    old_filepath = _get_safe_history_path(conf_uid, old_history_uid)
    new_filepath = _get_safe_history_path(conf_uid, new_history_uid)

    try:
        if Path(old_filepath).parent.is_dir():
            with lifecycle.changing(Path(old_filepath), Path(new_filepath)):
                directory = Path(old_filepath).parent
                new_events = Path(new_filepath).with_suffix(".events.jsonl")
                if not Path(old_filepath).is_file() or Path(new_filepath).exists() or new_events.exists():
                    return False
                if (directory / ".formation-pending" / "experience").is_dir():
                    # Preserve the location of selected turns even before the FTS projection runs.
                    # Keeping both names makes the reference valid on either side of the rename.
                    from uuid import UUID
                    locations = directory / ".formation-receipts" / "locations"
                    for row in json.loads(Path(old_filepath).read_bytes()):
                        if row.get("role") == "human" and row.get("central_grant"):
                            locations.mkdir(parents=True, exist_ok=True)
                            location = locations / (str(UUID(row["turn_id"])) + ".json")
                            _write_history(location, {"histories": [new_history_uid, old_history_uid]})
                lifecycle.commit(Path(old_filepath), Path(new_filepath), _write_history)
            logger.info(
                f"Renamed history file from {old_history_uid} to {new_history_uid}"
            )
            return True
    except Exception as e:
        logger.error('Failed to rename history file; payload details omitted.')
    return False


def get_latest_history_uid(conf_uid: str) -> str:
    histories = get_history_list(conf_uid)
    if not histories:
        return ""
    return str(histories[0].get("uid") or "")
