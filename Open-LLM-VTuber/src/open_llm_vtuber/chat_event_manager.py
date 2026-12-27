import asyncio
import json
from dataclasses import dataclass
from functools import partial
import os
import uuid
from . import event_append
from contextlib import nullcontext
from pathlib import Path
from . import history_lifecycle as lifecycle
from .mcpp.privacy import project
from datetime import datetime
from typing import Any, Literal

from loguru import logger

from .chat_history_manager import _get_safe_history_path


HistoryEventType = Literal[
    "tool_call",
    "omi_evidence",
    "model_usage",
    "memory_update",
    "memory_skipped",
    "memory_deferred",
    "conversation_interrupted",
]


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def _compact_text(value: Any, max_len: int = 360) -> str:
    value = project(value)
    if value is None:
        return ""
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False)
        except Exception:
            value = str(value)
    compact = " ".join(value.replace("\r", " ").replace("\n", " ").split())
    if len(compact) <= max_len:
        return compact
    return compact[: max_len - 1].rstrip(" ，、。,.!?！？；;:：") + "…"


def _event_path(conf_uid: str, history_uid: str) -> str:
    history_path = _get_safe_history_path(conf_uid, history_uid)
    root, _ = os.path.splitext(history_path)
    return f"{root}.events.jsonl"


def _prepare_event(
    *,
    event_type: HistoryEventType,
    status: str = "ok",
    title: str = "",
    summary: str = "",
    detail: Any = None,
    compact_detail: bool = True,
    detail_max_len: int = 1200,
) -> dict:
    event = {
        "id": uuid.uuid4().hex,
        "type": event_type,
        "status": _compact_text(status, max_len=40) or "ok",
        "title": _compact_text(title, max_len=80),
        "summary": _compact_text(summary, max_len=360),
        "timestamp": _now_iso(),
    }
    if detail is not None:
        if compact_detail:
            event["detail"] = _compact_text(detail, max_len=max(120, detail_max_len))
        else:
            event["detail"] = project(detail)

    return event


@dataclass(frozen=True)
class EventReceipt:
    event_id: str
    state: Literal["not_written", "pending", "committed"]


def _commit_event(conf_uid, history_uid, event):
    event_id = event["id"]
    if not conf_uid or not history_uid:
        return EventReceipt(event_id, "not_written")
    state = "not_written"
    try:
        transcript = Path(_get_safe_history_path(conf_uid, history_uid))
        if not transcript.parent.is_dir():
            return EventReceipt(event_id, state)
        with lifecycle.locked(transcript):
            if not transcript.is_file():
                return EventReceipt(event_id, state)
            from .chat_history_manager import _write_history
            event_append.publish(transcript, event, _write_history)
            state = "committed"
    except event_append.PendingEvent:
        state = "pending"
    except Exception as e:
        logger.warning("Failed to store history event ({})", type(e).__name__)
    return EventReceipt(event_id, state)


def store_history_event(*, conf_uid: str, history_uid: str, **fields) -> bool:
    """Synchronous consumer contract. Both entry points use the same writer."""
    return _commit_event(conf_uid, history_uid, _prepare_event(**fields)).state == "committed"


async def await_history_write(writer, *args, **kwargs):
    """Don't release the turn on cancellation while its worker can still publish."""
    future = asyncio.get_running_loop().run_in_executor(None, partial(writer, *args, **kwargs))
    cancelled = False
    while not future.done():
        try:
            await asyncio.shield(future)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    if cancelled:
        try:
            result = future.result()
            if isinstance(result, EventReceipt):
                logger.info("Cancelled turn event {} settled: {}", result.event_id, result.state)
        except Exception as exc:
            logger.warning("Cancelled turn history write failed ({})", type(exc).__name__)
        raise asyncio.CancelledError
    return future.result()


async def store_history_event_async(*, conf_uid, history_uid, notify=None, **fields):
    # Project to a detached, redacted value before yielding. Never pass a live
    # context, socket or database connection to the worker.
    event = _prepare_event(**fields)
    try:
        receipt = await await_history_write(_commit_event, conf_uid, history_uid, event)
    except RuntimeError:  # executor already shut down
        receipt = EventReceipt(event["id"], "not_written")
    if receipt.state != "committed":
        logger.warning("History event {}: {}", receipt.event_id, receipt.state)
        if notify is not None:
            try:
                await notify(json.dumps(dict(type="error", history_state=receipt.state,
                    event_id=receipt.event_id, message="事件保存待確認。" if receipt.state == "pending"
                    else "事件未寫入歷史。")))
            except Exception:
                logger.warning("History status delivery unavailable")
    return receipt


def read_history_events(
    conf_uid: str,
    history_uid: str,
    *,
    event_types: set[str] | None = None,
    limit: int | None = 80,
    strict: bool = False,
    locked: bool = False,
) -> list[dict[str, Any]]:
    if not conf_uid or not history_uid:
        return []

    try:
        path = _event_path(conf_uid, history_uid)
        owner = Path(_get_safe_history_path(conf_uid, history_uid))
        if not owner.parent.is_dir():
            return []
    except Exception:
        if strict:
            raise
        return []

    try:
        with nullcontext() if locked else lifecycle.locked(owner):
            if not os.path.exists(path):
                return []
            if not owner.is_file():
                raise ValueError("orphan event file")
            # U+2028 and U+0085 are legitimate in JSON text. Only LF separates records.
            with open(path,"rb") as f:
                lines = event_append.lines(f,limit)
    except lifecycle.MissingHistorySource:
        raise
    except Exception as e:
        logger.warning("Failed to read history events ({})", type(e).__name__)
        if strict:
            raise
        return []

    events: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line.decode("utf-8"))
        except Exception:
            if strict:
                raise
            continue
        if not isinstance(event, dict):
            if strict:
                raise ValueError("Invalid history event")
            continue
        event_type = str(event.get("type") or "")
        if event_types and event_type not in event_types:
            continue
        events.append(event)
    return events
