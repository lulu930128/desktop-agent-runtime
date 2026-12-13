"""Today source failures, counts, age, privacy and native delivery."""
import json
import unittest
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from kuro_core.work_evidence import WorkEvidenceRead
from kuro_core.work_contracts import ActionKind, MAX_WORK_ITEMS
from kuro_core.today_capability import TodayCapability
from kuro_launcher.qt_web_adapter import today_diagnostics, today_projection
from test_kuro_core_work_g1 import NOW, evidence, status


def source(name, *items):
    return WorkEvidenceRead(tuple(items), status(name))


def capability(**rows):
    sources = {name: SimpleNamespace(work=lambda _, data=result: data) for name, result in rows.items()}
    return TodayCapability(SimpleNamespace(integrations={}, readonly_sources=sources))


class TodayDeliveryTests(unittest.TestCase):
    def read(self, cap, query=None):
        with patch("kuro_core.today_capability.datetime") as clock:
            clock.now.return_value = NOW
            return cap.read(query or {})

    def test_late_duplicate_and_non_actionable_stale_quality_survive(self):
        items = [evidence(integration_id="example", evidence_id=f"item:{i}", dedup_key=f"group:{i}",
                          title="行程", summary="摘要"*36) for i in range(40)]
        items.append(replace(items[0], evidence_id="later", required=True))
        items.append(replace(items[1], evidence_id="stale", action_kind=ActionKind.NONE,
                             valid_until=NOW-timedelta(seconds=1)))
        cap = capability(example=source("example", *items))
        result = self.read(cap)
        self.assertEqual(self.read(cap, {"view":"desktop"}), result)
        self.assertIn("source_stale", result["limitations"])
        self.assertFalse(result["complete"])
        self.assertEqual(result["counts"]["duplicateSuppressed"], 1)
        self.assertIn("later", {row["evidenceRef"] for row in result["items"]})
        row, = result["sourceOverview"]
        self.assertEqual((row["evidenceCount"], row["itemCount"], row["returnedCount"]), (42,40,40))
        self.assertEqual(row["staleItemCount"], 0)
        for bad in ({"view":"all"}, {"view":"desktop","refresh":"1"}):
            with self.assertRaises(ValueError):
                self.read(cap, bad)

    def test_one_broken_or_foreign_source_does_not_hide_a_good_source(self):
        now = NOW + timedelta(seconds=1)
        cap = capability(example=source("example", evidence(integration_id="example")),
                         wrong=source("wrong", evidence(integration_id="example")),
                         future=source("future", evidence(integration_id="future", received_at=now)),
                         broken=object(), offline=object())
        def fail(_):
            raise RuntimeError("PRIVATE PROVIDER RESPONSE")
        cap.integrations.readonly_sources["offline"].work = fail
        result = self.read(cap)
        self.assertEqual([i["source"] for i in result["items"]], ["example"])
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual(sum("source_invalid" in s["limitations"] for s in result["sourceOverview"]),4)
        self.assertFalse(result["complete"])

    def test_combined_overflow_does_not_drop_small_sources_or_omit_limit(self):
        fact = evidence(integration_id="bulk")
        facts = tuple(replace(fact, evidence_id=f"e:{i}", dedup_key=f"k:{i}") for i in range(MAX_WORK_ITEMS))
        cap = capability(bulk=source("bulk", *facts),
                         tiny=source("tiny", evidence(integration_id="tiny", required=True)),
                         ref=source("ref", evidence(integration_id="ref", action_kind=ActionKind.NONE)))
        result = self.read(cap, {"view":"desktop"})
        self.assertFalse(result["complete"])
        self.assertEqual(len(result["items"]), MAX_WORK_ITEMS)
        self.assertEqual({i["source"] for i in result["items"]},{"bulk","tiny"})
        rows = {s["sourceId"]:s for s in result["sourceOverview"]}
        self.assertIn("source_item_limit", rows["bulk"]["limitations"])
        self.assertEqual(rows["bulk"]["returnedCount"],MAX_WORK_ITEMS - 1)
        self.assertEqual(rows["tiny"]["itemCount"],1)
        self.assertEqual(rows["ref"]["evidenceCount"],1)

    def test_native_snapshot_omits_unknown_inputs_private_text_and_invalid_counts(self):
        result = self.read(capability(japanese_study=source("japanese_study",
            evidence(integration_id="japanese_study", title="PRIVATE", summary="PRIVATE"))))
        raw, = result["sourceOverview"]
        result["sourceOverview"].extend([dict(raw, sourceId="PRIVATE"),
            dict(raw, sourceId="mail", observedAt="PRIVATE", connection="PRIVATE", evidenceCount=True,
                 staleItemCount=-1, errorCode="PRIVATE", lastAttemptAt="PRIVATE", limitations=["PRIVATE"])])
        safe = today_diagnostics(today_projection(result))
        self.assertTrue(safe["ok"])
        self.assertNotIn("PRIVATE", json.dumps(safe))
        self.assertEqual(safe["sources"]["japanese_study"]["itemCount"],1)
        self.assertEqual(safe["sources"]["mail"]["connection"],"unknown")
        self.assertIsNone(safe["sources"]["mail"]["evidenceCount"])
        self.assertIsNone(safe["sources"]["mail"]["staleItemCount"])
        for bad in (None, {"ok":False,"error":"PRIVATE"}, {"ok":True,"canonical":[]}):
            self.assertEqual(today_diagnostics(bad), {"ok": False})
