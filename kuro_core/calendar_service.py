"""Schedule-owned Google synchronization and durable write reconciliation."""

from datetime import datetime, timedelta
import json
import threading
import time
import uuid

from . import calendar_store as cache, calendar_transfer as transfer
from .calendar_google import Authorization, Google, Failure, authorization_stage, diagnostic
from .schedule_contract import UTC, aware, day, localize, zone
from .schedule_store import encoded


def now():
    return datetime.now(UTC).isoformat()


def error(exc):
    return exc.code if isinstance(exc, Failure) else "calendar_unavailable"


def destination(s, kind="event", local_only=False):
    if local_only or kind in ("study", "deadline"):
        return dict(provider="local", writable=True)
    return dict(
        provider="google",
        account=s.get("account"),
        calendarId=s.get("calendarId"),
        writable=s.get("role") in ("owner", "writer"),
    )


def primary(calendars):
    return next(c["id"] for c in calendars if c["primary"])


def select(s, calendars, calendar):
    c = next((c for c in calendars if c["id"] == calendar), None)
    if not c:
        raise Failure("calendar_access_lost")
    s.update(calendars=calendars, calendarId=c["id"], role=c["role"], timezone=c["timezone"])


def rule_parts(lines):
    # Google can reorder RRULE fields, omit defaults and group EXDATEs.
    # Preserve every other parameter, including timezone and UNTIL.
    parts = []
    for line in lines or []:
        name, _, values = line.partition(":")
        if name == "RRULE":
            fields = []
            for part in values.split(";"):
                if part in ("INTERVAL=1", "WKST=MO"):
                    continue
                key, _, value = part.partition("=")
                fields.append(key + "=" + ",".join(sorted(value.split(","))))
            parts.append(name + ":" + ";".join(sorted(fields)))
        elif name.split(";")[0] in ("EXDATE", "RDATE"):
            parts.extend(name + ":" + v for v in values.split(","))
        else:
            parts.append(line)
    return sorted(parts)


def matches(event, changes):
    for k, expected in changes.items():
        actual = event.get(k)
        if k in ("start", "end"):
            if not isinstance(actual, dict):
                return False
            if "date" in expected:
                if actual.get("date") != expected["date"]:
                    return False
            else:
                try:
                    if aware(actual["dateTime"]) != aware(expected["dateTime"]):
                        return False
                except (KeyError, ValueError, TypeError):
                    return False
                if expected.get("timeZone") and actual.get("timeZone") not in (None, expected["timeZone"]):
                    return False
        elif k == "recurrence":
            if rule_parts(expected) != rule_parts(actual):
                return False
        elif actual != expected and not (actual is None and expected == ""):
            return False
    return True


def compact(e):
    keys = (
        "id",
        "etag",
        "status",
        "eventType",
        "summary",
        "description",
        "location",
        "start",
        "end",
        "updated",
        "recurrence",
        "recurringEventId",
        "originalStartTime",
        "locked",
        "guestsCanModify",
    )
    return {
        **{k: e[k] for k in keys if k in e},
        "attendees": bool(e.get("attendees")),
        "organizerSelf": e["organizer"].get("self", False) if "organizer" in e else None,
    }


class Calendar:
    def __init__(self, store, timezone):
        self.store, self.timezone = store, timezone
        self.auth = Authorization(store.path.parent / "google-calendar")
        self.google = Google(self.auth)
        self.lock = threading.RLock()
        self.stop_event, self.wake = threading.Event(), threading.Event()
        self.thread = None
        self.busy = False
        self.recovery_due = threading.Event()

    def read(self):
        with self.store.connect() as db:
            return cache.state(db)

    def status(self, snapshot=None):
        s = self.read() if snapshot is None else snapshot
        public = {k: v for k, v in s.items() if k not in ("token", "projectionConfig")}
        public["credentialPresent"] = self.auth.file.is_file()
        failure = self.auth.failure
        if self.auth.pending:
            public["authorization"] = "waiting_for_browser"
        elif failure:
            public["authorization"] = failure["code"]
            public["authorizationFailure"] = {k: v for k, v in failure.items() if k != "code"}
        if s.get("account") and not public["credentialPresent"]:
            public["status"] = "credential_unavailable"
        if (
            public.get("status") == "synced"
            and time.time() - aware(s["lastSync"]).timestamp() > s["intervalMinutes"] * 60
        ):
            public["status"] = "stale"
        if snapshot is None:
            with self.store.connect() as db:
                public.update(self.pending(db))
        public["unresolved"] = [
            r["operationId"]
            for r in public.get("operations", [])
            if r["state"] in ("draft", "accepted", "unknown", "queued", "retryable")
        ]
        return dict(
            public,
            **self.auth.configuration(),
            syncing=self.busy,
            stale=public["status"] != "synced",
            provider="google",
            destination=destination(s),
            futureScope="unsupported",
        )

    @staticmethod
    def pending(db):
        rows = []
        for row in db.execute("""SELECT payload FROM schedule_google_operations WHERE
            json_extract(payload,'$.state') IN ('draft','queued','retryable','unknown','accepted')
            OR json_extract(payload,'$.projection')='pending'"""):
            r = json.loads(row[0])
            brief = {
                k: r.get(k)
                for k in ("operationId", "state", "reason", "account", "calendarId", "action", "projection")
            }
            if r["state"] == "draft":
                brief.update(
                    changes=r["changes"],
                    **{
                        k: r.get(k)
                        for k in ("scope", "eventId", "etag", "originalStartTime")
                        if r["action"] != "create"
                    },
                )
            rows.append(brief)
        return dict(operations=rows)

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True, name="calendar-sync")
        self.thread.start()

    def stop(self):
        self.auth.closed = True
        self.stop_event.set()
        self.wake.set()
        if self.thread:
            self.thread.join(16)
            if self.thread.is_alive():
                raise RuntimeError("Calendar worker still stopping")
        with self.lock:
            pass

    def run(self):
        deadline = 0
        while not self.stop_event.is_set():
            self.wake.clear()
            recover = time.monotonic() >= deadline or self.recovery_due.is_set()
            if recover:
                self.recovery_due.clear()
            try:
                if self.read().get("account"):
                    self.sync(recover=recover)
                period = self.read()["intervalMinutes"] * 60
            except Exception:
                period = 60
            if recover:
                deadline = time.monotonic() + period
            else:
                deadline = min(deadline, time.monotonic() + period)
            self.wake.wait(max(0, deadline - time.monotonic()))

    def accepted(self, state, token):
        with self.lock:
            with authorization_stage("calendar_list"):
                calendars = self.google.calendars(token["access"])
            if self.auth.closed or self.auth.pending != state:
                raise Failure("authorization_cancelled")
            with authorization_stage("calendar_selection"):
                try:
                    account = primary(calendars)
                except StopIteration:
                    raise Failure("primary_calendar_missing") from None
            with authorization_stage("state_store"):
                old = self.read()
            s = dict(
                status="pending",
                account=account,
                intervalMinutes=old["intervalMinutes"],
                desktopReminders=old.get("account") == account and old["desktopReminders"],
            )
            same_target = old.get("account") == account and any(
                c["id"] == old.get("calendarId") for c in calendars
            )
            select(s, calendars, old["calendarId"] if same_target else account)
            # Keep a readable, explicitly stale projection until a full feed
            # succeeds. Never carry it across accounts or access role changes.
            retain = same_target and old.get("role") == s["role"]
            if retain:
                for key in ("lastSync", "coverage", "window", "requested", "servicing"):
                    if key in old:
                        s[key] = old[key]
            # A crash between credential and DB publication must never bind the
            # new account to an old projection. Check the primary on every sync.
            token["account"] = account
            with authorization_stage("credential_store"):
                self.auth.save(token)
            with authorization_stage("state_store"), self.store.connect(write=True) as db:
                if not retain:
                    cache.clear(db)
                cache.save(db, s)
            self.wake.set()

    def connected(self, s):
        if not s.get("account"):
            raise Failure("unconnected")
        if self.auth.load().get("account") != s["account"]:
            raise Failure("account_changed")

    def configure(self, action, body):
        with self.lock:
            if action == "connect":
                self.auth.start(self.accepted)
            elif action == "disconnect":
                self.auth.disconnect()
                with self.store.connect(write=True) as db:
                    cache.clear(db)
                    db.execute("DELETE FROM schedule_google_state")
            elif action == "preferences":
                s = self.read()
                self.connected(s)
                minutes = body.get("intervalMinutes", s["intervalMinutes"])
                reminders = body.get("desktopReminders", s["desktopReminders"])
                if type(minutes) != int or minutes < 1 or minutes > 1440 or type(reminders) != bool:
                    raise Failure("invalid_preferences")
                calendar = body.get("calendarId", s["calendarId"])
                changed = calendar != s["calendarId"]
                select(s, s["calendars"], calendar)
                s.update(intervalMinutes=minutes, desktopReminders=reminders)
                if s["status"] == "synced" or changed:
                    s["status"] = "pending"
                    s.pop("syncFailure", None)
                with self.store.connect(write=True) as db:
                    if changed:
                        cache.clear(db)
                        for key in ("token", "lastSync", "coverage"):
                            s.pop(key, None)
                    if not reminders and not changed:
                        db.execute(
                            """UPDATE schedule_occurrences SET payload=json_set(payload,'$.notification.enabled',json('false'))
                            WHERE item_id GLOB 'google-*' AND json_extract(payload,'$.localSource') IS NULL
                            AND json_extract(payload,'$.notification.enabled')=1"""
                        )
                        db.execute(
                            """UPDATE schedule_notification_deliveries
                            SET state=CASE WHEN state='dispatching' THEN 'unknown' ELSE 'cancelled' END
                            WHERE item_id IN (SELECT id FROM schedule_items WHERE id GLOB 'google-*'
                            AND json_extract(payload,'$.localSource') IS NULL)
                            AND state IN ('pending','ready','claimed','dispatching','snoozed','suppressed')"""
                        )
                        s.pop("projectionConfig", None)
                    cache.save(db, s)
                self.wake.set()
            else:
                raise Failure("unknown_action")
        return self.status()

    def request_window(self, start, end, *, force=False, foreground=True):
        if day(start) >= day(end):
            raise Failure("invalid_range")
        window = [start, end]
        current = self.read()
        if not current.get("account") or (not force and foreground and current.get("window") == window):
            return False
        if (
            not force
            and not foreground
            and self.status(current)["status"] == "synced"
            and any(a <= start and b >= end for a, b in current.get("coverage", []))
        ):
            return False
        with self.store.connect(write=True) as db:
            s = cache.state(db)
            if not s.get("account"):
                return False
            requests = s.setdefault("requested", [])
            if foreground:
                s["window"] = window
            if window not in requests:
                requests.append(window)
            # Queuing another view cannot resolve a failed sync.
            if s["status"] == "synced":
                s["status"] = "pending"
            cache.save(db, s)
        self.wake.set()
        return True

    def feed(self, s, token):
        params = {"singleEvents": "false", "showDeleted": "true"}
        if token:
            params["syncToken"] = token
        changes = {}
        final = None
        for page in self.google.pages(self.google.events(s["calendarId"]), params):
            if self.stop_event.is_set():
                raise Failure("stopping")
            for e in page.get("items", []):
                changes[e["id"]] = compact(e)
            final = page.get("nextSyncToken") if not page.get("nextPageToken") else None
        if not final:
            raise Failure("incomplete_sync")
        return changes, final

    def expanded(self, s):
        # Google expands infinite rules and moved exceptions. Refresh the visible
        # range as well as a rolling reminder window, independently of syncToken.
        today = datetime.now(zone(self.timezone)).date()
        windows = [[(today - timedelta(days=2)).isoformat(), (today + timedelta(days=32)).isoformat()]]
        if s.get("window") and s["window"] not in windows:
            windows.append(s["window"])
        for window in s.get("servicing", []):
            if window not in windows:
                windows.append(window)
        instances = {}
        for start, end in windows:
            params = dict(
                singleEvents="true",
                showDeleted="false",
                timeMin=(day(start) - timedelta(days=1)).isoformat() + "T00:00:00Z",
                timeMax=(day(end) + timedelta(days=1)).isoformat() + "T00:00:00Z",
            )
            for page in self.google.pages(self.google.events(s["calendarId"]), params):
                if self.stop_event.is_set():
                    raise Failure("stopping")
                for e in page.get("items", []):
                    if e.get("recurringEventId") and e.get("status") != "cancelled":
                        instances[e["id"]] = compact(e)
        return instances, windows

    @staticmethod
    def _project_feed(db, s, token, changes, instances):
        # The token covers single events. Expanded recurrence membership is a
        # separate moving window, even when the feed itself has no changes.
        config = cache.digest([s[k] for k in ("account","calendarId","timezone","role","desktopReminders")])
        rebuild = not token or config != s.get("projectionConfig")
        if not token:
            db.execute("DELETE FROM schedule_google_events")
        singles = {}
        retire = set()
        for key, event in changes.items():
            if event.get("status") == "cancelled":
                db.execute("DELETE FROM schedule_google_events WHERE id=?", (key,))
            else:
                db.execute("""INSERT INTO schedule_google_events VALUES(?,?)
                    ON CONFLICT(id) DO UPDATE SET payload=excluded.payload
                    WHERE payload IS NOT excluded.payload""", (key, encoded(event)))
                if not event.get("recurrence") and not event.get("recurringEventId"):
                    singles[key] = event
                    continue
            retire.add(cache.projection_key(s, key))
        if rebuild:
            singles = {}
            for row in db.execute("SELECT payload FROM schedule_google_events"):
                event = json.loads(row[0])
                if not event.get("recurrence") and not event.get("recurringEventId"):
                    singles[event["id"]] = event
        else:
            # Local bindings and pending readbacks can change independently of
            # the Google token. Resolve only those events from the durable feed.
            for row in db.execute("""SELECT payload FROM schedule_google_events WHERE id IN (
                    SELECT remote FROM schedule_transfers WHERE account=? AND calendar=?
                    UNION SELECT json_extract(payload,'$.eventId') FROM schedule_google_operations
                    WHERE json_extract(payload,'$.projection')='pending' AND json_extract(payload,'$.account')=?
                    AND json_extract(payload,'$.calendarId')=?)""", (s["account"], s["calendarId"])*2):
                event = json.loads(row[0])
                if not event.get("recurrence") and not event.get("recurringEventId"):
                    singles[event["id"]] = event
        prior = "SELECT id FROM schedule_items WHERE id GLOB 'google-*' AND cancelled=0"
        if not rebuild:
            prior += " AND json_extract(payload,'$.google.seriesId') IS NOT NULL"
        retire.update(row[0] for row in db.execute(prior))
        for group in (singles, instances):
            for event in group.values():
                retire.discard(cache.project(db, s, event))
        for key in retire:
            cache.retire(db, key)
        s["projectionConfig"] = config

    def sync(self, *, recover=False):
        with self.lock:
            s = self.read()
            if not s.get("account"):
                return self.status()
            self.busy = True
            try:
                with self.store.connect(write=True) as db:
                    s = cache.state(db)
                    s["servicing"] = s.get("servicing", []) + [
                        w for w in s.pop("requested", []) if w not in s.get("servicing", [])
                    ]
                    s["syncStarted"] = now()
                    cache.save(db, s)
                self.connected(s)
                calendars = self.google.calendars()
                if primary(calendars) != s["account"]:
                    raise Failure("account_changed")
                select(s, calendars, s["calendarId"])
                if recover:
                    self.recover(s)
                    transfer.process(self, s)
                token = s.get("token")
                try:
                    changes, final = self.feed(s, token)
                except Failure as exc:
                    if not token or exc.status != 410:
                        raise
                    token = None
                    changes, final = self.feed(s, None)
                instances, windows = self.expanded(s)
                with self.store.connect(write=True) as db:
                    self._project_feed(db, s, token, changes, instances)
                    db.execute(
                        """UPDATE schedule_google_operations SET payload=json_set(payload,'$.projection','current')
                        WHERE json_extract(payload,'$.account')=? AND json_extract(payload,'$.calendarId')=?
                        AND json_extract(payload,'$.projection')='pending'""",
                        (s["account"], s["calendarId"]),
                    )
                    transfer.finish(db, s)
                    current = cache.state(db)
                    s.update(status="synced", lastSync=now(), token=final, coverage=windows)
                    s.pop("syncFailure", None)
                    s.pop("servicing", None)
                    if current.get("window"):
                        s["window"] = current["window"]
                    if current.get("requested"):
                        s.update(requested=current["requested"], status="pending")
                    cache.save(db, s)
            except Exception as exc:
                with self.store.connect(write=True) as db:
                    failed = cache.state(db)
                    failed["status"] = error(exc)
                    failed.pop("syncFailure", None)
                    if isinstance(exc, Failure) and exc.stage == "token_refresh":
                        detail = diagnostic(exc)
                        failed["syncFailure"] = {k: detail[k] for k in ("stage", "httpStatus", "reason")}
                    if failed["status"] in ("account_changed", "calendar_access_lost"):
                        cache.clear(db)
                        failed.pop("token", None)
                        failed.pop("coverage", None)
                    cache.save(db, failed)
            finally:
                self.busy = False
            return self.status()

    def get(self, body):
        with self.lock:
            s = self.read()
            self.target(s, body)
            return cache.public(s, self.google.get(s["calendarId"], body["eventId"]))

    def target(self, s, body):
        self.connected(s)
        if any(body.get(k) != s[k] for k in ("account", "calendarId")):
            raise Failure("calendar_changed")

    def record(self, op):
        with self.store.connect() as db:
            row = db.execute("SELECT payload FROM schedule_google_operations WHERE id=?", (op,)).fetchone()
            return json.loads(row[0]) if row else None

    def persist(self, r):
        with self.store.connect(write=True) as db:
            db.execute(
                "INSERT OR REPLACE INTO schedule_google_operations VALUES(?,?,?)",
                (r["operationId"], r["digest"], encoded(r)),
            )

    @staticmethod
    def receipt(r):
        return {k: v for k, v in r.items() if k not in ("marker", "changes", "payload", "approvedRequest")}

    def recover(self, s):
        with self.store.connect() as db:
            managed = set()
            for row in db.execute("SELECT payload FROM schedule_transfers"):
                mapping = json.loads(row[0])
                managed.add(mapping["operationId"])
                managed.update(x["operationId"] for x in mapping["steps"].values())
            pending = [
                json.loads(x[0])
                for x in db.execute(
                    "SELECT payload FROM schedule_google_operations WHERE json_extract(payload,'$.state') IN ('unknown','accepted','queued','retryable')"
                )
            ]
        for r in pending:
            if self.stop_event.is_set():
                return
            if r["operationId"] not in managed and all(r[k] == s[k] for k in ("account", "calendarId")):
                self.resume(r)

    def lookup(self, op):
        with self.lock:
            r = self.record(op)
            if not r:
                raise Failure("operation_not_found")
            s = self.read()
            if r["state"] not in ("unknown", "accepted") or any(
                r[k] != s.get(k) for k in ("account", "calendarId")
            ):
                return self.receipt(r)
            self.target(s, r)
            if r["state"] in ("unknown", "accepted"):
                self.reconcile(r, s)
            return self.receipt(r)

    def reconcile(self, r, s):
        # A matching title/time alone is not attribution. Only our marker or
        # the original successful HTTP response proves this operation.
        try:
            r.pop("missingStatus", None)
            event = self.google.get(r["calendarId"], r["eventId"])
        except Failure as exc:
            if exc.status not in (404, 410):
                r["readback"] = exc.code
                self.persist(r)
                return
            r["missingStatus"] = exc.status
            event = None
        absent = not event or event.get("status") == "cancelled"
        marked = (
            not absent
            and event.get("extendedProperties", {}).get("private", {}).get("kuroOperation") == r["marker"]
        )
        r["readback"] = "absent" if absent else "present"
        if not absent:
            r["event"] = cache.public(s, event)
        if r["action"] == "cancel":
            r["stateMatches"] = absent
        else:
            r["stateMatches"] = not absent and matches(event, r["changes"])
        if r["state"] == "accepted" or marked:
            r.update(state="applied", applied=True, reason="confirmed")
        r["projection"] = "pending"
        self.persist(r)
        try:
            with self.store.connect(write=True) as db:
                if absent and r["action"] == "cancel":
                    for row in db.execute(
                        "SELECT id,payload FROM schedule_items WHERE id GLOB 'google-*' AND cancelled=0"
                    ).fetchall():
                        g = json.loads(row["payload"])["google"]
                        if r["eventId"] in (g["eventId"], g.get("seriesId")):
                            cache.retire(db, row["id"])
                elif not absent and not event.get("recurrence"):
                    cache.project(db, s, event)
                else:
                    return event
            r["projection"] = "current"
            self.persist(r)
        except Exception:
            r["projection"] = "pending"
        return event

    def dispatch(self, r, s, *, resuming=False):
        # Commit intent before HTTP. A repeated request always uses the same
        # insert ID or original conditional validator, never a fresh ETag.
        if resuming:
            with self.store.connect() as db:
                valid = transfer.approved_source(db, r["operationId"])
            if not valid:
                r.update(reason="source_changed")
                self.persist(r)
                return self.receipt(r)
        try:
            self.google.write(r["calendarId"], r["eventId"], r["action"], r["payload"], r["etag"])
            r.update(state="accepted", dispatched=True, applied=True, reason="readback_pending")
        except Failure as exc:
            r["reason"] = exc.code
            if not resuming and 400 <= exc.status < 500 and exc.status not in (408, 409):
                if exc.code in ("rate_limited", "authorization_expired"):
                    r.update(state="retryable", applied=False, dispatched=True, retryAt=exc.retry_at)
                else:
                    r.update(state="failed", applied=False, dispatched=True)
        self.persist(r)
        if r["state"] not in ("failed", "retryable"):
            try:
                self.reconcile(r, s)
            finally:
                if not self.busy:
                    with self.store.connect(write=True) as db:
                        pending = cache.state(db)
                        pending["status"] = "pending"
                        cache.save(db, pending)
                    self.wake.set()
        return self.receipt(r)

    def resume(self, r):
        s = self.read()
        if r.get("retryAt", 0) > time.time():
            return self.receipt(r)
        if r["state"] in ("queued", "retryable"):
            if (s.get("account"), s.get("calendarId")) != (r["account"], r["calendarId"]):
                return self.receipt(r)
            return self.send_queued(r, s)
        if r["state"] not in ("unknown", "accepted"):
            return self.receipt(r)
        self.target(s, r)
        if r["state"] in ("unknown", "accepted"):
            current = self.reconcile(r, s)
            if (
                r["state"] == "unknown"
                and "payload" in r
                and s["role"] in ("owner", "writer")
                and (
                    (
                        r["action"] == "create"
                        and r.get("readback") == "absent"
                        and r.get("missingStatus") == 404
                        and "event" not in r
                        and r.get("reason") != "duplicate"
                    )
                    or (current and current.get("etag") == r["etag"] and r["etag"])
                )
            ):
                return self.dispatch(r, s, resuming=True)
        return self.receipt(r)

    def mutate(self, body):
        if set(body) - {
            "operationId",
            "action",
            "account",
            "calendarId",
            "eventId",
            "etag",
            "scope",
            "originalStartTime",
            "draftId",
            "changes",
            "confirmed",
        }:
            raise Failure("invalid_fields")
        if body.get("confirmed") is not True:
            raise Failure("confirmation_required")
        op = str(uuid.UUID(body["operationId"]))
        digest = cache.digest(body)
        with self.lock:
            previous = self.record(op)
            if previous:
                if previous["digest"] != digest:
                    raise Failure("operation_id_conflict")
                return dict(self.resume(previous), replayed=True)
            s = self.read()
            action = body["action"]
            if action not in ("create", "update", "cancel"):
                raise Failure("invalid_action")
            changes = dict(body.get("changes", {}))
            for key in ("start", "end"):
                value = changes.get(key, {})
                if "local" in value:
                    wall = datetime.fromisoformat(value["local"])
                    if wall.tzinfo:
                        raise Failure("invalid_wall_time")
                    changes[key] = dict(
                        dateTime=localize(wall, zone(value["timeZone"])).isoformat(),
                        timeZone=value["timeZone"],
                    )
            validate_changes(action, changes)
            scope = body.get("scope", "event")
            if scope == "future":
                raise Failure("future_scope_unsupported")
            if action == "update" and "recurrence" in changes and scope != "series":
                raise Failure("series_master_required")
            target = destination(s)
            account = body.get("account", target["account"])
            calendar = body.get("calendarId", target["calendarId"])
            if (account or calendar) and (account, calendar) != (target["account"], target["calendarId"]):
                raise Failure("calendar_changed")
            if action == "create":
                if scope != "event" or any(body.get(k) for k in ("eventId", "etag", "originalStartTime")):
                    raise Failure("invalid_create_target")
                event_id = cache.digest([account, calendar, op])
            else:
                event_id = body.get("eventId")
                if not account or not event_id or not body.get("etag"):
                    raise Failure("original_identity_required")
            draft = not account or not target["writable"]
            r = dict(
                operationId=op,
                digest=digest,
                action=action,
                account=account,
                calendarId=calendar,
                eventId=event_id,
                scope=scope,
                etag=body.get("etag"),
                originalStartTime=body.get("originalStartTime"),
                marker=uuid.uuid4().hex,
                changes=changes,
                approvedRequest=body,
                approvedAt=now(),
                state="draft" if draft else "queued",
                applied=False,
                dispatched=False,
                reason=("awaiting_connection" if not account else "read_only_calendar")
                if draft
                else "not_dispatched",
                replayed=False,
            )
            if body.get("draftId"):
                old = self.record(body["draftId"])
                if not old or old["state"] != "draft" or old["action"] != action:
                    raise Failure("draft_changed")
                old.update(state="withdrawn", reason="superseded", replacement=op)
                with self.store.connect(write=True) as db:
                    for entry in (old, r):
                        db.execute(
                            "INSERT OR REPLACE INTO schedule_google_operations VALUES(?,?,?)",
                            (entry["operationId"], entry["digest"], encoded(entry)),
                        )
            else:
                self.persist(r)
            if draft:
                return self.receipt(r)
            return self.send_queued(r, s)

    def send_queued(self, r, s):
        # Only read-only preflight may run before durable dispatch intent.
        try:
            if (
                cache.digest(r["approvedRequest"]) != r["digest"]
                or r["approvedRequest"].get("confirmed") is not True
            ):
                raise Failure("approval_mismatch")
            self.target(s, r)
            calendars = self.google.calendars()
            if primary(calendars) != s["account"]:
                raise Failure("account_changed")
            select(s, calendars, r["calendarId"])
            if s["role"] not in ("owner", "writer"):
                raise Failure("read_only_calendar")
            payload = dict(r["changes"])
            private = {}
            if r["action"] == "create":
                payload["id"] = r["eventId"]
            else:
                current = self.google.get(r["calendarId"], r["eventId"])
                expected = (
                    "instance"
                    if current.get("recurringEventId")
                    else "series"
                    if current.get("recurrence")
                    else "event"
                )
                supplied, original = r.get("originalStartTime"), current.get("originalStartTime")
                same = supplied == original or (
                    isinstance(supplied, dict)
                    and isinstance(original, dict)
                    and matches({"start": original}, {"start": supplied})
                )
                if r["scope"] != expected or not same:
                    raise Failure("scope_mismatch")
                if not cache.capabilities(s, current)["cancel" if r["action"] == "cancel" else "edit"]:
                    raise Failure("event_operation_unsupported")
                if current.get("etag") != r["etag"]:
                    raise Failure("etag_conflict")
                private = current.get("extendedProperties", {}).get("private", {})
            if r["action"] != "cancel":
                payload["extendedProperties"] = {"private": dict(private, kuroOperation=r["marker"])}
        except Failure as exc:
            transient = exc.status >= 500 or exc.code in (
                "transport_or_response_unknown",
                "rate_limited",
                "authorization_expired",
                "credential_unavailable",
                "unconnected",
            )
            r.update(reason=exc.code, retryAt=exc.retry_at, state=r["state"] if transient else "failed")
            self.persist(r)
            return self.receipt(r)
        with self.store.connect(write=True) as db:
            if not transfer.approved_source(db, r["operationId"]):
                r.update(state="failed", reason="source_changed", applied=False)
                db.execute(
                    "UPDATE schedule_google_operations SET payload=? WHERE id=?",
                    (encoded(r), r["operationId"]),
                )
                return self.receipt(r)
            r.update(
                payload=payload,
                state="unknown",
                applied=None,
                dispatched=None,
                reason="dispatch_pending_or_unknown",
            )
            db.execute(
                "UPDATE schedule_google_operations SET payload=? WHERE id=?", (encoded(r), r["operationId"])
            )
        return self.dispatch(r, s)

    def withdraw(self, body):
        if body.get("confirmed") is not True:
            raise Failure("confirmation_required")
        with self.lock:
            r = self.record(body["operationId"])
            if r and r["state"] == "withdrawn":
                return self.receipt(r)
            if not r or r["state"] not in ("draft", "queued", "retryable"):
                raise Failure("cannot_withdraw")
            r.update(
                state="withdrawn",
                reason="withdrawn_after_rejection"
                if r["state"] == "retryable"
                else "withdrawn_before_dispatch",
                applied=False,
            )
            self.persist(r)
            return self.receipt(r)

    def command(self, body):
        try:
            action = body["action"]
            if action in ("transfer", "rollback", "withdraw") and body.get("confirmed") is not True:
                raise Failure("confirmation_required")
            if action == "preview":
                result = transfer.preview(self)
            elif action == "transfer":
                result = transfer.submit(self, body)
            elif action in ("compare", "rollback"):
                result = transfer.compare(self, body["source"], rollback=action == "rollback")
            elif action == "withdraw":
                result = self.withdraw(body)
            elif action in ("connect", "disconnect", "preferences"):
                if body.get("confirmed") is not True:
                    raise Failure("confirmation_required")
                result = self.configure(action, body)
            elif action in ("window", "refresh"):
                self.request_window(
                    body["start"],
                    body["end"],
                    force=action == "refresh",
                    foreground=body.get("foreground", True),
                )
                result = self.status()
            elif action == "sync":
                if "start" in body or "end" in body:
                    self.request_window(body["start"], body["end"])
                result = self.sync()
            elif action == "get":
                result = self.get(body)
            elif action == "receipt":
                result = self.lookup(str(uuid.UUID(body["operationId"])))
            else:
                result = self.mutate(body)
            return {"calendar": result}
        except (KeyError, TypeError, ValueError, AttributeError):
            return {"calendar": {"state": "failed", "reason": "invalid_arguments"}}
        except Failure as exc:
            return {"calendar": {"state": "failed", "reason": exc.code}}


def validate_changes(action, changes):
    if not isinstance(changes, dict) or set(changes) - {
        "summary",
        "description",
        "location",
        "start",
        "end",
        "colorId",
        "eventLabelId",
        "recurrence",
    }:
        raise Failure("unsupported_fields")
    if action == "cancel":
        if changes:
            raise Failure("invalid_cancel")
        return
    if not changes or ("colorId" in changes and "eventLabelId" in changes):
        raise Failure("invalid_changes")
    if action == "create" and (not changes.get("summary") or not changes.get("start")):
        raise Failure("title_and_time_required")
    rules = changes.get("recurrence", [])
    if not isinstance(rules, list) or any(
        not isinstance(line, str) or not line.strip() or "\n" in line or "\r" in line for line in rules
    ):
        raise Failure("invalid_recurrence")
    if "start" in changes or "end" in changes:
        a, b = changes["start"], changes["end"]
        if "date" in a:
            valid = set(a) == set(b) == {"date"} and day(a["date"]) < day(b["date"])
        else:
            valid = aware(a["dateTime"]) < aware(b["dateTime"])
            for value in (a, b):
                if value.get("timeZone"):
                    zone(value["timeZone"])
                elif changes.get("recurrence"):
                    raise Failure("series_timezone_required")
        if not valid:
            raise Failure("invalid_interval")
