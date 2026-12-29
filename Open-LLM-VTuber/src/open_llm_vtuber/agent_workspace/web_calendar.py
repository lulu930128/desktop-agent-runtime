"""Private owner schedule controls. Only Core knows the Google identity and credentials."""
import asyncio
from datetime import datetime
import hmac
import json
import re
import secrets
import time
from urllib.parse import urlencode
from uuid import UUID, uuid4

from kuro_core.calendar_google import Failure
from kuro_core.calendar_service import validate_changes
from kuro_core.schedule_contract import aware, day, integer, localize, prepare_item, text, zone

from ..mcpp import schedule_transport
from .records import WorkError, expect


_READ = {"overview": "", "view": "start end timezone", "item": "id", "notifications": "",
         "preview": "command", "receipt": "operationId", "get": "calendarKey eventId"}
_WRITE = {"refresh": "start end", "apply": "command previewId confirmed",
          "preferences": "expectedRevision preferences confirmed",
          "snooze": "id expectedRevision until confirmed", "dismiss": "id expectedRevision confirmed",
          "calendarPreferences": "calendarKey intervalMinutes desktopReminders confirmed"}
_KEY = secrets.token_bytes(32)
_PREFS = "timezone quietEnabled quietStart quietEnd"


def _sign(*parts):
    raw = json.dumps(parts, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hmac.digest(_KEY, raw.encode(), "sha256").hex()


def _fields(obj, required, optional=""):
    keys = set(required.split())
    expect(isinstance(obj, dict) and keys <= obj.keys() <= keys.union(optional.split()), "INVALID")


def _pick(obj, names):
    return {k: obj[k] for k in names.split() if k in obj and type(obj[k]) in (str, int, float, bool, type(None))}


def _key(status, calendar_id):
    return _sign("calendar", status["account"], calendar_id)


def _remote(row):
    out = _pick(row, "eventId seriesId etag title location description eventType updated")
    for field in ("start", "end", "originalStartTime"):
        if row.get(field):
            out[field] = _pick(row[field], "date dateTime timeZone")
    if row.get("recurrence"):
        out["recurrence"] = [v for v in row["recurrence"] if isinstance(v, str)]
    if "capabilities" in row:
        out["capabilities"] = _pick(row["capabilities"], "edit cancel removeOwnCopy series future")
    return out


def _operation(row):
    return _pick(row, "operationId state action reason projection replayed scope")


def _calendar(row):
    if "capabilities" in row:
        return _remote(row)
    out = {**_operation(row), **_pick(row, "status lastSync stale syncing intervalMinutes desktopReminders "
                                       "authorization role timezone credentialPresent clientConfigured clientSource syncStarted")}
    if isinstance(row.get("syncFailure"), dict):
        out["syncFailure"] = _pick(row["syncFailure"], "stage httpStatus reason")
    if isinstance(row.get("coverage"), list):
        out["coverage"] = [[day(start).isoformat(), day(end).isoformat()] for start, end in row["coverage"]]
    if "operations" in row:
        out["operations"] = [_operation(op) for op in row["operations"]]
    if row.get("account") and row.get("calendarId"):
        out["calendarKey"] = _key(row, row["calendarId"])
        out["calendars"] = []
        for index, c in enumerate(row.get("calendars", []), 1):
            name = c.get("name", "")
            if not name or "@" in name or name in (c["id"], row["account"]) or row["account"] in name:
                name = "主要日曆" if c.get("primary") else f"日曆 {index}"
            out["calendars"].append(dict(_pick(c, "primary timezone role"), name=name,
                                         calendarKey=_key(row, c["id"])))
    if "destination" in row:
        out["destination"] = _pick(row["destination"], "provider writable")
    return out


def _item(raw):
    out = _pick(raw, "kind title notes timezone allDay start end due trackCompletion source")
    out["notification"] = _pick(raw.get("notification", {}), "enabled minutesBefore allDayTime channel")
    rule = raw.get("recurrence")
    out["recurrence"] = _pick(rule, "frequency interval until count") if rule else None
    if rule and "weekdays" in rule:
        out["recurrence"]["weekdays"] = [v for v in rule["weekdays"] if type(v) is int]
    if raw.get("google"):
        out["google"] = _remote(raw["google"])
    return out


def _project(row):
    out = _pick(row, "ok code applied operationId projection id revision cancelled cutoff lineage state "
                     "coverage total hasMore nextOffset nextCursor version timezone asOf preferencesRevision "
                     "startDate endDateExclusive externalSync")
    if "calendar" in row:
        out["calendar"] = _calendar(row["calendar"])
    if "schedule" in row:
        out["schedule"] = _pick(row["schedule"], "timezone today materialization notificationScheduler")
    if "preferences" in row:
        out["preferences"] = _pick(row["preferences"], _PREFS)
    if "limitations" in row:
        out["limitations"] = [v for v in row["limitations"] if isinstance(v, str)]
    if "items" in row:
        out["items"] = []
        for value in row["items"]:
            entry = _pick(value, "id scheduleId occurrenceDate revision state overdue source recurring "
                                 "timeState title dueAt channel")
            if "item" in value:
                entry["item"] = _item(value["item"])
            out["items"].append(entry)
    if "item" in row:
        out["item"] = _item(row["item"])
    if row.get("successor"):
        out["successor"] = _project(row["successor"])
    return out


def _when(value, original=False):
    if "date" in value:
        _fields(value, "date")
        day(value["date"])
    elif "local" in value and not original:
        _fields(value, "local timeZone")
        wall = datetime.fromisoformat(value["local"])
        expect(wall.tzinfo is None, "INVALID")
        return dict(dateTime=localize(wall, zone(value["timeZone"])).isoformat(), timeZone=value["timeZone"])
    else:
        _fields(value, "dateTime", "timeZone")
        aware(value["dateTime"])
        if "timeZone" in value:
            zone(value["timeZone"])
    return value


def _command(raw):
    cmd = dict(raw)
    action = cmd["action"]
    create = action == "create"
    change = action in ("create", "update")
    if cmd["provider"] == "local":
        expect(change or action in ("cancel", "complete", "skip", "reopen"), "INVALID")
        scope = cmd.get("scope", "all")
        fields = "provider action" + (" item" if change else "")
        if not create:
            fields += " id expectedRevision scope"
            expect(scope in ("all", "future", "this"), "INVALID")
            integer(cmd["expectedRevision"], "revision", 1, 2147483647)
            text(cmd["id"], "id")
            if scope != "all":
                fields += " occurrenceDate"
                day(cmd["occurrenceDate"])
            expect(change or action == "cancel" or scope == "this", "INVALID")
            expect(not cmd["id"].startswith("google-") or action in ("complete", "skip", "reopen"), "INVALID")
        _fields(cmd, fields)
        if change:
            cmd["item"] = prepare_item(cmd["item"])
            expect(scope != "this" or not cmd["item"]["recurrence"], "INVALID")
        return cmd

    expect(cmd["provider"] == "google" and (change or action == "cancel"), "INVALID")
    scope = cmd.get("scope", "event")
    fields = "provider action calendarKey" + (" changes" if change else "")
    if not create:
        fields += " eventId etag scope"
        text(cmd["eventId"], "eventId", 1024)
        text(cmd["etag"], "etag", 1024)
        expect(scope in ("event", "instance", "series"), "INVALID")
        if scope == "instance":
            fields += " originalStartTime"
            _when(cmd["originalStartTime"], True)
    _fields(cmd, fields, "scope" if create else "")
    expect(not create or scope == "event", "INVALID")
    changes = cmd.get("changes", {})
    _fields(changes, "", "summary description location start end recurrence colorId")
    for name, limit in (("summary", 300), ("location", 1024), ("description", 8192)):
        if name in changes:
            expect(isinstance(changes[name], str) and len(changes[name]) <= limit, "INVALID")
    if "summary" in changes:
        text(changes["summary"], "summary", 300)
    if "colorId" in changes:
        expect(re.fullmatch(r"[1-9]|1[01]", changes["colorId"]), "INVALID")
    if "recurrence" in changes:
        expect((create or scope == "series") and isinstance(changes["recurrence"], list)
               and len(changes["recurrence"]) <= 50, "INVALID")
        for line in changes["recurrence"]:
            expect(re.fullmatch(r"(?:RRULE|EXRULE|RDATE|EXDATE)[:;][^\r\n]{1,1024}", line), "INVALID")
    if "start" in changes or "end" in changes:
        changes = dict(changes, start=_when(changes["start"]), end=_when(changes["end"]))
    validate_changes(action, changes)
    if change:
        cmd["changes"] = changes
    return cmd


def offer_create(receipt, name, args):
    """Handoff only. No preview signature, review, account or dispatch in the receipt."""
    if (receipt.get("source") != "web" or args.get("action") != "create"
            or "calendarDraft" in receipt or args.get("draftId")):
        return False
    try:
        if name == "kuro-schedule::google_write":
            if args.get("scope", "event") != "event" or any(args.get(field) for field in
                    ("eventId", "etag", "originalStartTime")):
                return False
            cmd = dict(provider="google", action="create", calendarKey=_key(args, args["calendarId"]),
                       changes=args["changes"])
            operation = args["operationId"]
        elif name == "kuro-schedule::local_schedule_write":
            item = args["item"]
            if args.get("localOnly") is not True and item.get("kind") not in ("deadline", "study"):
                return False
            cmd = dict(provider="local", action="create", item=item)
            operation = args["idempotencyKey"]
        else:
            return False
        command = _command(cmd)
        # Keep the original operation identity when compatible with Web claim/replay.
        if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", operation):
            operation = str(uuid4())
        receipt["calendarDraft"] = dict(command=command, operationId=operation)
        return True
    except (KeyError, ValueError, TypeError, AttributeError, WorkError, Failure, OverflowError):
        return False


def _target(key, *, choices=False):
    expect(isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key), "INVALID")
    data = schedule_transport.request("overview")
    expect(data.get("ok") is True, "OFFLINE")
    row = data["calendar"]
    expect(row.get("account") and row.get("calendarId"), "OFFLINE")
    ids = [c["id"] for c in row["calendars"]] if choices else [row["calendarId"]]
    for cid in ids:
        if hmac.compare_digest(key, _key(row, cid)):
            return dict(calendarId=cid, account=row["account"])
    raise WorkError("CONFLICT")


def _invoke(actor, action, p, request, write):
    table = _WRITE if write else _READ
    expect(action in table and (write or request is None), "INVALID")
    _fields(p, table[action], {"view":"limit offset", "notifications":"cursor"}.get(action, ""))
    if write:
        expect(str(UUID(request)) == request, "INVALID")
        if action != "refresh":
            expect(p["confirmed"] is True, "INVALID")
    if "id" in p:
        text(p["id"], "id")
    if action in ("view", "refresh"):
        expect(0 < (day(p["end"]) - day(p["start"])).days <= 366, "INVALID")
    route, body = action, None
    if action == "view":
        zone(p["timezone"])
        integer(p.get("limit", 200), "limit", 1, 500)
        integer(p.get("offset", 0), "offset", 0, 10000000)
        route += "?" + urlencode(p)
    elif action == "notifications" and "cursor" in p:
        text(p["cursor"], "cursor", 200)
        route += "?" + urlencode(p)
    elif action == "item":
        route += "?" + urlencode(p)
    elif action in ("preview", "apply"):
        expect(isinstance(p["command"], dict), "INVALID")
        cmd = _command(p["command"])
        google = cmd["provider"] == "google"
        target = _target(cmd["calendarKey"]) if google else {}
        if action == "preview":
            expires = int(time.time()) + 600
            return dict(ok=True, command=cmd, previewId=f"{expires}.{_sign(actor, expires, cmd)}")
        stamp, sig = p["previewId"].split(".")
        expect(int(stamp) >= time.time() and hmac.compare_digest(sig, _sign(actor, int(stamp), cmd)), "CONFLICT")
        body = dict(cmd, confirmed=True)
        body.pop("provider")
        if google:
            route = "calendar"
            body.pop("calendarKey")
            body.update(**target, operationId=request)
        else:
            route = "mutate"
            body["idempotencyKey"] = request
            if cmd["action"] == "create":
                body["localOnly"] = True
    elif action in ("preferences", "snooze", "dismiss"):
        expect(re.fullmatch("[a-f0-9]{64}", p["expectedRevision"]), "INVALID")
        if action == "preferences":
            prefs = p["preferences"]
            _fields(prefs, _PREFS)
            zone(prefs["timezone"])
            expect(type(prefs["quietEnabled"]) is bool and prefs["quietStart"] != prefs["quietEnd"], "INVALID")
            for key in ("quietStart", "quietEnd"):
                expect(re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", prefs[key]), "INVALID")
        if action == "snooze":
            aware(p["until"])
        command = dict(p, action=action)
        route = "notification-command"
        revision = command.pop("expectedRevision")
        body = dict(command=command, expectedRevision=revision, idempotencyKey=request)
    elif action in ("refresh", "receipt", "get", "calendarPreferences"):
        route, body = "calendar", dict(p, action=action)
        if action == "receipt":
            expect(str(UUID(p["operationId"])) == p["operationId"], "INVALID")
        if action == "get":
            text(p["eventId"], "eventId", 1024)
            body.update(_target(body.pop("calendarKey")))
        if action == "calendarPreferences":
            integer(p["intervalMinutes"], "intervalMinutes", 1, 1440)
            expect(type(p["desktopReminders"]) is bool, "INVALID")
            choice = _target(body.pop("calendarKey"), choices=True)
            body.update(action="preferences", calendarId=choice["calendarId"])
    return _project(schedule_transport.request(route, body, writing=write))


async def handle(gateway, actor, action, payload, request, write):
    expect(isinstance(actor, str) and actor and isinstance(action, str) and type(write) is bool, "INVALID")
    gateway.target(actor)
    try:
        return await asyncio.to_thread(_invoke, actor, action, payload, request, write)
    except WorkError:
        raise
    except (TypeError, ValueError, AttributeError, KeyError, OverflowError, Failure):
        raise WorkError("INVALID") from None
