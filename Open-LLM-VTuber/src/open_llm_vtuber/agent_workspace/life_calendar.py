"""Bound plans, never a second scheduler or an input folder."""

from contextlib import ExitStack
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

from . import life
from .records import expect
from .space_files import _pin, _regular, actor_folder

FIELDS = dict(
    list_my_plans=(),
    create_my_plan=("title", "when", "wake"),
    reschedule_my_plan=("id", "expected", "title", "when", "wake"),
    cancel_my_plan=("id", "expected"),
)


def chat(operations, actor, name, args):
    from .store import stamp

    j = operations.journal
    try:
        expect(actor in life.SPACE_ACTORS and args.keys() == set(FIELDS[name]), "invalid_plan")
        if name == "list_my_plans":
            return dict(ok=True, plans=list(life.state(j, actor)["plans"].values()))
        with j.write():
            data = life.plan(j, actor, dict(args, cancel=name == "cancel_my_plan"), stamp(), uuid4().hex)
        if wake := getattr(operations, "plan_changed", None):
            wake()
        return dict(ok=True, plan=data["plan"])
    except (ValueError, TypeError, KeyError, OverflowError, OSError):
        return dict(ok=False, reason="invalid_or_changed_plan")


def call(j, step, name, args):
    from .store import stamp

    actor = step["actor"]
    try:
        expect(isinstance(args, dict) and args.keys() == set(FIELDS[name]), "invalid_plan")
        if name == "list_my_plans":
            return dict(ok=True, plans=list(life.state(j, actor)["plans"].values()))
        with j.write():
            live = j.step(step["job"], step["seq"])
            expect(live["state"] == "running" and live["attempt"] == step["attempt"], "step_claim_conflict")
            key = (
                "plan:"
                + sha256(
                    json.dumps([actor, step["job"], step["seq"], name, args], sort_keys=True).encode()
                ).hexdigest()
            )
            prior = life.load(j, key)
            if prior:
                return dict(prior, replay=True)
            p = dict(args, cancel=name == "cancel_my_plan")
            result = dict(ok=True, plan=life.plan(j, actor, p, stamp(), uuid4().hex)["plan"])
            life.put(j, key, result)
            return result
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return dict(ok=False, reason="invalid_or_changed_plan")


def folded(line):
    buf = bytearray()
    for char in line:
        data = char.encode()
        if len(buf) + len(data) > 75:
            yield bytes(buf)
            buf = bytearray(b" ")
        buf.extend(data)
    yield bytes(buf)


def export(state):
    def utc(ms):
        return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Kuro//Life//ZH",
        "X-WR-TIMEZONE:" + state["config"]["zone"],
    ]
    for p in state["plans"].values():
        title = p["title"].replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;")
        lines.extend(
            [
                "BEGIN:VEVENT",
                "UID:" + p["id"] + "@life.kuro",
                "DTSTAMP:" + utc(p["updated"]),
                "SEQUENCE:" + str(p["version"]),
                "DTSTART:" + utc(p["at"]),
                "X-KURO-TZID:" + p["zone"],
                "SUMMARY:" + title,
                "STATUS:" + ("CANCELLED" if p["cancelled"] else "CONFIRMED"),
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    data = b"".join(part + b"\r\n" for line in lines for part in folded(line))
    # Immutable content-addressed exports never replace an owner's existing calendar.
    with ExitStack() as stack:
        folder = stack.enter_context(_pin(actor_folder(state["actor"])))
        calendar = folder / "Calendar"
        calendar.mkdir(exist_ok=True)
        stack.enter_context(_pin(calendar))
        target = calendar / ("Life-" + sha256(data).hexdigest()[:24] + ".ics")
        fd, name = tempfile.mkstemp(dir=calendar)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
            try:
                Path(name).rename(target)
            except FileExistsError:
                _regular(target)
                expect(target.read_bytes() == data, "calendar_conflict")
        finally:
            Path(name).unlink(missing_ok=True)
