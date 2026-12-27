"""Synthetic Windows drill. No resident services, network or production data."""
from contextlib import ExitStack, closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from devtools.lifecycle_audit import publication_evidence
from kuro_core.storage import KuroCoreStore
from kuro_core.schedule_store import ScheduleStore
from kuro_launcher import recovery_set as recovery
from kuro_launcher.agent_work_contract import SPACE_ACTORS
from kuro_launcher.records import CharacterRecord
from open_llm_vtuber import chat_history_manager as history
from open_llm_vtuber.agent_workspace import lab_runner, lab_manifest
from open_llm_vtuber.agent_workspace.receipts import Receipts
from open_llm_vtuber.agent_workspace.store import Journal
from open_llm_vtuber.character_memory_repository import CharacterMemoryRepository, SharedNamespace


class RecoverySetTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        if self._testMethodName != "test_owner_drill":
            # Parallel edits to the checkout must not mask injected data races.
            stack.enter_context(patch.object(recovery, "_revision", return_value={"source": "fixture"}))
        self.base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.root = self.base / "source"
        self.dest = self.base / "recovery"
        self.copy = self.base / "restored"
        self.state = self.root / "local_state"
        self.vt = self.root / recovery.VT
        self.spaces = self.base / "spaces"
        stack.enter_context(patch.dict(os.environ, KURO_AGENT_SPACES_ROOT=str(self.spaces),
                                      KURO_MEMORY_ROOT=str(self.vt / "memories")))
        self.work = stack.enter_context(closing(Journal(self.state / recovery.WORK)))
        self.gateway = Receipts(self.state / recovery.GATEWAY)
        stack.callback(self.gateway.db.close)
        self.gateway.claim("keep-id", "sig", "ai.send", "kuro_01", "history")
        self.gateway.save("keep-id", None, "unknown")
        self.gateway.claim("in-flight", "sig", "other", "yumi_01", "history")
        core = self.state / "core/work.sqlite3"
        KuroCoreStore(core).initialize()
        self.event = ScheduleStore(core).mutate(dict(action="create", confirmed=True,
            idempotencyKey=uuid4().hex, item=dict(title="Study", kind="study", timezone="Asia/Taipei",
            start="2026-12-27T09:00:00+08:00", end="2026-12-27T10:00:00+08:00")))
        ScheduleStore(core).advance("2026-12-30")
        repository = CharacterMemoryRepository(root=self.vt / "memories")
        for actor in SPACE_ACTORS:
            folder = self.vt / "chat_history" / actor
            folder.mkdir(parents=True)
            rows = [dict(role="human", content=actor + str(i), timestamp="2026-12-27T09:00:00+08:00")
                    for i in range(125)]
            (folder / "history.json").write_text(json.dumps(rows))
            event = dict(id=uuid4().hex, type="tool_call", title="fixture", status="unknown",
                         timestamp="2026-12-27T10:00:00+08:00")
            (folder / "history.events.jsonl").write_text(json.dumps(event) + "\n")
            (folder / ".formation-pending").mkdir()
            (folder / ".formation-pending/entry.json").write_text(json.dumps(dict(history="history")))
            self.gateway.db.execute("INSERT INTO bindings VALUES (?, 'history', 'project')", (actor,))
            snapshot = repository.empty_store(actor)
            snapshot["entries"].append(dict(content=actor))
            repository.save(actor, snapshot)
        shared = SharedNamespace("shared/user")
        repository.save(shared, repository.empty_store(shared))
        self.work.reserve_personal("personal:" + "f" * 64)

    def prepare_assets(self):
        pin = recovery.RELEASE_PIN.fingerprint
        folder = Path("assets/qt-owner") / pin
        shutil.copytree(Path(__file__).resolve().parents[1] / folder, self.root / folder)
        characters, catalog = [], []
        job = self.work.execute(dict(action="create", operation=uuid4().hex, actors=list(SPACE_ACTORS),
            topic="fixture", mode="discuss"), set(SPACE_ACTORS), dict.fromkeys(SPACE_ACTORS, "profile"))["job"]
        for actor, name in SPACE_ACTORS.items():
            config = self.vt / f"{actor}.yaml"
            config.write_text(json.dumps(dict(character_config=dict(conf_uid=actor, live2d_model_name=name))))
            characters.append(CharacterRecord(config, name, actor, name, "", "", ""))
            model = self.vt / "live2d-models" / name
            model.mkdir(parents=True)
            (model / "fixture.moc3").write_bytes(actor.encode())
            (model / "a.png").write_bytes(b"fixture")
            (model / "actor.model3.json").write_text(json.dumps(dict(
                FileReferences=dict(Moc="fixture.moc3", Textures=["a.png"]))))
            catalog.append(dict(name=name, url=f"/live2d-models/{name}/actor.model3.json"))
            space = self.spaces / name
            project = space / "Projects/p"
            project.mkdir(parents=True)
            (space / ".actor-id").write_text(actor)
            if actor == "kuro_01":
                for key in "ab":
                    op = "personal:" + key * 64
                    ref = dict(actor=actor, project="p", job=job, seq=0)
                    self.work.reserve_personal(op, experiment=ref)
                    meta = dict(ref, operation=op, previous=None)
                    meta["inputs"] = lab_manifest.describe(lab_runner.snapshot(project, meta))
                    lab_runner.publish(project, {"saved": "YQ=="}, publication=meta,
                                       checkpoint=self.work.checkpoint_lab)
                    self.work.reconcile_lab(op)
        (self.vt / "model_dict.json").write_text(json.dumps(catalog))
        return recovery.OwnerAssets(self.root, tuple(characters), publication_evidence)

    def test_owner_drill(self):
        assets = self.prepare_assets()
        with patch.object(Journal, "recover", side_effect=AssertionError("no live adoption")):
            receipt = recovery.create_recovery_set(self.root, self.dest, assets=assets)
            self.assertEqual(receipt["status"], "observed-stable", receipt)
            evidence = receipt["attempts"][0]["assets"]
            self.assertEqual(evidence["publications"]["count"], 2)
            self.assertFalse((self.dest / "attempt-1/stores/restore").exists())
            self.assertGreater((self.state / (recovery.WORK + "-wal")).stat().st_size, 0)
            restored = recovery.restore_recovery_set(self.dest, self.copy, assets=assets)
            self.assertEqual(restored["issues"], [])
            self.assertFalse(restored["dispatch"])
            self.assertEqual(restored["links"]["requests"], dict(unknown=1, pending=1))
            with self.assertRaises(FileExistsError):
                recovery.restore_recovery_set(self.dest, self.copy)
            state = self.copy / "local_state"
            with closing(recovery.stores.readonly(state / recovery.GATEWAY)) as db:
                self.assertEqual(dict(db.execute("SELECT id,state FROM requests")),
                                 {"keep-id": "unknown", "in-flight": "pending"})
            with closing(recovery.stores.readonly(state / recovery.WORK)) as db:
                row = db.execute("SELECT result FROM commands WHERE operation=?", ("personal:" + "f" * 64,)).fetchone()
                self.assertEqual(json.loads(row[0])["reason"], "personal_result_unknown")
            view = ScheduleStore(state / "core/work.sqlite3").view("2026-12-27", "2026-12-28",
                "Asia/Taipei", as_of="2026-12-27T10:00:00+08:00")
            self.assertEqual(view["items"][0]["scheduleId"], self.event["id"])
            cwd = Path.cwd()
            try:
                os.chdir(self.copy / recovery.VT)
                repository = CharacterMemoryRepository(root=Path.cwd() / "memories")
                with patch.dict(os.environ, KURO_MEMORY_ROOT=str(repository.root())):
                    self.assertTrue(repository.load(SharedNamespace("shared/user")).disk_digest)
                    for actor in SPACE_ACTORS:
                        self.assertTrue((Path("chat_history") / actor / ".formation-pending/entry.json").is_file())
                        self.assertEqual(repository.load(actor)["entries"], [dict(content=actor)])
                        self.assertEqual(len(history.get_history(actor, "history", strict=True)), 125)
                        page = history.get_history_page(actor, "history", page=0, query="", revision="")
                        older = history.get_history_page(actor, "history", page=1, query="", revision=page["revision"])
                        self.assertEqual(page["rows"][-1]["role"], "event")
                        self.assertEqual([item["content"] for item in older["rows"] + page["rows"][:-1]],
                                         [actor + str(i) for i in range(125)])
            finally:
                os.chdir(cwd)
            if os.environ.get("PROJECT_TEST_TEMP"):
                proof = Path(os.environ["PROJECT_TEST_TEMP"]) / ("drill-" + uuid4().hex)
                proof.mkdir()
                for path in (self.dest / "collection.json", self.dest / "attempt-1/stores/verified.json",
                             self.copy / "restored.json"):
                    shutil.copyfile(path, proof / path.name)
                print("isolated receipts", proof)
            (self.vt / "live2d-models/Kuro/a.png").write_bytes(b"changed")
            another = recovery.restore_recovery_set(self.dest, self.base / "second", assets=assets)
            self.assertIn("assets-changed", another["issues"])

    def test_retry_on_change_then_report_post_backup_increment(self):
        original = recovery.stores.snapshot
        def snapshot(*args, **kwargs):
            result = original(*args, **kwargs)
            if not (self.dest / "attempt-2").exists():
                self.gateway.claim("late", "sig", "ai.send", "kuro_01", "history")
                (self.vt / "chat_history/kuro_01/new.json").write_text("[]")
            return result
        with patch.object(recovery.stores, "snapshot", snapshot):
            receipt = recovery.create_recovery_set(self.root, self.dest)
        self.assertTrue(receipt["resume"])
        self.assertFalse((self.dest / "attempt-1").exists())
        receipt = recovery.create_recovery_set(self.root, self.dest, resume=True)
        self.assertEqual(receipt["selected"], 2)
        self.assertEqual(receipt["attempts"][0]["changed"], ["memory", recovery.GATEWAY])
        self.assertEqual(receipt["attempts"][1]["issues"], ["assets-unverified"])
        recovered = recovery.restore_recovery_set(self.dest, self.copy)
        self.assertEqual(recovered["links"]["requests"]["pending"], 2)
        self.assertTrue((self.copy / recovery.VT / "chat_history/kuro_01/new.json").is_file())
        before = recovery.post_backup_delta(self.dest, self.root)
        self.assertFalse(any(item["changed"] for item in before["stores"].values()))
        self.gateway.claim("after", "sig", "ai.send", "kuro_01", "history")
        self.gateway.save("in-flight", None, "unknown")
        self.gateway.db.execute("DELETE FROM requests WHERE id='late'")
        self.work.finish_personal("personal:" + "f" * 64, {"ok": True})
        (self.vt / "chat_history/kuro_01/new.json").write_text("[{}]")
        delta = recovery.post_backup_delta(self.dest, self.root)
        gateway = delta["stores"][recovery.GATEWAY]
        self.assertEqual(gateway["rows"], {})
        changes = gateway["operations"]["requests"]
        self.assertEqual(changes["added"][0]["id"], "after")
        self.assertEqual(changes["removed"][0]["id"], "late")
        self.assertEqual(changes["changed"][0]["before"]["state"], "pending")
        self.assertEqual(changes["changed"][0]["after"]["state"], "unknown")
        self.assertEqual([row["id"] for row in changes["unknownAfter"]], ["in-flight", "keep-id"])
        commands = delta["stores"][recovery.WORK]["operations"]["commands"]
        self.assertEqual(len(commands["unknownBefore"]), 1)
        self.assertEqual(commands["unknownAfter"], [])
        self.assertNotEqual(commands["changed"][0]["before"]["digest"],
                            commands["changed"][0]["after"]["digest"])
        self.assertEqual(delta["rewritten"], 1)
        self.assertFalse(delta["dispatch"])

    def test_unstable_set_has_no_selected_attempt(self):
        original = recovery.stores.snapshot
        def snapshot(*args, **kwargs):
            result = original(*args, **kwargs)
            self.gateway.claim(uuid4().hex, "sig", "ai.send", "kuro_01", "history")
            return result
        with patch.object(recovery.stores, "snapshot", snapshot):
            receipt = recovery.create_recovery_set(self.root, self.dest)
            for _ in range(2):
                receipt = recovery.create_recovery_set(self.root, self.dest, resume=True)
        self.assertEqual(receipt["status"], "partial")
        self.assertNotIn("selected", receipt)
        with self.assertRaisesRegex(ValueError, "no stable"):
            recovery.restore_recovery_set(self.dest, self.copy)
        self.assertFalse(self.copy.exists())
        self.assertEqual(list(self.dest.glob("attempt-*")), [])
        success = recovery.create_recovery_set(self.root, self.dest, resume=True)
        self.assertEqual(success["selected"], 4)
        self.assertFalse(success["resume"])
        with self.assertRaisesRegex(ValueError, "not resumable"):
            recovery.create_recovery_set(self.root, self.dest, resume=True)

    def test_pending_erasures_google_and_deliveries_are_inert(self):
        self.gateway.db.execute("INSERT INTO erasures VALUES (?,?,?,?,?,?)",
                                ("in-flight", "yumi_01", "history", "p", "fixture", "pending"))
        core = self.state / "core/work.sqlite3"
        with closing(sqlite3.connect(core, isolation_level=None)) as db:
            db.execute("INSERT INTO schedule_google_operations VALUES (?,?,?)",
                       ("remote-id", "fixture", json.dumps(dict(state="unknown"))))
            db.execute("""INSERT INTO schedule_notification_deliveries
                (id,item_id,original_date,rule_revision,channel,state) VALUES (?,?,?,?,?,?)""",
                ("delivery-id", self.event["id"], "2026-12-27", 1, "desktop", "unknown"))
            recovery.create_recovery_set(self.root, self.dest)
            db.execute("UPDATE schedule_google_operations SET payload=?", (json.dumps(dict(state="applied")),))
            db.execute("UPDATE schedule_notification_deliveries SET state='delivered'")
        self.gateway.db.execute("UPDATE erasures SET phase='done'")
        changed = recovery.post_backup_delta(self.dest, self.root)["stores"]
        for table in ("schedule_notification_deliveries", "schedule_google_operations"):
            proof = changed["core/work.sqlite3"]["operations"][table]
            self.assertEqual(proof["changed"], proof["unknownBefore"])
            self.assertEqual(proof["unknownAfter"], [])
            self.assertEqual(len(proof["changed"]), 1)
        self.assertEqual(changed[recovery.GATEWAY]["operations"]["erasures"]["changed"][0]["id"], "in-flight")
        result = recovery.restore_recovery_set(self.dest, self.copy)
        self.assertEqual(result["links"]["erasures"], 1)
        with closing(recovery.stores.readonly(self.copy / "local_state/core/work.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT state FROM schedule_notification_deliveries").fetchone()[0], "unknown")

    def test_interrupted_publication_resumes_with_same_snapshot(self):
        publish = recovery._publish
        def interrupt(path, receipt):
            if receipt.get("selected"):
                raise OSError("disk full")
            publish(path, receipt)
        with patch.object(recovery, "_publish", interrupt), self.assertRaises(OSError):
            recovery.create_recovery_set(self.root, self.dest)
        with patch.object(recovery.stores, "snapshot", side_effect=AssertionError("duplicate")):
            member = self.dest / "attempt-1/stores/workspace.sqlite3"
            data = member.read_bytes()
            member.write_bytes(data + b"corrupt")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                recovery.create_recovery_set(self.root, self.dest, resume=True)
            member.write_bytes(data)
            sidecar = member.with_name(member.name + "-wal")
            sidecar.touch()
            with self.assertRaisesRegex(ValueError, "sidecar"):
                recovery.create_recovery_set(self.root, self.dest, resume=True)
            sidecar.unlink()
            receipt = recovery.create_recovery_set(self.root, self.dest, resume=True)
        self.assertEqual(receipt["selected"], 1)
        self.assertEqual(recovery.restore_recovery_set(self.dest, self.copy)["links"]["missingBindings"], 0)

    def test_corrupt_or_missing_members_do_not_publish_partial_restore(self):
        self.gateway.db.execute("INSERT INTO bindings VALUES ('kuro_01','missing','project')")
        receipt = recovery.create_recovery_set(self.root, self.dest)
        self.assertIn("missing-history", receipt["attempts"][0]["issues"])
        folder = self.dest / "attempt-1"
        for member in ("memory.zip", "stores/verified.json", "stores/work.sqlite3"):
            path = folder / member
            data = path.read_bytes()
            path.write_bytes(data + b"corruption")
            with self.assertRaises(ValueError):
                recovery.restore_recovery_set(self.dest, self.copy)
            with self.assertRaises(ValueError):
                recovery.post_backup_delta(self.dest, self.root)
            self.assertFalse(self.copy.exists())
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                recovery.restore_recovery_set(self.dest, self.copy)
            self.assertFalse(self.copy.exists())
            path.write_bytes(data)
