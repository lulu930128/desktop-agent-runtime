from unittest import TestCase
from unittest.mock import Mock, patch
from pathlib import Path
from types import SimpleNamespace
import json
import shutil
import tempfile
from kuro_launcher.asset_inventory import capacity, inventory, classify_bundle, RELEASE_PIN
from kuro_launcher.qt_web_release import VerifiedOwnerBundle, bind_loaded_bundle, disk_pin, loaded_pin


ROOT = Path(__file__).resolve().parents[1]


class Assets(TestCase):
    def test_references(self):
        self.assertEqual(classify_bundle(RELEASE_PIN.fingerprint,[],[]),"pin")
        self.assertEqual(classify_bundle("old",[],["old"]),"rollback")
        self.assertEqual(classify_bundle("in-use",["in-use"],[]),"loaded")
        self.assertEqual(classify_bundle("a"*64,[],[]),"review")
        self.assertEqual(classify_bundle(".building",[],[]),"build")
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"source.psd"
            path.write_bytes(b"original")
            first=inventory({"assets":tmp,"duplicate":tmp})
            self.assertEqual(len(first["gaps"]),1)
            with path.open() as busy:
                second=inventory({"assets":tmp},previous=first)
            self.assertEqual(second["items"],first["items"])
            self.assertEqual(second["totals"]["assets"]["delta"],0)

    def test_workload_in_same_read_transactions_and_published_trend(self):
        import sqlite3
        from contextlib import closing
        from kuro_launcher import data_snapshot
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            roots = {key: root / "local_state" / key for key in ("work", "core", "spaces")}
            for path in roots.values():
                path.mkdir(parents=True)
            work = roots["work"] / "workspace.sqlite3"
            receipts = work.with_suffix(".workspace.sqlite3")
            core = roots["core"] / "work.sqlite3"
            with closing(sqlite3.connect(work)) as db:
                db.executescript("""
                    CREATE TABLE jobs(state);
                    INSERT INTO jobs VALUES ('running'),('blocked'),('done');
                    CREATE TABLE commands(operation,result);
                    INSERT INTO commands VALUES ('lab-run:1','{}'),('lab-run:2','{"manifestHash":"x"}'),
                        ('personal:x','{"reason":"personal_result_unknown"}'),('other','{}');
                """)
            with closing(sqlite3.connect(receipts)) as db:
                db.executescript("""
                    CREATE TABLE requests(state);
                    CREATE TABLE erasures(id);
                    INSERT INTO erasures VALUES (1);
                    INSERT INTO requests VALUES ('pending'),('unknown'),('done'),('done');
                """)
            with closing(sqlite3.connect(core)) as db:
                db.executescript("""
                    CREATE TABLE schedule_notification_deliveries(state);
                    INSERT INTO schedule_notification_deliveries VALUES
                        ('pending'),('leased'),('unknown'),('sent'),('sent');
                """)
            cfg = SimpleNamespace(root=root, config_path=root/"settings", logs_dir=root/"logs",
                                  agent_work_file=work)
            controller = SimpleNamespace(cfg=cfg)
            def scan():
                controller._next_capacity = 0
                with patch("kuro_launcher.config.agent_spaces_root", return_value=root), patch(
                        "kuro_launcher.asset_inventory.scopes", return_value=roots.copy()), patch.object(
                        data_snapshot, "readonly", wraps=data_snapshot.readonly) as read:
                    capacity(controller)
                self.assertCountEqual([call.args[0] for call in read.call_args_list], [work, receipts, core])
                report = json.loads((root/"local_state/lifecycle/inventory.json").read_bytes())
                status = controller.capacity_status
                self.assertEqual(status["groups"], report["groups"])
                self.assertEqual(status["trend"], report["trend"])
                for key, group in status["groups"].items():
                    self.assertEqual(group["workload"], status["trend"]["owners"][key]["workload"])
                return status
            first = scan()
            self.assertEqual(first["state"], "ready")
            for key, expected in dict(work=("jobs",3,1,1), receipts=("requests",4,2,1),
                                      spaces=("lab-run",2,1,1), core=("deliveries",5,2,1)).items():
                row = first["groups"][key]
                self.assertEqual((row["workloadUnit"],row["workload"],row["dbPending"],row["dbReview"]), expected)
            with closing(sqlite3.connect(work)) as db:
                db.execute("ALTER TABLE commands RENAME TO missing")
            core.rename(core.with_suffix(".parked"))
            second = scan()
            self.assertEqual(second["state"], "partial")
            self.assertEqual(second["lastSuccess"], first["lastSuccess"])
            self.assertEqual(second["groups"]["work"]["workload"], 3)
            for key in ("spaces", "core"):
                self.assertIsNone(second["groups"][key]["workload"])
                self.assertEqual(second["trend"]["owners"][key]["dbGaps"], 1)

    def test_persistent_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            directory=root/"history"
            directory.mkdir()
            (directory/"owner.pending").write_bytes(b"pending")
            for parent in (".formation-pending",".formation-pending/experience",".append-pending",".index-pending"):
                (directory/parent).mkdir()
                (directory/parent/"marker.json.lock").write_bytes(b"0")
            cfg=SimpleNamespace(root=root,logs_dir=root/"logs",config_path=root/"settings")
            with patch("kuro_launcher.config.agent_spaces_root",return_value=root),patch(
                    "kuro_launcher.asset_inventory.scopes",return_value={"history":directory}):
                for delta in (None,1):
                    owner=SimpleNamespace(cfg=cfg)
                    capacity(owner)
                    item=owner.capacity_status["groups"]["history"]
                    self.assertEqual(item["pending"],1)
                    self.assertEqual(item["delta"],delta)
                    self.assertEqual(item["restore"],"unverified")
                    self.assertTrue(json.loads((root/"local_state/lifecycle/inventory.json").read_bytes())["items"])
                    (directory/"other").write_bytes(b"x")

    def test_verified_host_survives_disk_change_missing_manifest_and_rollback(self):
        from kuro_launcher.qt_control import desktop_status
        from kuro_launcher.runtime_lifecycle import RuntimeLifecycle
        from kuro_launcher.runtime_revision import inventory as revisions
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            qt = root / "assets/qt-owner"
            name = RELEASE_PIN.fingerprint
            original = qt / name
            shutil.copytree(ROOT / "assets/qt-owner" / name, original)
            source = root / "kuro_launcher/qt_web_release.py"
            source.parent.mkdir()
            source.write_text("RELEASE_PIN = " + repr(RELEASE_PIN), encoding="utf8")
            state = root / "local_state/lifecycle"
            state.mkdir(parents=True)
            (state / "restores.json").write_text(json.dumps(dict(qtRollback=[name], qtReferences=[name])))
            bundle = VerifiedOwnerBundle.load(original, RELEASE_PIN)
            cfg = SimpleNamespace(root=root, logs_dir=root/"logs", config_path=root/"settings")
            expected = revisions(root, ("qtBundle",))
            self.assertEqual(expected["qtBundle"], bundle.startup_revision())
            asset = original / "work-panel.html"
            asset.write_bytes(b"changed after verification")
            observed = revisions(root, ("qtBundle",))
            self.assertNotEqual(expected, observed)
            with patch("kuro_launcher.runtime_lifecycle.inventory", return_value=observed):
                controller = SimpleNamespace(cfg=cfg, lifecycle=RuntimeLifecycle(root, lambda _: None))
            bind_loaded_bundle(controller, bundle)
            self.assertEqual(controller.lifecycle.boot_inputs, expected)
            self.assertTrue(controller.lifecycle.snapshot()["restartRequired"])
            asset.write_bytes(bundle.assets["/work-panel.html"])
            port = Mock()
            port.agents.status.return_value = dict(agents=[], workUnread=0)
            port.agents.pending = {}
            self.assertIsNone(desktop_status(port)["bundle"])

            def scan():
                controller._next_capacity = 0
                with patch("kuro_launcher.config.agent_spaces_root", return_value=root), patch(
                        "kuro_launcher.asset_inventory.scopes", return_value={"qt":qt}):
                    capacity(controller)
                report = json.loads((state/"inventory.json").read_bytes())
                status = controller.capacity_status
                self.assertEqual(status["scanId"], report["trend"]["scanId"])
                self.assertEqual(status["trend"], report["trend"])
                self.assertEqual(status["groups"], report["groups"])
                self.assertEqual(status["groups"]["qt"]["loadedBoot"], controller.lifecycle.boot_id)
                self.assertEqual(status["groups"]["qt"]["loaded"], name)
                self.assertEqual(desktop_status(port, controller)["bundle"], name)
                return report

            first = scan()
            self.assertEqual(first["versions"][name]["verification"], "source_verified")
            reasons = ["pin", "loaded", "rollback", "reference"]
            self.assertTrue(all(row["reasons"] == reasons for row in first["items"].values()))
            self.assertEqual(first["versions"][name]["count"], len(bundle.assets) + 2)
            success = controller.capacity_status["lastSuccess"]
            with patch("kuro_launcher.capacity_trend._publish", side_effect=OSError("disk full")):
                controller._next_capacity = 0
                with patch("kuro_launcher.config.agent_spaces_root", return_value=root), patch(
                        "kuro_launcher.asset_inventory.scopes", return_value={"qt":qt}):
                    capacity(controller)
                self.assertEqual(controller.capacity_status["state"], "failed")
                self.assertEqual(controller.capacity_status["lastSuccess"], success)
                self.assertEqual(json.loads((state/"inventory.json").read_bytes()), first)
            changed = "f"*64
            source.write_text("RELEASE_PIN = " + repr(RELEASE_PIN).replace(name, changed), encoding="utf8")
            report = scan()
            self.assertEqual(report["groups"]["qt"]["disk"], changed)
            self.assertEqual(report["versions"][name]["reasons"], reasons[1:])
            self.assertEqual(report["versions"][changed]["verification"], "missing")
            self.assertEqual(report["lastError"]["reason"], "OSError")
            self.assertEqual(report["trend"]["lastSuccess"], success)
            # If the disk pin changes even before controller construction, invalidate its startup sample.
            bind_loaded_bundle(controller, bundle)
            self.assertTrue(controller.lifecycle.snapshot()["restartRequired"])
            self.assertIsNone(controller.lifecycle.boot_inputs["qtBundle"])
            self.assertEqual(controller.lifecycle.disk_inputs, observed)
            archive = shutil.make_archive(str(root/"restore"), "zip", qt, name)
            (original/"candidate-manifest.json").rename(root/"held")
            self.assertEqual(scan()["versions"][name]["verification"], "incomplete")
            shutil.unpack_archive(archive, qt)
            source.write_text("RELEASE_PIN = " + repr(RELEASE_PIN), encoding="utf8")
            restored = VerifiedOwnerBundle.load(original, disk_pin(source.read_bytes()))
            self.assertEqual(restored.assets, bundle.assets)
            self.assertEqual(scan()["versions"], first["versions"])
            self.assertEqual(scan()["trend"]["owners"]["qt"]["changes"]["rewritten"], 0)
            controller.lifecycle.boot_id = "different"
            self.assertIsNone(loaded_pin(controller))
            self.assertIsNone(desktop_status(port, controller)["bundle"])

    def test_status_frame_keeps_scan_and_loaded_evidence(self):
        from kuro_launcher.qt_control import status_frame
        trend = dict(scanId="scan", owners={"qt":{"changes":"x"*18000}})
        result = json.loads(status_frame(dict(capacity=dict(trend=trend, groups={"qt":{"loaded":"kept"}}))))
        self.assertEqual(result["capacity"]["trend"], dict(scanId="scan", detailsOmitted=True))
        self.assertEqual(result["capacity"]["groups"]["qt"]["loaded"], "kept")
        self.assertIn("owners", trend)

    def test_capacity_discards_superseded_boot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "history").mkdir()
            cfg = SimpleNamespace(root=root, logs_dir=root/"logs", config_path=root/"settings")
            controller = SimpleNamespace(cfg=cfg, lifecycle=SimpleNamespace(boot_id="old"))
            with patch("kuro_launcher.config.agent_spaces_root", return_value=root), patch(
                    "kuro_launcher.asset_inventory.scopes", return_value={"history":root/"history"}):
                with patch("kuro_launcher.asset_inventory.owner_counts",
                           side_effect=lambda *_: setattr(controller.lifecycle, "boot_id", "new")):
                    capacity(controller)
                self.assertFalse((root/"local_state/lifecycle/inventory.json").exists())
                self.assertFalse(hasattr(controller, "capacity_status"))
                capacity(controller)
                self.assertEqual(controller.capacity_status["trend"]["boot"], "new")
