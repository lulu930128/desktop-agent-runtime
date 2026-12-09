import os, unittest, uuid
from types import SimpleNamespace as NS
from unittest.mock import patch
from urllib.error import HTTPError
from calendar_fixture import Fixture, TARGET, DATES, create
from kuro_core import calendar_store as store
from kuro_launcher.core_runtime import CoreRuntime
from kuro_launcher.qt_controller import QtLauncherController
from kuro_launcher.qt_web_adapter import QtOwnerAdapter
from kuro_launcher.qt_web_protocol import RequestBroker, CONTRACT
import json
from pathlib import Path


def change(event, action="update", **fields):
    return dict(
        **TARGET,
        action=action,
        eventId=event["eventId"],
        etag=event["etag"],
        operationId=str(uuid.uuid4()),
        changes=fields,
    )


class CalendarTests(Fixture, unittest.TestCase):
    def test_bridge_and_oauth(self):
        self.assertEqual(self.api()["calendar"]["status"], "unconnected")
        self.assertFalse(self.urls)
        cfg = NS(core_enabled=True, core_port=self.server.port, root=Path(__file__).resolve().parents[1])
        core = CoreRuntime(cfg, None)
        core.token, core.instance, core.proc = "s" * 40, "test", NS(popen=NS(pid=os.getpid()))
        controller = object.__new__(QtLauncherController)
        controller.core_runtime = core
        chat = NS(
            active_project_id="",
            effective_model="",
            thinking_power="",
            connected=False,
            conf_uid="",
            conf_name="",
            current_history_uid="",
            current_history_title="",
            history_ready=True,
            history_identity=lambda: ("client", "actor", "context", "history"),
        )
        adapter = QtOwnerAdapter(controller, chat, lambda work, done: done(work()), window_action=None)
        responses = []
        approve = False
        broker = RequestBroker(adapter, lambda *_: approve, responses.append)

        def send(body, action="calendar"):
            broker.submit(
                json.dumps(
                    dict(
                        contract=CONTRACT,
                        id=uuid.uuid4().hex,
                        expected=adapter.identity(),
                        method="schedule",
                        payload=dict(action=action, payload=body),
                    )
                )
            )
            return responses[-1]["result"]

        self.assertEqual(send(dict(action="sync"))["calendar"]["status"], "unconnected")
        from datetime import date, timedelta

        day = date.today() + timedelta(days=45)
        self.api(
            dict(
                action="create",
                confirmed=True,
                idempotencyKey="future",
                item=dict(
                    title="future study",
                    kind="study",
                    timezone="UTC",
                    allDay=True,
                    start=str(day),
                    end=str(day + timedelta(days=1)),
                    recurrence=dict(frequency="daily"),
                ),
            ),
            "mutate",
        )
        import time

        window = dict(start=str(day), end=str(day + timedelta(days=1)))
        self.assertTrue(send(dict(action="refresh", **window))["ok"])
        deadline = time.monotonic() + 5
        while True:
            view = send(dict(**window, timezone="UTC"), "view")
            if view["items"] or time.monotonic() >= deadline:
                break
            time.sleep(0.02)
        self.assertEqual(view["items"][0]["item"]["title"], "future study")
        approve = True
        draft = create()
        draft.pop("account")
        draft.pop("calendarId")
        self.assertEqual(send(draft)["calendar"]["state"], "draft")
        approve = False
        self.connect()
        body = create()
        self.assertTrue(send(body)["cancelled"])
        self.assertFalse(self.writes)
        approve = True
        self.delay = 1.1
        result = send(body)
        self.assertTrue(result.get("ok"), result)
        self.assertTrue(result["calendar"]["applied"])
        self.assertEqual(
            send(dict(action="receipt", operationId=body["operationId"]))["calendar"]["event"]["title"],
            "test",
        )
        self.delay = 0
        lost = create()
        original = core.request

        def lose(route, payload=None):
            result = original(route, payload)
            if (
                payload
                and payload.get("operationId") == lost["operationId"]
                and payload.get("action") == "create"
            ):
                raise TimeoutError()
            return result

        with patch.object(core, "request", lose):
            self.assertTrue(send(lost)["unknownResult"])
        send(dict(action="receipt", operationId=body["operationId"]))
        self.assertEqual(send(create())["error"], "busy_or_unknown_result")
        self.assertTrue(send(dict(action="receipt", operationId=lost["operationId"]))["calendar"]["applied"])
        self.assertTrue(send(create())["calendar"]["applied"])
        # Let the real owner finish and hold only its bridge completion past expiry.
        late = []
        timed = create()
        broker.clock = lambda: 0
        adapter.run_worker = lambda work, done: late.append((done, work()))
        broker.submit(
            json.dumps(
                dict(
                    contract=CONTRACT,
                    id="timeout",
                    expected=adapter.identity(),
                    method="schedule",
                    payload=dict(action="calendar", payload=timed),
                )
            )
        )
        broker.clock = lambda: 80
        broker.expire()
        self.assertTrue(broker.uncertain)
        adapter.run_worker = lambda work, done: done(work())
        self.assertTrue(send(dict(action="receipt", operationId=timed["operationId"]))["calendar"]["applied"])
        late[0][0](late[0][1])
        self.assertFalse(broker.uncertain)
        self.assertTrue(send(create())["calendar"]["applied"])

        from kuro_core.calendar_transfer import transition_days

        tracked = dict(
            title="qt tracked",
            kind="event",
            timezone="America/New_York",
            allDay=False,
            start="2026-09-14T09:00:00-04:00",
            end="2026-09-14T10:00:00-04:00",
            trackCompletion=True,
            recurrence={"frequency": "weekly", "weekdays": [0]},
        )
        self.assertTrue(send(dict(action="create", item=tracked, idempotencyKey="qt-local"), "mutate")["ok"])
        transition_days.cache_clear()
        t = time.perf_counter()
        preview = send(dict(action="preview"))["calendar"]
        print("preview ms Qt cold", round(1000 * (time.perf_counter() - t)))
        source = next(r for r in preview["items"] if r["title"] == "qt tracked")
        self.assertEqual(source["state"], "eligible")
        self.assertEqual(
            send(dict(action="transfer", selected={source["source"]: source["manifest"]}, **TARGET))[
                "calendar"
            ]["state"],
            "submitted",
        )
        self.oracle = True
        self.cal.request_window("2026-09-14", "2026-09-15")
        self.cal.sync(recover=True)
        query = dict(start="2026-09-14", end="2026-09-15", timezone="UTC")
        before = len(self.writes)
        for action, state in [("complete", "completed"), ("skip", "skipped"), ("reopen", "pending")]:
            row = send(query, "view")["items"][0]
            self.assertEqual(row["source"], "google")
            self.assertTrue(
                send(
                    dict(
                        action=action,
                        scope="this",
                        id=row["scheduleId"],
                        expectedRevision=row["revision"],
                        occurrenceDate=row["occurrenceDate"],
                        idempotencyKey=str(uuid.uuid4()),
                    ),
                    "mutate",
                )["ok"]
            )
            self.assertEqual(send(query, "view")["items"][0]["state"], state)
        self.assertEqual(len(self.writes), before)

    def test_callback_diagnostics(self):
        from kuro_launcher.qt_control import calendar_status

        info = {
            "@type": "type.googleapis.com/google.rpc.ErrorInfo",
            "domain": "googleapis.com",
            "reason": "SERVICE_DISABLED",
        }
        for stage, legacy, details, code, reason in [
            ("calendar_list", "accessNotConfigured", [info], "api_disabled", "SERVICE_DISABLED"),
            ("calendar_list", "accessNotConfigured", [], "api_not_configured", "accessNotConfigured"),
            ("calendar_list", "private-value", [dict(info, domain="other")], "google_forbidden", None),
            ("calendar_list", "private-value", [{**info, "@type": "other"}], "google_forbidden", None),
            ("calendar_list", "userRateLimitExceeded", [], "rate_limited", "userRateLimitExceeded"),
            ("calendar_list", "forbiddenForNonOrganizer", [], "not_organizer", "forbiddenForNonOrganizer"),
            ("token_exchange", "private-value", [], "google_forbidden", None),
        ]:
            with self.subTest(stage=stage, code=code):
                response = dict(
                    error=dict(
                        message="private-value https://invalid.test/?code=fixture",
                        errors=[None, dict(reason=legacy)],
                        details=details,
                    )
                )
                self.token_failure = response if stage == "token_exchange" else None
                self.list_failure = response if stage == "calendar_list" else None
                with self.assertRaises(HTTPError) as caught:
                    self.connect()
                with caught.exception as error:
                    self.assertEqual(error.code, 400)
                    self.assertEqual(error.headers["Cache-Control"], "no-store")
                    page = error.read().decode()
                status = self.api()["calendar"]
                self.assertEqual(status["status"], "unconnected")
                self.assertFalse(status["credentialPresent"])
                self.assertEqual(status["authorization"], code)
                detail = status["authorizationFailure"]
                self.assertEqual(
                    (detail["stage"], detail["httpStatus"], detail["reason"]), (stage, 403, reason)
                )
                self.assertIn(detail["summary"], page)
                self.assertIn(stage, page)
                self.assertIn("403", page)
                self.assertEqual("服務未啟用" in page, code == "api_disabled")
                self.assertEqual(self.view()["calendar"]["authorizationFailure"], detail)
                cli = calendar_status(
                    dict(
                        status,
                        account="private-value",
                        authorizationFailure={**detail, "raw": "private-value"},
                    )
                )
                self.assertEqual(cli["authorizationFailure"], detail)
                for secret in ("private-value", "fixture", "code=", "https://", self.urls[-1]):
                    self.assertNotIn(secret, page + json.dumps(cli))
        self.token_failure = self.list_failure = None
        self.connect()
        status = self.api()["calendar"]
        self.assertTrue(status["credentialPresent"])
        self.assertFalse(status.get("authorizationFailure"))
        self.assertFalse(status.get("authorization"))

    def test_callback_local_failure_is_redacted(self):
        with patch.object(self.cal.auth, "save", side_effect=OSError("private-value")):
            with self.assertRaises(HTTPError) as caught:
                self.connect()
            with caught.exception as error:
                page = error.read().decode()
        status = self.api()["calendar"]
        self.assertEqual(status["status"], "unconnected")
        self.assertFalse(status["credentialPresent"])
        self.assertEqual(status["authorization"], "authorization_failed")
        self.assertEqual(status["authorizationFailure"]["stage"], "credential_store")
        self.assertIsNone(status["authorizationFailure"]["httpStatus"])
        self.assertIn("credential_store", page)
        self.assertNotIn("private-value", page + json.dumps(status))

    def test_scopes_and_refresh(self):
        self.scopes = ""
        with self.assertRaises(HTTPError):
            self.connect()
        self.assertEqual(self.api()["calendar"]["authorization"], "missing_scope")
        self.assertFalse(self.cal.auth.file.exists())
        from kuro_core.calendar_google import SCOPES

        self.scopes = " ".join(SCOPES)
        self.connect()
        self.expire = True
        self.assertEqual(self.cmd(action="sync")["status"], "synced")
        self.assertEqual(self.refresh, 1)
        for reason, expected in [
            ("rateLimitExceeded", "rate_limited"),
            ("userRateLimitExceeded", "rate_limited"),
            ("forbiddenForNonOrganizer", "not_organizer"),
        ]:
            self.forbid = reason
            self.assertEqual(self.cmd(action="sync")["status"], expected)
        self.forbid = None
        self.invalid = self.expire = True
        self.assertEqual(self.cmd(action="sync")["status"], "authorization_expired")
        self.assertEqual(self.cmd(action="disconnect")["status"], "unconnected")

    def test_crud(self):
        self.connect()
        body = create()
        self.drop = True
        r = self.cmd(**body)
        self.assertTrue(r["applied"], r)
        self.assertRegex(r["eventId"], "^[a-v0-9]+$")
        self.assertTrue(self.cmd(**body)["replayed"])
        self.assertEqual(len(self.writes), 1)
        self.drop = False
        event = self.events[self.primary][r["eventId"]]
        event.update(
            attendees=[{"self": True}], organizer={"self": True}, guestsCanModify=False, location="keep"
        )
        self.conflict = True
        self.assertEqual(self.cmd(**change(r["event"], summary="new"))["reason"], "etag_conflict")
        self.conflict = False
        updated = self.cmd(**change(r["event"], summary="new", colorId="2"))
        self.assertTrue(updated["stateMatches"])
        method, key, data, q, etag = self.writes[-1]
        self.assertEqual((method, etag, q["eventLabelVersion"]), ("PATCH", event["etag"], "0"))
        self.assertNotIn("attendees", data)
        self.assertEqual(updated["event"]["location"], "keep")
        self.assertEqual(self.writes[0][3]["eventLabelVersion"], "1")
        self.assertEqual(self.cmd(**change(r["event"], summary="old"))["reason"], "etag_conflict")
        self.assertTrue(self.cmd(**change(updated["event"], "cancel"))["stateMatches"])
        self.assertFalse(self.view()["items"])

    def test_resume_and_projection(self):
        self.connect()
        body = create()
        with patch.object(self.cal, "dispatch", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                self.cal.mutate(dict(body, confirmed=True))
        self.assertEqual(self.cmd(action="receipt", operationId=body["operationId"])["state"], "unknown")
        self.assertFalse(self.writes)
        self.server.stop()
        self.boot()
        from kuro_core.calendar_service import Calendar
        import time

        Calendar.start(self.cal)
        deadline = time.monotonic() + 5
        while not self.writes and time.monotonic() < deadline:
            time.sleep(0.02)
        r = self.cmd(action="receipt", operationId=body["operationId"])
        self.assertTrue(r["applied"], r)
        self.assertEqual(len(self.writes), 1)
        self.cal.stop_event.set()
        self.cal.wake.set()
        self.cal.thread.join(5)
        self.cal.stop_event.clear()
        update = change(r["event"], summary="project")
        with patch.object(store, "project", side_effect=ValueError()):
            saved = self.cmd(**update)
        self.assertTrue(saved["applied"])
        self.assertEqual(saved["projection"], "pending")
        self.cmd(action="sync")
        self.assertEqual(
            self.cmd(action="receipt", operationId=update["operationId"])["projection"], "current"
        )
        self.drop = True
        deleted = self.cmd(**change(saved["event"], "cancel"))
        self.assertTrue(deleted["stateMatches"])
        self.assertIsNone(deleted["applied"])
        self.cmd(action="sync")
        self.assertEqual(len(self.writes), 3)

    def test_pages_and_isolation(self):
        self.connect()
        local = self.api(
            dict(
                action="create",
                confirmed=True,
                idempotencyKey="local",
                item=dict(kind="deadline", title="stay", timezone="UTC", allDay=True, due="2026-12-11"),
            ),
            "mutate",
        )
        events = self.events[self.primary]
        events["same"] = dict(id="same", etag="v", **DATES)
        self.assertEqual(self.cmd(action="sync")["status"], "synced")
        self.assertEqual(len(self.view()["items"]), 2)
        token = self.cal.read()["token"]
        self.incomplete = True
        self.assertEqual(self.cmd(action="sync")["status"], "incomplete_sync")
        self.assertEqual(self.cal.read()["token"], token)
        self.incomplete = False
        self.gone = True
        self.assertEqual(self.cmd(action="sync")["status"], "synced")
        for q in self.queries:
            if "syncToken" in q:
                self.assertLessEqual(set(q), {"singleEvents", "showDeleted", "syncToken", "pageToken"})
                self.assertEqual(q["showDeleted"], "true")

        def key():
            with self.cal.store.connect() as db:
                return db.execute(
                    "SELECT id FROM schedule_items WHERE id GLOB 'google-*' AND cancelled=0"
                ).fetchone()[0]

        a = key()
        self.events["other"] = events.copy()
        events["same"] = dict(id="same", status="cancelled")
        self.cmd(action="sync")
        self.assertEqual(len(self.view()["items"]), 1)
        self.cmd(action="preferences", calendarId="other")
        self.cmd(action="sync")
        self.assertNotEqual(a, key())
        self.assertEqual(self.api(route="item?id=" + local["id"])["item"]["title"], "stay")

    def test_capabilities_and_instance(self):
        self.connect()
        e = dict(
            id="instance",
            etag="1",
            recurringEventId="series",
            originalStartTime={"date": "2026-12-01"},
            **DATES,
        )
        self.events[self.primary]["instance"] = e
        self.cmd(action="sync")
        g = self.view()["items"][0]["item"]["google"]
        self.assertEqual(g["originalStartTime"], e["originalStartTime"])
        b = change(g, summary="move")
        self.assertEqual(self.cmd(**b)["reason"], "scope_mismatch")
        b["operationId"] = str(uuid.uuid4())
        self.assertTrue(self.cmd(**b, scope="instance", originalStartTime=e["originalStartTime"])["applied"])

        def cap(**kw):
            return store.capabilities(dict(role="owner"), dict(e, attendees=[{"self": True}], **kw))

        self.assertTrue(cap(organizer={"self": True}, guestsCanModify=False)["edit"])
        self.assertTrue(cap()["edit"])
        self.assertFalse(cap(organizer={"email": "other"})["edit"])
        self.assertTrue(cap(organizer={"self": False}, guestsCanModify=True)["edit"])
        self.assertFalse(cap(eventType="fromGmail")["edit"])
        self.assertFalse(cap(locked=True)["edit"])
        from kuro_core.calendar_service import matches

        self.assertTrue(
            matches(
                dict(start=dict(dateTime="2026-12-09T16:00:00Z", timeZone="Asia/Taipei")),
                dict(start=dict(dateTime="2026-12-10T00:00:00+08:00")),
            )
        )
        self.assertFalse(matches(DATES, dict(end={"date": "2026-12-11"})))

    def test_retry_pacing(self):
        self.connect()
        self.outage = True
        body = create()
        self.assertEqual(self.cmd(**body)["state"], "unknown")
        self.cal.wake.clear()
        self.cal.sync(recover=True)
        self.assertEqual(len(self.writes), 2)
        self.assertFalse(self.cal.wake.is_set())
        self.assertEqual(self.writes[0], self.writes[1])
        self.outage = False
        self.assertTrue(self.cmd(**body)["applied"])
        self.assertEqual(len({w[1] for w in self.writes}), 1)

    def test_series_patch(self):
        self.connect()
        events = self.events[self.primary]
        events["master"] = dict(id="master", etag="a", recurrence=["RRULE:FREQ=DAILY"], **DATES)
        events["instance"] = dict(
            id="instance", etag="b", recurringEventId="master", originalStartTime=DATES["start"], **DATES
        )
        rules = ["RRULE:FREQ=WEEKLY", "RDATE;VALUE=DATE:20261219", "EXDATE;VALUE=DATE:20261217"]
        body = dict(
            **TARGET,
            action="update",
            operationId=str(uuid.uuid4()),
            scope="series",
            eventId="master",
            etag="a",
            changes=dict(recurrence=rules),
        )
        self.assertEqual(
            self.cmd(
                **dict(body, scope="instance", eventId="instance", etag="b", originalStartTime=DATES["start"])
            )["reason"],
            "series_master_required",
        )
        self.conflict = True
        self.assertEqual(self.cmd(**body)["reason"], "etag_conflict")
        self.conflict = False
        self.assertTrue(self.cmd(**dict(body, operationId=str(uuid.uuid4())))["stateMatches"])
        self.assertEqual(self.writes[-1][2]["recurrence"], rules)
        self.assertNotIn("start", self.writes[-1][2])
        self.cmd(action="sync")
        self.assertEqual(self.view()["items"][0]["item"]["google"]["seriesId"], "master")
        self.events[self.primary].pop("instance")
        self.cmd(action="sync")
        self.assertFalse(self.view()["items"])

    def test_reminder_survives_refresh(self):
        self.connect()
        self.cmd(action="preferences", desktopReminders=True)
        events = self.events[self.primary]
        events["one"] = dict(
            id="one",
            etag="a",
            start=dict(dateTime="2099-01-01T10:10:00Z"),
            end=dict(dateTime="2099-01-02T11:00:00Z"),
        )
        notices = self.server.schedule.notifications
        now = "2099-01-01T10:00:00+00:00"

        def refresh():
            self.assertEqual(self.cmd(action="sync")["status"], "synced")
            notices.tick(now=now)

        def claim():
            return notices.action(dict(action="claim"), now=now)["delivery"]

        refresh()
        self.gone = True
        refresh()
        self.cmd(action="window", start="2099-01-01", end="2099-01-05")
        refresh()
        delivery = claim()
        self.assertIsNotNone(delivery)
        notices.action(dict(action="authorize", **delivery), now=now)
        notices.action(dict(action="ack", result="delivered", **delivery), now=now)
        self.gone = True
        refresh()
        self.assertIsNone(claim())
        events["two"] = dict(events["one"], id="two")
        refresh()
        pending = claim()
        events["two"] = dict(id="two", status="cancelled")
        refresh()
        from kuro_core.schedule_contract import ScheduleConflict

        with self.assertRaises(ScheduleConflict):
            notices.action(dict(action="authorize", **pending), now=now)
        self.assertIsNone(claim())

    def test_revision_inputs(self):
        from kuro_launcher.runtime_lifecycle import source_revision

        root = self.path.parent / "source"
        (root / "kuro_core").mkdir(parents=True)
        (root / "Open-LLM-VTuber/local_mcp").mkdir(parents=True)
        (root / "launcher_qt.py").touch()
        for path in (
            "kuro_core/calendar_service.py",
            "Open-LLM-VTuber/local_mcp/schedule_tools_server.py",
            "Open-LLM-VTuber/tool_catalog.json",
        ):
            before = source_revision(root)
            (root / path).write_text("changed")
            self.assertNotEqual(before, source_revision(root))
        before = source_revision(root)
        (root / "kuro_core/private.sqlite").touch()
        self.assertEqual(before, source_revision(root))

    def test_account_and_native_client_isolation(self):
        fallback = self.path.parent / "desktop.json"
        fallback.write_text(json.dumps(dict(installed=dict(client_id="fixture"))))
        with patch.dict(os.environ, KURO_CALENDAR_DESKTOP_CLIENT=str(fallback)):
            status = self.api()["calendar"]
            self.assertTrue(status["clientConfigured"])
            self.assertEqual(status["clientSource"], "mail_desktop_client")
            self.assertEqual(status["status"], "unconnected")
            self.assertFalse(self.urls)
        ids = []
        for account in ("primary-test", "another"):
            self.primary = account
            self.events[account] = {"same": dict(id="same", etag="v", **DATES)}
            self.connect()
            ids.append(self.view()["items"][0]["scheduleId"])
        self.assertNotEqual(*ids)
        self.assertEqual(self.cmd(**create())["reason"], "calendar_changed")

    def test_update_recovery_never_changes_validator(self):
        self.connect()
        r = self.cmd(**create())
        body = change(r["event"], summary="new")
        with patch.object(self.cal, "dispatch", side_effect=RuntimeError()):
            with self.assertRaises(RuntimeError):
                self.cal.mutate(dict(body, confirmed=True))
        event = self.events[self.primary][r["eventId"]]
        event.update(etag="concurrent", summary="new")
        self.cal.sync(recover=True)
        receipt = self.cmd(action="receipt", operationId=body["operationId"])
        self.assertTrue(receipt["stateMatches"])
        self.assertIsNone(receipt["applied"])
        self.assertEqual(len(self.writes), 1)
        self.assertNotIn("payload", receipt)
