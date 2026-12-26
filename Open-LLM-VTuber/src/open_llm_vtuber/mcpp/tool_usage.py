"""Process-lifetime counters for the authenticated workspace. Never store payloads."""
from collections import Counter
from contextvars import ContextVar
from threading import Lock
import time

from .tool_identity import canonical_id

since = time.time_ns() // 1_000_000
_lock = Lock()
_rows = {}
in_executor = ContextVar("in_tool_executor", default=False)


def category(code, stage):
    key = str(code or "").lower()
    if "timeout" in key or "timed_out" in key:
        return "timeout"
    if any(k in key for k in ("permission", "denied", "policy", "forbidden", "auth", "confirmation",
                              "disabled", "actor_mismatch", "not_allowed")):
        return "permission"
    if any(k in key for k in ("argument", "invalid_input", "invalid_param", "schema_invalid_input")):
        return "arguments"
    if any(k in key for k in ("offline", "connect", "transport", "discovery", "protocol", "session_closed")):
        return "connection"
    if stage == "validation":
        return "arguments"
    if stage in ("policy", "confirmation", "selection"):
        return "permission"
    if key in ("result_unknown", "unknown", "cancelled"):
        return "unknown"
    return "source" if stage == "owner" or key in ("tool_error", "output_schema_invalid") else "unknown"


def record(actor, tool, success, code="", stage=""):
    if not actor or not tool:
        return
    with _lock:
        row = _rows.setdefault((actor, tool), dict(success=0, failure=0, lastSuccess=None,
                                                  lastError=None, errors=Counter()))
        if success:
            row["success"] += 1
            row["lastSuccess"] = time.time_ns() // 1_000_000
        else:
            row["failure"] += 1
            row["lastError"] = category(code, stage)
            row["errors"][row["lastError"]] += 1


def identity(info):
    if info:
        name = getattr(info, "canonical_id", "")
        if isinstance(name, str) and "::" in name:
            return name
        server, wire = getattr(info, "related_server", ""), getattr(info, "wire_name", "")
        if isinstance(server, str) and isinstance(wire, str) and server and wire:
            return canonical_id(server, wire)


def project(result, actor):
    # Attach after discovery signature comparison. No references back to tool definitions.
    with _lock:
        rows = {tool: dict(row, errors=dict(row["errors"])) for (owner, tool), row in _rows.items()
                if owner == actor}
    for server in result["servers"]:
        for item in server["tools"]:
            item["usage"] = rows.get(item["name"], dict(success=0, failure=0, lastSuccess=None,
                                                       lastError=None, errors={}))
    return dict(result, usageSince=since, usage=[dict(tool=name, **rows[name]) for name in sorted(rows)])
