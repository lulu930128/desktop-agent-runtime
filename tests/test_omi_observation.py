"""Core admission/receipt tests. Every write is inside a disposable Core service lease."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from kuro_core.core_app import CoreApplication
from kuro_core.omi_observation import reserve
from kuro_core.storage import KuroCoreStore


def result(now):
    return {
        "contract_version": "omi.decision.v4", "caller_profile": "omi_search",
        "action": "omi.read_market_overview", "mode": {"effective": "data_only"},
        "target": {"type": "market", "market": "TW", "id": "TW"},
        "ok": True, "request_status": "completed", "execution_completed": True,
        "data_available": True, "quality_status": "partial", "status": {"cached_data_returned": True},
        "execution": {
            "selection": {"realtime_policy": "cache_only"},
            "refresh_reconciliation": {
                "request_policy_observed": True, "attempted": False, "tool_run_attempted": False,
                "primary_reader_attempted": False, "provider_fetch_attempted": False,
                "provider_fetch_requested": False, "refresh_requested": False, "refresh_allowed": False,
            },
        },
        "evidence": {
            "data": {
                "market.breadth": {
                    "as_of": (now - timedelta(hours=1)).isoformat(), "status": "partial",
                    "decision_usable": False, "advance_count": 467, "decline_count": 234, "unchanged_count": 0,
                },
                "data.freshness": {"is_current": False},
            },
            "freshness_by_capability": {"market.breadth": {"coverage_status": "partial"}},
        },
        "answer": "do-not-persist-model-input",
    }


class ObservationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.now = datetime(2026, 12, 13, 15, 57, tzinfo=timezone.utc)
        self.path = Path(temp.name) / "work.sqlite3"
        self.calls = 0
        self.body = result(self.now)
        self.host()

    async def read_cache(self, admitted):
        self.assertTrue(admitted())
        self.calls += 1
        return self.body, "b" * 32

    def host(self):
        self.app = CoreApplication(
            self.path, port=0, token="test" * 10, instance_id="test-core-omi",
            default_timezone="Asia/Taipei", omi_reader=self.read_cache,
        )
        self.addCleanup(self.app.stop)
        self.omi = self.app.omi
        self.omi.clock = lambda: self.now

    def enable(self, enabled=True, budget=2, interval=5):
        owner = self.app.assistant_settings
        existing = owner.read({})
        settings = existing["settings"]
        settings["omi"].update(enabled=enabled, dailyQueryBudget=budget, intervalMinutes=interval)
        return owner.update(dict(expectedRevision=existing["revision"], settings=settings, confirmed=True))

    def tick(self):
        self.omi.tick(self.app.integration_stop)
        if self.omi.worker:
            self.omi.worker.join(3)
            self.assertFalse(self.omi.worker.is_alive())
        return self.omi.read({})

    def test_off_zero_get_and_status_do_not_start_or_ingest(self):
        self.assertEqual(self.tick()["details"]["reason"], "disabled")
        self.enable(budget=0)
        self.assertEqual(self.tick()["details"]["reason"], "query_budget_zero")
        self.enable()
        self.app._status({})
        self.app.today.read_observations({})
        self.app.today.read({})
        self.omi.read({})
        self.assertEqual(0, self.calls)
        with self.app.schedule.store.connect() as db:
            self.assertEqual(0, db.execute("SELECT count(*) FROM observations").fetchone()[0])

    def test_no_raw_payload_market_series_or_unearned_tasks_and_restart(self):
        self.enable(budget=1)
        state = self.tick()
        details = state["details"]
        self.assertEqual(("partial", "stale", 467), (
            state["availability"], state["freshness"], details["breadth"]["advance"]))
        self.assertIn("omi_not_decision_usable", state["limitations"])
        self.assertTrue(details["noRefreshVerified"])
        self.assertEqual(state["evidence"][0]["actionKind"], "none")
        self.assertFalse(self.app.today.view(as_of=self.now).items)
        with self.app.schedule.store.connect() as db:
            rows = db.execute("SELECT * FROM observations").fetchall()
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertNotIn("do-not-persist", str(dict(row)))
                self.assertNotIn("advance", str(dict(row)))
        self.app.stop()
        self.host()
        restored = self.tick()["details"]
        self.assertEqual(restored["operationId"], details["operationId"])
        self.assertEqual(restored["queriesUsedToday"], 1)
        self.assertNotIn("breadth", restored)
        self.assertEqual(self.calls, 1)
        self.enable(False)
        self.assertFalse(self.tick()["evidence"])

    def test_boundary_uses_local_day_and_respects_previous_interval(self):
        self.enable(budget=1)
        self.tick()
        self.now += timedelta(minutes=4)
        status = self.tick()["details"]
        self.assertEqual((status["queriesUsedToday"], status["reason"]), (0, "waiting_interval"))
        self.now += timedelta(minutes=1)
        self.assertEqual(self.tick()["details"]["queriesUsedToday"], 1)
        self.enable(budget=2)
        self.tick()
        self.assertEqual(self.calls, 2)
        self.now += timedelta(minutes=5)
        self.tick()
        self.assertEqual(self.calls, 3)
        self.enable(budget=1)
        self.assertEqual(self.tick()["details"]["reason"], "daily_budget_reached")

    def test_competing_reservations_persist_one_debit_crash_before_result_never_replays(self):
        self.now -= timedelta(minutes=30)
        cfg = self.enable()["settings"]["omi"]
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: reserve(self.omi.store, self.omi.zone, self.now, cfg), range(12)))
        self.assertEqual(sum(due for _, due in results), 1)
        self.app.stop()
        self.host()
        self.assertIn("receipt_unknown", self.tick()["limitations"])
        self.assertEqual(self.calls, 0)
        self.now += timedelta(minutes=5)
        self.assertEqual(self.tick()["details"]["queriesUsedToday"], 2)
        self.assertEqual(self.calls, 1)

    def test_proof_time_and_contract_mismatch_hide_counts(self):
        self.enable(budget=12)
        self.now -= timedelta(hours=1)
        for target, key, value in (
            ("execution", "provider_fetch_attempted", True),
            ("execution", "request_policy_observed", False),
            ("execution", "refresh_allowed", 0),
            ("body", "contract_version", "omi.decision.v3"),
            ("body", "action", "omi.unregistered"),
            ("body", "mode", {"effective": "full"}),
            ("body", "target", {"type": "market", "id": "US", "market": "US"}),
            ("data", "as_of", (self.now + timedelta(days=1)).isoformat()),
        ):
            with self.subTest(key=key):
                self.body = result(self.now)
                node = {"execution": self.body["execution"]["refresh_reconciliation"],
                        "body": self.body, "data": self.body["evidence"]["data"]["market.breadth"]}[target]
                node[key] = value
                state = self.tick()
                self.assertIn("omi_contract_unverified", state["limitations"])
                self.assertFalse(state["evidence"])
                self.now += timedelta(minutes=5)

    def test_permission_denied_no_retries(self):
        async def denied(_):
            self.calls += 1
            raise PermissionError("private-reason")
        self.omi.reader = denied
        self.enable()
        self.assertEqual(self.tick()["availability"], "auth_required")
        self.now += timedelta(hours=2)
        self.assertNotIn("private-reason", str(self.tick()))
        self.assertEqual(self.calls, 1)

    def test_failure_to_debit_blocks_dispatch_without_changing_other_sources(self):
        self.enable()
        with patch.object(KuroCoreStore, "insert_observation", side_effect=OSError("broken")):
            self.assertEqual(self.tick()["details"]["reason"], "ledger_unavailable")
        self.assertEqual(self.calls, 0)
        self.assertEqual(self.app.today.read({})["contract"], "kuro.core.today.v1")

    def test_cancel_and_inflight_dispatch_guard(self):
        ready = threading.Event()
        cancelled = threading.Event()
        guards = []

        async def blocked(admitted):
            guards.append(admitted)
            ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        self.omi.reader = blocked
        self.enable()
        self.omi.tick(self.app.integration_stop)
        self.assertTrue(ready.wait(3))
        self.assertEqual(self.omi.read({})["details"]["reason"], "in_progress")
        for _ in range(5):
            self.omi.tick(self.app.integration_stop)
        self.assertEqual(len(guards), 1)
        self.assertTrue(guards[0]())
        self.enable(False)
        self.assertFalse(guards[0]())
        self.omi.close()
        self.assertTrue(cancelled.is_set())
        self.assertFalse(self.omi.read({})["evidence"])
