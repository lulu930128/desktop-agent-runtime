"""Windows reconcile worker, archive boundary and offline recovery CLI."""
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from kuro_launcher import asset_inventory, data_snapshot


class CapacityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "local_state/lifecycle"
        self.state.mkdir(parents=True)
        self.current = self.state / "inventory.json"
        self.folder = self.root / "history"
        self.folder.mkdir()

    def record(self, stamp, *, scope=1, db_error=False, review=False):
        report = asset_inventory.inventory({"history": self.folder})
        report.update(at=stamp, scopeVersion=scope, boot="boot", recoveryAsOf=123)
        totals = report["totals"]["history"]
        if review:
            for item in report["items"].values():
                item["action"] = "review"
            totals["review"] = totals["count"]
        groups = dict(history=dict(totals), receipts=dict(pending=2, review=1, gaps=int(db_error)))
        result = data_snapshot.record_capacity(self.state, report, groups)
        if result["state"] != "failed":
            self.assertEqual(json.loads(self.current.read_bytes())["trend"], result)
        return result

    def test_recompute_cross_day_including_rename_and_reclassification(self):
        source = self.folder / "x"
        source.write_bytes(b"abc")
        (self.folder / "other").write_bytes(b"12345")
        first = self.record(86399, review=True)
        second = self.record(86400)
        changes = second["owners"]["history"]["changes"]
        self.assertEqual(sum(changes.values()), 0)
        source.rename(self.folder / "renamed")
        (self.folder / "renamed").write_bytes(b"1234567")
        (self.folder / "new.pending").write_bytes(b"12")
        (self.folder / "other").unlink()
        latest = self.record(86401)
        current = latest["owners"]["history"]
        self.assertEqual(current["filePending"], 1)
        self.assertEqual(latest["owners"]["receipts"]["dbPending"], 2)
        self.assertEqual(latest["owners"]["receipts"]["dbReview"], 1)
        self.assertNotIn(str(self.folder), json.dumps(latest))
        diff = current["changes"]
        for name in ("added", "removed", "renamed", "rewritten"):
            self.assertEqual(diff[name], 1)
        prior = second["owners"]["history"]
        self.assertEqual(current["bytes"], prior["bytes"]+diff["addedBytes"]-diff["removedBytes"]+diff["rewriteDelta"])
        self.assertEqual(current["allocated"], prior["allocated"]+diff["allocatedDelta"])
        self.assertEqual(current["count"], prior["count"]+diff["countDelta"])
        archived = {}
        for path in self.state.glob("capacity-*.gz"):
            archived.update(json.loads(gzip.decompress(path.read_bytes())))
        self.assertEqual(archived[latest["previous"]], second)
        self.assertEqual(archived[second["previous"]], first)
        self.assertEqual(len(list(self.state.glob("capacity-*.gz"))), 2)
        from kuro_launcher.capacity_trend import verify_history
        self.assertEqual(verify_history(self.state)["compared"], 2)
        path = self.state / "capacity-1970-01-01.json.gz"
        first["owners"]["history"]["bytes"] += 1
        path.write_bytes(gzip.compress(json.dumps({first["scanId"]:first}).encode()))
        with self.assertRaisesRegex(ValueError, "chain mismatch"):
            verify_history(self.state)

    def test_offline_root_no_false_removal_and_db_gap(self):
        (self.folder / "exists").write_bytes(b"one")
        first = self.record(1)
        self.folder.rename(self.root / "offline")
        partial = self.record(2, db_error=True)
        self.assertIsNone(partial["owners"]["history"]["bytes"])
        self.assertIsNone(partial["owners"]["receipts"]["dbPending"])
        self.assertEqual(partial["lastSuccess"], first["lastSuccess"])
        (self.root / "offline").rename(self.folder)
        self.assertIsNone(self.record(3)["owners"]["history"]["changes"])
        self.folder = self.root / "new"
        self.folder.mkdir()
        self.assertEqual(self.record(4)["owners"]["history"]["baselineReason"], "root")
        self.assertEqual(self.record(5, scope=2)["owners"]["history"]["baselineReason"], "scope")

    def test_interrupted_publish_and_partial_backfill_receipt(self):
        first = self.record(1)
        before = self.current.read_bytes()
        original = os.replace
        def fail(src, dest):
            if dest == self.current:
                raise OSError(28, "disk full")
            original(src, dest)
        with patch("os.replace", fail):
            failed = self.record(2)
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(first["lastSuccess"], failed["lastSuccess"])
        self.assertEqual(before, self.current.read_bytes())
        path = self.state / "logs.jsonl"
        path.write_bytes(b'{"state":"verified","reason":"backfill","size":7}')
        result = self.record(3)
        self.assertEqual(result["state"], "partial")
        self.assertEqual(result["previous"], first["scanId"])
        self.assertEqual(result["lifecycle"]["observed"]["interrupted"]["count"], 1)
        with path.open("ab") as stream:
            stream.write(b"\n")
        self.assertEqual(self.record(4)["backfill"]["bytes"], 7)
        self.assertEqual(self.record(5)["backfill"]["bytes"], 0)
        archive = next(self.state.glob("capacity-*.gz"))
        self.assertEqual(len(json.loads(gzip.decompress(archive.read_bytes()))), 3)

    def test_real_worker_readback(self):
        cfg = SimpleNamespace(root=self.root, logs_dir=self.folder, config_path=self.root/"settings")
        owner = SimpleNamespace(cfg=cfg, lifecycle=SimpleNamespace(boot_id="test-boot"))
        with patch("kuro_launcher.config.agent_spaces_root", return_value=self.root), patch.object(
                asset_inventory, "scopes", return_value={"history": self.folder}):
            asset_inventory.capacity(owner)
        status = owner.capacity_status
        saved = json.loads(self.current.read_bytes())
        self.assertEqual(saved["trend"], status["trend"])
        self.assertEqual(saved["groups"], status["groups"])
        self.assertEqual(status["trend"]["boot"], "test-boot")
        self.assertEqual(status["scanId"], saved["trend"]["scanId"])


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        import test_rf2_recovery_set as fixtures
        self.fixture = fixtures.RecoverySetTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def test_concurrent_wal_commit_reject_and_restore_reentry(self):
        f = self.fixture
        inspect = data_snapshot.inspect
        def commit(db, key):
            if not getattr(commit, "done", False):
                f.work.db.execute("INSERT INTO pauses VALUES('test')")
                commit.done = True
            return inspect(db, key)
        with patch.object(data_snapshot, "inspect", commit):
            with self.assertRaisesRegex(ValueError, "concurrent commit"):
                data_snapshot.snapshot(f.state, f.dest)
        self.assertFalse((f.dest / "verified.json").exists())
        dest = f.base / "retry"
        receipt = data_snapshot.snapshot(f.state, dest)
        self.assertEqual(receipt["versionsBefore"], receipt["versionsAfter"])
        self.assertEqual(data_snapshot.restore_stores(dest, f.copy), receipt)
        with self.assertRaises(ValueError):
            data_snapshot.restore_stores(dest, f.copy)
        (dest / "work.sqlite3-wal").write_bytes(b"stale")
        with self.assertRaisesRegex(ValueError, "sidecar"):
            data_snapshot.restore_stores(dest, f.base / "bad")
        self.assertFalse((f.base / "bad").exists())

    def test_cli_create_restore_delta(self):
        f = self.fixture
        f.prepare_assets()
        tool = Path(__file__).resolve().parents[1] / "devtools/lifecycle_audit.py"
        def run(action, *args):
            proc = subprocess.run([sys.executable, "-B", "-X", "utf8", tool, "--recovery", action,
                                   "--set-dir", f.dest, *args], cwd=f.base, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf8", "replace")[-1200:])
            return json.loads(proc.stdout)
        assets = ["--assets-root", f.root, "--spaces", f.spaces, "--characters", f.vt]
        created = run("create", "--from-root", f.root, *assets)
        self.assertEqual(created["status"], "observed-stable")
        # Revalidate an independent copy, without the original model or spaces paths.
        separate = f.base / "separate"
        shutil.copytree(f.root / "assets", separate / "assets")
        shutil.copytree(f.spaces, separate / "spaces")
        vt = separate / "Open-LLM-VTuber"
        shutil.copytree(f.vt / "live2d-models", vt / "live2d-models")
        for p in [f.vt / "model_dict.json", *f.vt.glob("*.yaml")]:
            shutil.copyfile(p, vt / p.name)
        copied = ["--assets-root", separate, "--characters", vt, "--spaces", separate / "spaces"]
        restored = run("restore", "--into", f.copy, *copied)
        self.assertFalse(restored["issues"])
        self.assertFalse(restored["dispatch"])
        checked = run("check", *copied)
        self.assertEqual(checked["collection"], restored["collection"])
        self.assertEqual(checked["consumers"]["scheduleSample"], 1)
        self.assertEqual(checked["consumers"]["sharedStores"], 1)
        for sample in checked["consumers"]["actors"].values():
            self.assertEqual(sample, dict(histories=1, pages=2, events=1, rows=126, memoryEntries=1))
        f.gateway.save("in-flight", None, "unknown")
        detail = f.base / "private.json"
        delta = run("delta", "--from-root", f.root, "--delta-proof", detail)
        self.assertEqual(delta["collection"], checked["collection"])
        self.assertEqual(delta["changedDuringRead"], [])
        self.assertTrue(delta["stores"]["agent-work/workspace.workspace.sqlite3"]["changed"])
        key = "agent-work/workspace.workspace.sqlite3"
        self.assertEqual(delta["stores"][key]["operations"]["requests"]["changed"], 1)
        self.assertNotIn("in-flight", json.dumps(delta))
        private = json.loads(detail.read_bytes())
        self.assertEqual(private["stores"][key]["operations"]["requests"]["changed"][0]["id"], "in-flight")
        self.assertFalse(delta["dispatch"])
        if os.environ.get("PROJECT_TEST_TEMP"):
            proof = Path(os.environ["PROJECT_TEST_TEMP"]) / "offline-cli.json"
            proof.write_text(json.dumps(dict(created=created, restored=restored, checked=checked, delta=delta)))

    def test_delta_marks_concurrent_write(self):
        from kuro_launcher import recovery_set
        f = self.fixture
        recovery_set.create_recovery_set(f.root, f.dest)
        original = data_snapshot.inspect
        def change(db, key):
            if key == recovery_set.WORK:
                f.work.db.execute("INSERT INTO pauses VALUES('changed')")
            return original(db, key)
        with patch.object(data_snapshot, "inspect", change):
            report = recovery_set.post_backup_delta(f.dest, f.root)
        self.assertEqual(report["changedDuringRead"], [recovery_set.WORK])

    def test_cli_resume_interrupted_publication(self):
        from kuro_launcher import recovery_set
        f = self.fixture
        publish = recovery_set._publish
        def interrupt(path, receipt):
            if receipt.get("selected"):
                raise OSError("interrupted")
            publish(path, receipt)
        with patch.object(recovery_set, "_publish", interrupt), self.assertRaises(OSError):
            recovery_set.create_recovery_set(f.root, f.dest)
        tool = Path(__file__).resolve().parents[1] / "devtools/lifecycle_audit.py"
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", tool, "--recovery", "resume",
                                 "--from-root", f.root, "--set-dir", f.dest], cwd=f.base, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["selected"], 1)
        self.assertEqual(list(f.dest.glob("attempt-*")), [f.dest / "attempt-1"])
