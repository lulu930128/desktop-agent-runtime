"""Civil time policy. Only absolute milliseconds enter the work queue."""

from datetime import datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo

from .records import expect

TIME_LIMIT = int(datetime(9998, 1, 1, tzinfo=timezone.utc).timestamp()) * 1000

DEFAULTS = dict(
    zone="Asia/Taipei",
    start="08:00",
    end="23:00",
    allDay=False,
    bases=["09:00", "14:00", "20:00"],
    minutes=90,
    limitTime=False,
    tokens=100000,
    limitTokens=True,
    model="",
    thinking="default",
)


def local(c, ms):
    return datetime.fromtimestamp(ms / 1000, ZoneInfo(c["zone"]))


def instant(value):
    expect(isinstance(value, str) and len(value) <= 40, "invalid_time")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    expect(parsed.tzinfo and 1970 <= parsed.year <= 9997, "invalid_time")
    return int(parsed.timestamp() * 1000)


def inside(c, clock):
    start, end = c["start"], c["end"]
    return c["allDay"] or (start <= clock < end if start < end else clock >= start or clock < end)


def validate(c):
    expect(
        isinstance(c, dict)
        and c.keys() == DEFAULTS.keys()
        and all(type(c[k]) is type(v) for k, v in DEFAULTS.items()),
        "invalid_preferences",
    )
    try:
        ZoneInfo(c["zone"])
    except (ValueError, KeyError, OSError):
        raise ValueError("invalid_timezone") from None
    expect(
        0 < c["minutes"] <= 1440
        and 0 < c["tokens"] < 2**53
        and c["model"]
        and 0 < len(c["bases"]) <= 1440
        and (c["allDay"] or c["start"] != c["end"]),
        "invalid_preferences",
    )
    for t in [c["start"], c["end"], *c["bases"]]:
        expect(isinstance(t, str) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", t), "invalid_time")
    expect(all(inside(c, t) for t in c["bases"]), "base_outside_window")
    return dict(c, bases=sorted(set(c["bases"])))


def wall(c, day, clock):
    # Use the first fold once. Normalize missing civil minutes through the zone.
    return int(
        datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=ZoneInfo(c["zone"])).timestamp() * 1000
    )


def opening(c, ms):
    for _ in range(4):
        t = local(c, ms)
        clock = t.strftime("%H:%M")
        if inside(c, clock):
            return ms
        ms = wall(c, t.date() + timedelta(days=int(clock >= c["start"])), c["start"])
    raise ValueError("invalid_window")


def tomorrow(c, ms):
    return wall(c, local(c, ms).date() + timedelta(days=1), "00:00")


def base(c, ms):
    day = local(c, ms).date()
    for offset in range(4):
        for clock in c["bases"]:
            due = wall(c, day + timedelta(days=offset), clock)
            if due > ms and inside(c, local(c, due).strftime("%H:%M")):
                return due
    raise ValueError("invalid_window")


def candidates(state, now, first=False):
    c = state["config"]
    floor = max(now, state.get("rest", 0))
    if floor > now:
        return opening(c, floor), "rest_until"
    options = [(base(c, now), "base")]
    if first:
        options.append((opening(c, now), "first"))
    for event in state["plans"].values():
        if event["wake"] and not event["cancelled"] and not event.get("consumed"):
            options.append((opening(c, max(now, event["at"])), "event"))
    for due in state["visits"]:
        options.append((opening(c, max(now, due)), "revisit"))
    return min(options)


def requested(value, now):
    """Resolve relative minutes once, at receipt, never again during recovery."""
    raw = value.get("requested_at")
    minutes = value.get("after_minutes")
    if minutes is None and isinstance(raw, str):
        relative = re.fullmatch(r"(?:PT|\+)([0-9]{1,8})[Mm]", raw)
        if relative:
            minutes, raw = int(relative[1]), None
    if minutes is not None:
        expect(raw is None and type(minutes) is int and minutes > 0, "invalid_relative_time")
        due = now + minutes * 60000
        expect(due < TIME_LIMIT, "invalid_relative_time")
        return due
    return instant(raw)


def valid_event(state, ref, now):
    event = state["plans"].get(ref) if isinstance(ref, str) else None
    return bool(event and event["wake"] and not event["cancelled"]
                and not event.get("consumed") and event["at"] > now)


def intent(output, state, now):
    """A malformed optional suggestion cannot invalidate an authored result."""
    value = output.get("next_intent")
    if value is None:
        return {}
    try:
        kind = value["kind"]
        result = dict(kind=kind)
        minutes = value.get("planned_minutes")
        if type(minutes) is int and 0 < minutes <= 1440:
            result["minutes"] = minutes
        reason = value.get("reason")
        if isinstance(reason, str):
            result["reason"] = reason[:400]
        if kind in ("revisit", "rest_until"):
            due = requested(value, now)
            if due <= now:
                return dict(kind="default", fallback="elapsed_intent")
            result["at"] = due
        elif kind == "rest_today":
            result["at"] = base(state["config"], tomorrow(state["config"], now) - 1)
        elif kind == "wait_event":
            ref = value.get("event_ref")
            if not valid_event(state, ref, now):
                return dict(kind="default", fallback="invalid_event")
            result["event"] = ref
            # Preserve the chosen time across edits. Live plans remain the only
            # scheduling authority, and unversioned legacy intents still work.
            plan = state["plans"][ref]
            if "version" in plan:
                result.update(eventAt=plan["at"], eventVersion=plan["version"])
        else:
            expect(kind == "default", "invalid_intent")
        return result
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        return dict(kind="default", fallback="invalid_intent")


def fallback(value, state, now):
    """Check persisted v2 and v3 suggestions again when the period finishes."""
    if not isinstance(value, dict):
        return "invalid_intent"
    if value.get("fallback"):
        return value["fallback"]
    kind = value.get("kind")
    if kind == "wait_event":
        return None if valid_event(state, value.get("event"), now) else "invalid_event"
    if kind in ("revisit", "rest_until", "rest_today"):
        due = value.get("at")
        if type(due) is not int or due >= TIME_LIMIT:
            return "invalid_intent"
        return None if due > now else "elapsed_intent"
    return None if kind == "default" else "invalid_intent"


def extend(schema):
    if "properties" not in schema and "anyOf" in schema:
        for variant in schema["anyOf"]:
            if "properties" in variant:
                extend(variant)
        return
    fields = {
        k: dict(type=[t, "null"])
        for k, t in (
            ("requested_at", "string"),
            ("planned_minutes", "integer"),
            ("event_ref", "string"),
            ("reason", "string"),
        )
    }
    fields["kind"] = dict(
        type="string", enum=["default", "revisit", "rest_until", "rest_today", "wait_event"]
    )
    schema["properties"]["next_intent"] = {
        "anyOf": [
            dict(type="object", properties=fields, required=list(fields), additionalProperties=False),
            dict(type="null"),
        ]
    }
    if "next_intent" not in schema["required"]:
        schema["required"].append("next_intent")


PROMPT = """
Optionally include next_intent (null or object with kind, requested_at, planned_minutes, event_ref, reason).
Choose default, revisit, rest_until, rest_today (skip today), or wait_event (reference an existing wake plan).
For revisit or rest_until use requested_at. For an exact local clock time write the target
date and target HH:MM:00 with the local offset (YYYY-MM-DDTHH:MM:SS±HH:MM).
Keep the target hour unchanged. Do not subtract the offset or copy the current clock time.
For a relative delay use whole minutes such as PT15M from this response.
planned_minutes is activity length, not delay.
For wait_event copy the id of a future wake plan into event_ref. This records your interest;
base slots and earlier wake plans still apply. Other unused fields are null.
Use null to keep a previous decision. An explicit default returns to normal scheduling.
You may simply rest. Do not schedule repeated checks without new information. Plans are not proof of events."""
