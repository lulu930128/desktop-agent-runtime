"""Civil time policy. Only absolute milliseconds enter the work queue."""

from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

from .records import expect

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
            due = instant(value["requested_at"])
            expect(due > now, "past")
            result["at"] = due
        elif kind == "rest_today":
            result["at"] = base(state["config"], tomorrow(state["config"], now) - 1)
        elif kind == "wait_event":
            ref = value["event_ref"]
            event = state["plans"][ref]
            expect(event["at"] > now and not event["cancelled"] and event["wake"], "invalid_event")
            result["event"] = ref
        else:
            expect(kind == "default", "invalid_intent")
        return result
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        return dict(kind="default", fallback="invalid_or_elapsed_intent")


def extend(schema):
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
    schema["required"].append("next_intent")


PROMPT = """
Optionally include next_intent (null or object with kind, requested_at, planned_minutes, event_ref, reason).
Choose default, revisit, rest_until, rest_today (skip today), or wait_event (reference an existing wake plan).
Use a future ISO time with UTC offset for revisit or rest_until. Other unused fields are null.
You may simply rest. Do not schedule repeated checks without new information. Plans are not proof of events."""
