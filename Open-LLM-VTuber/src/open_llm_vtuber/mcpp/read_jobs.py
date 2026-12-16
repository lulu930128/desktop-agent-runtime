"""Finish a deferred read on the same owner connection and original arguments."""
import asyncio
from dataclasses import replace
import json
import re
import time

from .tool_result import ToolResult

WEB = "kuro-web::fetch_content"
MEDIA = "media-parser::parse_media"


def _pending_data(identity, result):
    if not isinstance(result, ToolResult) or result.is_error or result.status != "succeeded":
        return None
    data = result.structured_content
    if not isinstance(data, dict) or data.get("ok") is not True:
        return None
    if identity == WEB:
        body = data.get("result")
        if not isinstance(body, str) or not body.lstrip().startswith("{"):
            return None
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            return None
    return data if isinstance(data, dict) else None


def pending_job(identity, result):
    data = _pending_data(identity, result)
    if not data or data.get("status") != "in_progress":
        return None
    job = data.get("job_id")
    if (data.get("complete") is not False or not isinstance(job, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", job)):
        raise ValueError("invalid_job_receipt")
    return job


async def finish_read(identity, result, original, schema, call):
    batch = identity == WEB and (original.get("urls") is not None or bool(original.get("batch_id")))
    key = "batch_id" if batch else "job_id"
    job = original.get(key) or None
    poll_args = {k: v for k, v in original.items() if not batch or k != "urls"}
    wait = original.get("wait_seconds") or schema.get("properties", {}).get("wait_seconds", {}).get("default")
    started = None
    while True:
        try:
            if batch:
                data = _pending_data(identity, result)
                if not data or data.get("complete") is not False:
                    return result
                poll = data.get("poll")
                observed = poll.get(key) if isinstance(poll, dict) else None
                if (not isinstance(observed, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", observed)
                        or data.get(key, observed) != observed):
                    raise ValueError("invalid_job_receipt")
            else:
                observed = pending_job(identity, result)
            if observed is None:
                return result
            if type(wait) not in (int, float) or not wait > 0:
                raise ValueError("invalid_job_wait")
            if job is not None and observed != job:
                raise ValueError("job_identity_changed")
        except ValueError as exc:
            return replace(result, status="failed", is_error=True, reason_code=str(exc))
        job = observed
        # The owner normally long-polls. Throttle an early pending response
        # while keeping both the sleep and the transport await cancellable.
        if started is not None:
            await asyncio.sleep(max(0, 0.5 - (time.monotonic() - started)))
        started = time.monotonic()
        result = await call({**poll_args, key: job, "wait_seconds": wait})
