"""Core P1. Synthetic grants, loopback Calendar and Hub responses only."""
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from calendar_fixture import Fixture
from kuro_core.calendar_google import Failure, provider_error
from kuro_core.hub_integration import PATHS, project_hub
from kuro_core.integrations import IntegrationRegistry
from kuro_core.today_capability import TodayCapability


class CalendarPI(Fixture, unittest.TestCase):
    def test_reconnect_same_account_keeps_selected_calendar_and_last_good_window(self):
        self.connect()
        self.cmd(action="preferences", calendarId="other")
        before = self.cmd(action="sync")
        self.assertEqual(before["calendarId"], "other")
        token = self.cal.auth.load()
        self.cal.auth.pending = "reconnect"
        self.cal.accepted("reconnect", token)
        self.cal.auth.pending = None
        self.offline = True
        failed = self.cmd(action="sync")
        self.assertTrue(failed["stale"])
        for key in ("calendarId", "coverage", "lastSync"):
            self.assertEqual(failed.get(key), before[key])

    def test_legacy_grant_binds_after_success_and_preserves_refresh_if_omitted(self):
        self.connect()
        auth = self.cal.auth
        legacy = auth.load()
        legacy.pop("clientBinding", None)
        legacy["expires"] = 0
        auth.save(legacy)
        with patch("kuro_core.calendar_google.request", return_value={"access_token": "next", "expires_in": 3600}) as send:
            self.assertEqual(auth.access(), "next")
            self.assertEqual(auth.access(), "next")
            send.assert_called_once()
        stored = auth.load()
        self.assertTrue(stored.get("clientBinding"))
        for key in ("refresh", "account", "scope"):
            self.assertEqual(stored[key], legacy[key])
        self.assertNotIn("clientBinding", json.dumps(self.cal.status()))

    def test_bound_refresh_follows_same_client_only(self):
        self.connect()
        auth = self.cal.auth
        original = auth.file.read_bytes()
        fallback = auth.folder / "shared.json"
        fallback.write_bytes(auth.client.read_bytes())
        auth.client.write_text(json.dumps({"installed": {"client_id": "replacement"}}))
        with self.assertRaises(Failure) as caught:
            auth.access(refresh=True)
        self.assertEqual(caught.exception.reason, "client_changed")
        self.assertEqual(self.refresh, 0)
        self.assertEqual(auth.file.read_bytes(), original)
        with patch.dict(os.environ, KURO_CALENDAR_DESKTOP_CLIENT=str(fallback)):
            auth.access(refresh=True)
            self.assertEqual(self.refresh, 1)
            self.assertEqual(self.cal.status()["clientSource"], "mail_desktop_client")

    def test_invalid_client_is_not_a_revoked_grant(self):
        for status in (400, 401):
            error = provider_error(status, "authorization_expired", b'{"error":"invalid_client"}')
            self.assertEqual(error.code, "desktop_client_required")

    def test_failed_refresh_preserves_window_and_diagnostic(self):
        from open_llm_vtuber.agent_workspace.web_calendar import _project
        self.connect()
        before = self.cal.read()
        self.invalid = self.expire = True
        failed = self.cmd(action="sync")
        self.assertEqual(failed["status"], "authorization_expired")
        self.cal.request_window("2026-12-28", "2026-12-30")
        agenda = self.api(route="agenda")
        self.assertEqual(agenda["coverage"], "incomplete")
        self.assertEqual(agenda["calendar"]["status"], "authorization_expired")
        self.assertEqual(agenda["calendar"]["syncFailure"]["reason"], "invalid_grant")
        projection = _project(self.view())
        calendar = projection["calendar"]
        self.assertEqual(calendar["lastSync"], before["lastSync"])
        self.assertEqual(calendar["coverage"], before["coverage"])
        self.assertEqual(calendar["syncFailure"]["stage"], "token_refresh")
        self.assertEqual(projection["startDate"], "2026-12-09")
        self.assertNotIn("primary-test", json.dumps(projection))
        self.invalid = False
        self.assertNotIn("syncFailure", self.cmd(action="sync"))


class HubPI(unittest.TestCase):
    def test_desktop_includes_rank_21_and_tail_but_full_hub_page_is_uncertain(self):
        now = datetime.now(timezone.utc)
        sources = IntegrationRegistry(hubs={"japanese_study": {"enabled": True}})
        hub = sources.readonly_sources["japanese_study"]
        self.addCleanup(hub.close)
        today = TodayCapability(sources, default_timezone="Asia/Taipei")
        def page(count, prefix):
            return dict(ok=True, as_of=now.isoformat(), count=count, items=[
                dict(item_id=f"{prefix}{i}", title=f"{prefix}{i}", due_at=now.isoformat())
                for i in range(count)])
        for due, plan in ((20, 0), (0, 20), (21, 0), (20, 21), (99, 99), (100, 0), (0, 100), (100, 100)):
            with self.subTest(due=due, plan=plan):
                hub.snapshot = ([dict(ok=True, summary=dict(items=dict(total=9999))),
                                 page(due, "d"), page(plan, "p")], now)
                data = today.read({"view": "desktop"})
                row = next(r for r in data["sourceOverview"] if r["sourceId"] == hub.source)
                self.assertEqual(data["complete"], max(due, plan) < 100)
                for key, count in (("due_reviews", due), ("plan", plan)):
                    self.assertEqual(row["studyPages"][key],
                                     {"returned": count, "limit": 100, "hasMore": None if count == 100 else False})
                self.assertEqual(len(data["items"]), due + plan)
                titles = {item["title"] for item in data["items"]}
                self.assertEqual(titles, {f"d{i}" for i in range(due)} | {f"p{i}" for i in range(plan)})
        self.assertEqual(len(PATHS), 4)
        self.assertTrue(all(path.endswith("?limit=100") for path in PATHS[2:]))
        with self.assertRaises(ValueError):
            project_hub(hub.source, [dict(ok=True, summary={}), page(101, "d"), page(0, "p")], now, now, 600)

    def test_english_summary_is_not_a_total_and_plan_duplicates_due(self):
        now = datetime.now(timezone.utc)
        item = dict(item_id="one", title="Example", due_at=now.isoformat())
        rows = [dict(ok=True, summary=dict(items=50, due_reviews=41)),
                dict(ok=True, count=1, items=[item]),
                dict(ok=True, count=1, items=[dict(item, reason="scheduled_review_due")])]
        sources = IntegrationRegistry(hubs={"english_study": {"enabled": True}})
        hub = sources.readonly_sources["english_study"]
        self.addCleanup(hub.close)
        hub.snapshot = (rows, now)
        view = TodayCapability(sources).read({"view": "desktop"})
        row = next(r for r in view["sourceOverview"] if r["sourceId"] == hub.source)
        self.assertEqual(row["freshness"], "unknown")
        self.assertNotIn("bounded_page_may_be_partial", row["limitations"])
        self.assertEqual(view["counts"]["duplicateSuppressed"], 1)
        self.assertEqual(len(view["items"]), 1)
        self.assertIn("required", view["items"][0]["reasonCodes"])

    def test_plan_edit_is_not_the_snapshot_time(self):
        now = datetime.now(timezone.utc)
        old = (now - timedelta(days=90)).isoformat()
        plan = dict(ok=True, count=1, items=[dict(item_id="one", title="example", updated_at=old)])
        rows = [dict(ok=True, summary={}), dict(ok=True, count=0, items=[], as_of=now.isoformat()), plan]
        def read(seconds=0):
            return project_hub("japanese_study", rows, now, now + timedelta(seconds=seconds), 60)
        self.assertEqual(read().evidence[0].freshness.value, "unknown")
        self.assertIn("item_observed_at_missing", read().observation.limitations)
        self.assertEqual(read(61).evidence[0].freshness.value, "stale")
        plan["as_of"] = now.isoformat()
        self.assertEqual(read().evidence[0].freshness.value, "current")
        plan["as_of"] = old
        self.assertEqual(read().evidence[0].freshness.value, "stale")
