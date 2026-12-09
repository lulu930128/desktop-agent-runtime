"""Loopback-only Calendar v3 and installed-app OAuth fixture."""

import base64, hashlib, json, os, tempfile, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import request, parse
from unittest.mock import patch
from kuro_core import calendar_google as google
from kuro_core.core_app import CoreApplication

DATES = dict(start={"date": "2026-12-10"}, end={"date": "2026-12-12"})
TARGET = dict(account="primary-test", calendarId="primary-test")


def create(**changes):
    return dict(
        action="create",
        operationId=str(uuid.uuid4()),
        **TARGET,
        changes=dict(summary="test", **DATES) | changes,
    )


class HTTP(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        f = self.server.fixture
        u = parse.urlsplit(self.path)
        q = dict(parse.parse_qsl(u.query))
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if u.path == "/chat/completions":
            f.models.append(json.loads(raw))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, reason in [({"role": "assistant", "content": "OK."}, None), ({}, "stop")]:
                chunk = dict(
                    id="fixture",
                    created=1,
                    model="fixture",
                    object="chat.completion.chunk",
                    choices=[dict(index=0, delta=delta, finish_reason=reason)],
                )
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
            return
        f.provider_calls += 1
        if f.offline:
            return self.reply(503, {})
        if u.path == "/token":
            data = dict(parse.parse_qsl(raw.decode()))
            if getattr(f, "token_failure", None):
                return self.reply(403, f.token_failure)
            if f.invalid:
                return self.reply(400, dict(error="invalid_grant"))
            if data["grant_type"] == "authorization_code":
                f.challenge = (
                    base64.urlsafe_b64encode(hashlib.sha256(data["code_verifier"].encode()).digest())
                    .decode()
                    .rstrip("=")
                )
            else:
                f.refresh += 1
            return self.reply(
                200,
                dict(
                    access_token="fixture-access",
                    refresh_token="fixture-refresh",
                    scope=f.scopes,
                    expires_in=3600,
                ),
            )
        if self.headers.get("Authorization") != "Bearer fixture-access" or f.expire:
            f.expire = False
            return self.reply(401, {})
        if f.forbid:
            return self.reply(403, dict(error=dict(errors=[dict(reason=f.forbid)])))
        if u.path == "/users/me/calendarList":
            if getattr(f, "list_failure", None):
                return self.reply(403, f.list_failure)
            return self.reply(
                200,
                dict(
                    items=[
                        dict(id=f.primary, primary=True, accessRole="owner", timeZone=f.calendar_zone),
                        dict(id="other", accessRole=getattr(f, "other_role", "writer")),
                    ]
                ),
            )
        parts = u.path.split("/")
        if parts[1] != "calendars":
            return self.reply(404, {})
        events = f.events.setdefault(parse.unquote(parts[2]), {})
        data = json.loads(raw or b"{}")
        key = parts[4] if len(parts) > 4 else data.get("id")
        if self.command == "GET":
            if f.oracle and (u.path.endswith("/instances") or q.get("singleEvents") == "true"):
                if key:
                    f.instance_queries.append(q)
                return self.reply(200, dict(items=expand(events, q, key, f.calendar_zone)))
            if key:
                if f.unreadable:
                    return self.reply(503, {})
                return self.reply(200, events[key]) if key in events else self.reply(404, {})
            f.queries.append(q)
            if f.gone and "syncToken" in q:
                f.gone = False
                return self.reply(410, {})
            if not q.get("pageToken"):
                return self.reply(200, dict(items=[], nextPageToken="last"))
            items = list(events.values())
            if q["singleEvents"] == "true":
                return self.reply(200, dict(items=items if f.expand else []))
            if f.incomplete:
                return self.reply(200, dict(items=items))
            return self.reply(200, dict(items=items, nextSyncToken=str(len(f.queries))))
        f.writes.append((self.command, key, data, q, self.headers.get("If-Match")))
        if f.reject:
            return self.reply(f.reject, dict(error=dict(errors=[dict(reason="rateLimitExceeded")])))
        if f.outage:
            return self.reply(503, {})
        if f.conflict:
            return self.reply(412, {})
        if self.command == "POST" and key in events:
            return self.reply(409, {})
        if self.command != "POST" and self.headers.get("If-Match") != events[key]["etag"]:
            return self.reply(412, {})
        if self.command == "DELETE":
            events.pop(key)
        else:
            events[key] = dict(events.get(key, {}), **data, etag=str(uuid.uuid4()))
        if f.delay:
            time.sleep(f.delay)
        if f.drop:
            self.close_connection = True
            return
        self.reply(200, events.get(key, {}))

    do_POST = do_PATCH = do_DELETE = do_GET


class Fixture:
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "db.sqlite3"
        self.reject = 0
        self.provider_calls = 0
        self.offline = False
        self.oracle = False
        self.calendar_zone = "Asia/Taipei"
        self.instance_queries = []
        self.models = []
        self.primary = "primary-test"
        self.scopes = " ".join(google.SCOPES)
        self.outage = self.invalid = self.expire = self.gone = self.incomplete = self.drop = self.conflict = (
            self.unreadable
        ) = False
        self.expand = True
        self.delay = self.refresh = 0
        self.forbid = None
        self.events = {self.primary: {}}
        self.queries, self.writes, self.urls = [], [], []
        http = ThreadingHTTPServer(("127.0.0.1", 0), HTTP)
        http.fixture = self
        threading.Thread(target=http.serve_forever, kwargs=dict(poll_interval=0.02), daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        base = "http://127.0.0.1:" + str(http.server_port)
        self.base = base
        patches = [
            patch.multiple(google, API=base, TOKEN=base + "/token", AUTH=base + "/auth"),
            patch.object(google.webbrowser, "open", lambda url: self.urls.append(url) or True),
            patch.dict(os.environ, NO_PROXY="127.0.0.1", KURO_CALENDAR_DESKTOP_CLIENT=""),
        ]
        if os.name != "nt":
            patches.append(patch.multiple(google.kuro_dpapi, protect=lambda x, _: x, unprotect=lambda x: x))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.boot()

    def boot(self, port=0):
        self.server = CoreApplication(self.path, port=port, token="s" * 40, instance_id="test")
        self.cal = self.server.schedule.calendar
        # Drive sync deterministically. Core HTTP, storage and notifications are real.
        self.cal.start = lambda: None
        self.server.start()
        self.addCleanup(self.server.stop)
        self.url = f"http://127.0.0.1:{self.server.port}"

    def api(self, body=None, route="calendar"):
        req = request.Request(
            self.url + "/v1/schedule/" + route,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer " + "s" * 40, "Content-Type": "application/json"},
        )
        with request.urlopen(req, timeout=6) as response:
            return json.load(response)

    def cmd(self, **body):
        return self.api({"confirmed": True, **body})["calendar"]

    def connect(self):
        self.cal.auth.folder.mkdir(exist_ok=True)
        self.cal.auth.client.write_text(json.dumps(dict(installed=dict(client_id="fixture"))))
        self.cmd(action="connect")
        q = dict(parse.parse_qsl(parse.urlsplit(self.urls[-1]).query))
        self.assertEqual(q["code_challenge_method"], "S256")
        self.assertEqual(set(q["scope"].split()), google.SCOPES)
        self.assertEqual(parse.urlsplit(q["redirect_uri"]).hostname, "127.0.0.1")
        with request.urlopen(
            q["redirect_uri"] + "?" + parse.urlencode(dict(state=q["state"], code="fixture")), timeout=4
        ):
            pass
        self.assertEqual(q["code_challenge"], self.challenge)
        self.assertEqual(self.cmd(action="sync")["status"], "synced")

    def view(self):
        return self.api(route="view?start=2026-12-09&end=2026-12-15&timezone=UTC")


def expand(events, q, master, calendar_zone):
    # Independent RFC rule evaluator. Filter imaginary wall times explicitly.
    from datetime import timezone
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    result = []
    for key, e in list(events.items()):
        if not e.get("recurrence") or (master and key != master):
            continue
        timed = "dateTime" in e["start"]
        field = "dateTime" if timed else "date"
        start = datetime.fromisoformat(e["start"][field])
        if timed:
            start = start.astimezone(ZoneInfo(e["start"]["timeZone"]))
        tz = start.tzinfo if timed else ZoneInfo(calendar_zone)

        def instant(text):
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=tz)).astimezone(timezone.utc)

        original_filter = instant(q["originalStart"]) if "originalStart" in q else None
        low = instant(q["timeMin"]) if "timeMin" in q else None
        high = instant(q["timeMax"]) if "timeMax" in q else None

        def include(row):
            # Apply a saved override before testing actual overlap. The
            # originalStart selector is a separate identity predicate.
            if original_filter and instant(row["originalStartTime"][field]) != original_filter:
                return
            end = instant(row["end"][field])
            if low and (end < low or (not master and end == low)):
                return
            if high and instant(row["start"][field]) >= high:
                return
            if row.get("status") != "cancelled":
                result.append(row)

        overrides = {}
        for saved in list(events.values()):
            if saved.get("recurringEventId") == key:
                overrides[instant(saved["originalStartTime"][field])] = saved
                include(saved)
        duration = instant(e["end"][field]) - instant(e["start"][field])
        lo = (original_filter or low - duration).astimezone(tz)
        hi = ((original_filter + timedelta(days=1)) if original_filter else high).astimezone(tz)
        if not timed:
            lo, hi = lo.replace(tzinfo=None), hi.replace(tzinfo=None)
        # Enumerate the requested HTTP window independently of ScheduleStore.
        fields = dict(k.split("=") for k in e["recurrence"][0][6:].split(";"))
        assert "COUNT" not in fields
        if fields["FREQ"] == "WEEKLY" and "MO TU WE TH FR SA SU".split()[start.weekday()] not in fields[
            "BYDAY"
        ].split(","):
            raise ValueError("DTSTART outside BYDAY")
        dt = max(start, lo.replace(hour=start.hour, minute=start.minute, second=start.second))
        while dt < hi:
            candidate = dt
            dt += timedelta(days=1)
            if timed and candidate.astimezone(timezone.utc).astimezone(start.tzinfo).replace(
                tzinfo=None
            ) != candidate.replace(tzinfo=None):
                continue
            stamp = (
                candidate.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                if timed
                else candidate.strftime("%Y%m%d")
            )
            if fields.get("UNTIL") and stamp > fields["UNTIL"]:
                break
            interval = int(fields.get("INTERVAL", "1"))
            if fields["FREQ"] == "DAILY" and (candidate.date() - start.date()).days % interval:
                continue
            if fields["FREQ"] == "MONTHLY" and (
                candidate.day != start.day
                or ((candidate.year - start.year) * 12 + candidate.month - start.month) % interval
            ):
                continue
            if fields["FREQ"] == "WEEKLY":
                if "MO TU WE TH FR SA SU".split()[candidate.weekday()] not in fields["BYDAY"].split(","):
                    continue
                if ((candidate.date() - start.date()).days + start.weekday()) // 7 % interval:
                    continue
            if any(line.endswith(stamp) for line in e["recurrence"][1:]):
                continue
            ident = key + "-" + candidate.strftime("%Y%m%d")

            def value(d):
                return (
                    {"dateTime": d.isoformat(), "timeZone": e["start"]["timeZone"]}
                    if timed
                    else {"date": d.date().isoformat()}
                )

            original = value(candidate)
            if instant(original[field]) in overrides:
                continue
            if not timed:
                duration = datetime.fromisoformat(e["end"][field]) - start
            finish = (
                (candidate.astimezone(timezone.utc) + duration).astimezone(candidate.tzinfo)
                if timed
                else candidate + duration
            )
            row = events.get(ident) or dict(
                id=ident,
                etag="instance",
                summary=e["summary"],
                recurringEventId=key,
                originalStartTime=original,
                start=original,
                end=value(finish),
            )
            if master:
                events.setdefault(ident, row)
            include(row)
    return result
