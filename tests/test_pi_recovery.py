"""KURO-PI-1227 P13. Exercise an isolated copy, never an active owner."""
import json
from pathlib import Path
import tempfile
import unittest

import test_rf2_recovery_set as fixtures
from kuro_launcher import asset_inventory, capacity_trend, recovery_set


class ProductRecovery(unittest.TestCase):
    def setUp(self):
        f = self.f = fixtures.RecoverySetTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.assets = f.prepare_assets()

    def test_restore_includes_separate_assets(self):
        f = self.f
        recovery_set.create_recovery_set(f.root, f.dest, assets=self.assets)
        recovery_set.restore_recovery_set(f.dest, f.copy, assets=self.assets)
        self.assertTrue((f.copy / "AgentSpaces/Kuro/.actor-id").is_file())
        self.assertTrue((f.copy / recovery_set.VT / "live2d-models/Yuki/fixture.moc3").is_file())
        self.assertTrue((f.copy / "characters/kuro_01.yaml").is_file())
        self.assertFalse((f.copy / "local_state/agent-work/workspace.sqlite3-wal").exists())

    def test_asset_only_is_independent_and_delta_flags_corruption(self):
        f = self.f
        recovery_set.create_recovery_set(f.root, f.dest, assets=self.assets)
        result = recovery_set.restore_separate_assets(f.dest, f.copy, assets=self.assets)
        self.assertEqual(result["storesCopied"], 0)
        self.assertFalse(list(f.copy.rglob("*.sqlite3")))
        with self.assertRaises(ValueError):
            recovery_set.restore_separate_assets(f.dest, f.copy, assets=self.assets)
        self.assertEqual(recovery_set.post_backup_delta(f.dest, f.root, assets=self.assets)["assets"]["changed"], [])
        (f.spaces / "Kuro/Projects/p/added").write_bytes(b"new bytes")
        dep = Path(recovery_set.VT) / "live2d-models/Yuki/fixture.moc3"
        (f.root / dep).write_bytes(b"replaced")
        self.assertEqual((f.copy / dep).read_bytes(), b"yumi_01")
        delta = recovery_set.post_backup_delta(f.dest, f.root, assets=self.assets)
        self.assertEqual(delta["assets"]["changed"], ["models", "spaces"])
        with self.assertRaises(ValueError):
            recovery_set.restore_separate_assets(f.dest, f.base / "mismatch", assets=self.assets)
        self.assertFalse((f.base / "mismatch").exists())

    def test_equal_count_delta_names_table_without_disclosing_preferences(self):
        f = self.f
        f.gateway.db.execute("INSERT INTO preferences VALUES('fixture','before')")
        recovery_set.create_recovery_set(f.root, f.dest)
        f.gateway.db.execute("UPDATE preferences SET value='private-value' WHERE key='fixture'")
        delta = recovery_set.post_backup_delta(f.dest, f.root)["stores"][recovery_set.GATEWAY]
        self.assertEqual(delta["rows"], {})
        self.assertEqual(delta["changedTables"], ["preferences"])
        self.assertNotIn("private-value", json.dumps(delta))

    def test_terminal_failure_is_not_a_publication_or_an_unknown(self):
        f = self.f
        db = f.work.db
        ref = json.loads(db.execute("SELECT result FROM commands WHERE operation LIKE 'lab-run:%' LIMIT 1").fetchone()[0])
        ref = dict(job=ref["job"], seq=ref["seq"], actor=ref["actor"], project="missing")
        code = "lab_unavailable_or_invalid_project"
        for digit, reason in (("3", code), ("4", "personal_result_unknown"), ("5", code)):
            suffix = digit * 64
            db.execute("INSERT INTO commands VALUES(?,?,?,0)", ("lab-run:"+suffix, suffix, json.dumps(ref)))
            db.execute("INSERT INTO commands VALUES(?,?,?,0)", ("personal:"+suffix, suffix if digit != "5" else "bad",
                       json.dumps(dict(ok=False, reason=reason))))
        proof = self.assets.evidence(f.state / recovery_set.WORK)["publications"]
        self.assertEqual((proof["count"], proof["confirmedFailures"], proof["unverified"]), (5, 1, 2))


class TrendTests(unittest.TestCase):
    def test_backfill_rejects_negative_and_boolean_sizes(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            row = dict(id="a"*64, sha256="b"*64, source="s", destination="d", reason="backfill", state="verified")
            (state/"logs.jsonl").write_text("".join(json.dumps(dict(row, size=n))+"\n" for n in (-20, True, 5)))
            result = capacity_trend._backfill(state, {})
            self.assertEqual((result["verified"], result["bytes"], result["gaps"]), (1,5,2))

    def test_cross_midnight_preserves_gap_reason_and_breaks_comparison(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            folder = state / "core"
            for i in range(3):
                if i == 1:
                    folder.mkdir()
                report = asset_inventory.inventory({"core":folder})
                report["at"] = 1798387199 + i
                groups = {"core":dict(report["totals"]["core"])}
                trend = capacity_trend.publish(state, report, groups)
                if i == 0:
                    self.assertEqual(trend["owners"]["core"]["gapReasons"], {"FileNotFoundError":1})
                elif i == 1:
                    self.assertEqual(trend["owners"]["core"]["baselineReason"], "previous_unread")
            result = capacity_trend.verify_history(state)
            self.assertEqual((result["scans"],result["compared"],result["partial"],result["localDays"]), (3,1,1,2))
