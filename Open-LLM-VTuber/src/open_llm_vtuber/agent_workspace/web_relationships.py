"""Read projections for the private owner. Never join by a name or a model guess."""
from datetime import datetime, timezone
import re

import httpx

from .. import personal_experience
from ..mcpp.privacy import safe_text
from .records import WorkError, expect

PAGE = 30
STATE_PAGE = 12
_STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(?:\.\d{1,6})?)?(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", re.ASCII)


def known_time(value):
    expect(isinstance(value, str) and _STAMP.fullmatch(value), "INVALID")
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (OverflowError, ValueError):
        raise WorkError("INVALID") from None
    expect(at <= datetime.now(timezone.utc), "INVALID")
    return at


def _text(value):
    return safe_text(value, limit=1600) if isinstance(value, str) and value else None


def _names(values):
    return list(dict.fromkeys(name for v in values if (name := _text(v)))) if isinstance(values, list) else []


def _validity(row, now):
    # The owner uses aware instants and an exclusive end. Do not label a
    # legacy date without a zone as evidence that a record is still valid.
    start, end = row.get("valid_from"), row.get("valid_to")
    if not (start or end):
        return None
    try:
        start = datetime.fromisoformat(start.replace("Z", "+00:00")) if start else None
        end = datetime.fromisoformat(end.replace("Z", "+00:00")) if end else None
        if (start and not start.tzinfo) or (end and not end.tzinfo) or (start and end and end <= start):
            return "unknown"
        if end and now >= end:
            return "expired"
        if start and now < start:
            return "future"
        return "in_range"
    except (AttributeError, ValueError, TypeError):
        return "unknown"


def provenance(row, visible, now):
    """Return only explicit edges with both ends inside the current snapshot."""
    def links(field):
        values = row.get(field)
        if not isinstance(values, list):
            return []
        return list(dict.fromkeys(k for k in values if isinstance(k, str) and k != row["id"] and k in visible))

    evidence = row.get("evidence") or {}
    rev = row.get("revision")
    return dict(
        version=rev if type(rev) is int and rev > 0 else None,
        source=_text(row.get("source")),
        created=_text(row.get("created_at")), confirmed=_text(row.get("last_confirmed_at")),
        observed=_text(evidence.get("observed_at")), day=_text(evidence.get("event_date")),
        validFrom=_text(row.get("valid_from")), validTo=_text(row.get("valid_to")), validity=_validity(row, now),
        supersedes=links("supersedes"), conflicts=links("conflicts_with"),
    )


def _event(row, visible, now):
    sources = [dict(actor=_text(s.get("received_by_agent")), name=_text(s.get("receiver_name")),
                    kind=_text(s.get("evidence_kind")), observed=_text(s.get("observed_at")))
               for s in row.get("sources") or []]
    source_count = row.get("source_count", len(sources))
    if type(source_count) is not int or source_count < len(sources) or not isinstance(row["title"], str):
        raise ValueError("Malformed history record")
    return dict(
        id=row["record_id"], version=row["version"], title=_text(row["title"]),
        kind=_text(row.get("kind")), domain=_text(row.get("domain")),
        day=_text(row.get("event_local_date")), precision=_text(row.get("date_precision")),
        occurred=_text(row.get("occurred_start")), end=_text(row.get("occurred_end")),
        recorded=_text(row.get("recorded_at")), subject=_text(row.get("subject")),
        verification=_text(row.get("verification_status")), progress=_text(row.get("progress_status")),
        source=_text(row.get("source_type")), sources=sources, sourceCount=source_count,
        participants=_names(row.get("participants")), journeys=_names(row.get("journeys")),
        validFrom=_text(row.get("valid_from")), validTo=_text(row.get("valid_to")), validity=_validity(row, now),
        related=[k for k in row.get("related", []) if k in visible and k != row["record_id"]],
    )


def _state_check(api, query, at, offset):
    """Only Core can group revisions by state key, active interval and role scope."""
    stamp = at.isoformat()
    unavailable = dict(state="incomplete", at=stamp, offset=offset)
    try:
        # Freeze both the revision and the validity clock across pages. The
        # owner revalidates the present grant and record visibility on each read.
        response = api.post("history/query", json=dict(query, effective_at=stamp, known_at=stamp,
                                                       states_only=True, limit=STATE_PAGE, offset=offset), timeout=4)
        response.raise_for_status()
        data = response.json()
        count, total, rows = data.get("ambiguous_states"), data.get("total"), data.get("items")
        if (data.get("coverage") != "visible_records_only" or data.get("truncated_scan") is not False
                or type(total) is not int or total < 0 or type(count) is not int or not 0 <= count <= total // 2
                or not isinstance(rows, list) or len(rows) != min(STATE_PAGE, max(0, total - offset))
                or any(not isinstance(r, dict) or r.get("applicable") is not True or r.get("kind") != "state"
                       or not isinstance(r.get("record_id"), str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,180}", r["record_id"])
                       or type(r.get("version")) is not int or r["version"] < 1 or _validity(r, at) != "in_range"
                       for r in rows)
                or len({r["record_id"] for r in rows}) != len(rows)):
            return unavailable
        if offset and offset >= total:
            return dict(state="changed", at=stamp, offset=offset)
        next_offset = data.get("next_offset")
        expected = offset + STATE_PAGE if offset + STATE_PAGE < total else None
        if (next_offset is not None and type(next_offset) is not int) or next_offset != expected:
            return unavailable
        personal_experience._display_sources(data)
        # State keys help the owner inspect evidence. Core does not expose
        # applicability groups, so never assign an individual record to a conflict.
        items = [dict(_event(row, set(), at), stateKey=_text(row.get("state_key"))) for row in rows]
        return dict(state="ready", at=stamp, count=count, total=total, offset=offset, next=next_offset, items=items)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (401, 403):
            raise  # Access changed between calls. Discard the timeline as well.
    except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        pass
    return dict(state="unavailable", at=stamp, offset=offset)


def timeline(actor, project, offset, known_at=None, check_states=False, state_at=None, state_offset=0):
    """The existing Host client and Core grant are the only access path."""
    try:
        config = personal_experience.settings()
        if config.get("history_v2") is not True:
            return dict(state="disabled")
        configured = sorted({rule["project_id"] for rule in config.get("read", [])
                             if rule.get("character_id") == actor and isinstance(rule.get("project_id"), str)})
        if project not in configured:
            return dict(state="no_grant", configured=configured)
        query = dict(role=actor, project=project, external=True, purpose="reference")
        as_of = known_at or datetime.now(timezone.utc)
        if known_at:
            query["known_at"] = known_at.isoformat()
        try:
            client = personal_experience.client(config)
        except ValueError:
            return dict(state="unavailable")
        with client as api:
            response = api.post("history/query", json=dict(query, limit=PAGE, offset=offset), timeout=4)
            response.raise_for_status()
            data = response.json()
            rows = data["items"]
            if not isinstance(rows, list) or len(rows) > PAGE:
                return dict(state="invalid")
            applicable = [row for row in rows if row.get("applicable") is True]
            visible = {row["record_id"] for row in applicable}
            if (len(visible) != len(applicable) or type(data["total"]) is not int or data["total"] < len(rows)
                    or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,180}", key) for key in visible)
                    or any(type(r["version"]) is not int or r["version"] < 1 for r in applicable)):
                return dict(state="invalid")
            next_offset = data.get("next_offset")
            if next_offset is not None and (type(next_offset) is not int or next_offset != offset + PAGE):
                return dict(state="invalid")
            personal_experience._display_sources(dict(items=applicable))
            # The current graph cannot attest to relationships at a prior instant.
            linked = visible if not known_at and data.get("links_available") is True else set()
            items = [_event(row, linked, as_of) for row in applicable]
            partial = (len(rows) != len(items) or data.get("coverage") != "visible_records_only"
                       or data.get("truncated_scan") is True)
            extra = {}
            if check_states:
                if personal_experience.settings() != config:
                    return dict(state="no_grant")
                at = state_at or as_of
                extra["stateCheck"] = (dict(state="incomplete", at=at.isoformat(), offset=state_offset)
                                       if len(rows) != len(items) else _state_check(api, query, at, state_offset))
        # A profile or scope can be revoked while the owner is answering.
        if personal_experience.settings() != config:
            return dict(state="no_grant")
        return dict(state="ready", items=items, next=next_offset, partial=partial, configured=configured, **extra,
                    total=data["total"] if len(items) == len(rows) else None)
    except httpx.HTTPStatusError as exc:
        return dict(state="denied" if exc.response.status_code in (401, 403) else "unavailable")
    except (httpx.HTTPError, OSError):
        return dict(state="unavailable")
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        return dict(state="invalid")
