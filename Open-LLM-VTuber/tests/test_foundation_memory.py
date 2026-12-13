"""Offline recovery tests using only synthetic conversation files."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4
import zipfile

from open_llm_vtuber import chat_event_manager as events
from open_llm_vtuber import chat_history_manager as history
from open_llm_vtuber import personal_experience as experience
from open_llm_vtuber.character_memory_repository import CharacterMemoryRepository, memory_namespaces
from open_llm_vtuber.memory_maintenance import backup, restore


class Recovery(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        self.root = Path(folder.name).resolve()
        os.chdir(self.root)
        env = patch.dict(os.environ, KURO_MEMORY_ROOT=str(self.root / "memories"), KURO_MEMORY_ENCODER_DIR="")
        env.start()
        self.addCleanup(env.stop)
        self.actor = "synthetic"
        self.uid = history.create_new_history(self.actor)
        self.grant = str(uuid4())
        self.archive = self.root / "snapshot.zip"

    def capture(self, turn):
        with patch.object(experience, "capture_grant", return_value=self.grant):
            history.store_message(self.actor, self.uid, "human", "synthetic statement", turn_id=turn,
                                  project_id="demo", capture_live_source=True, completion="received")

    def event(self, uid):
        return events.store_history_event(conf_uid=self.actor, history_uid=uid, event_type="tool_call")

    def test_backup_round_trip_and_original_receipt_after_rename(self):
        first, second = uuid4().hex, uuid4().hex
        self.capture(first)
        self.capture(second)
        pending = experience.pending_dir(self.actor)
        job = pending / f"{UUID(first)}.json"
        request = json.loads(job.read_bytes())
        request["delivery_state"] = "submission_unknown"
        history._write_history(job, request)
        done = pending / f"{UUID(second)}.json"
        receipt = dict(status="no_new_record", formation_revision=1, source_event_id=experience.source_id(json.loads(done.read_bytes())))
        experience.finish(done, receipt)
        self.assertTrue(history.rename_history_file(self.actor, self.uid, "renamed"))
        backup(self.root, self.archive)
        copy = self.root / "copy"
        result = restore(self.archive, copy)
        self.assertTrue(result["verified"])
        os.chdir(copy)
        self.assertTrue(experience.centrally_managed_turn(self.actor, first))
        self.assertTrue(experience.centrally_managed_turn(self.actor, second))
        self.assertEqual(json.loads(job.read_bytes()), request)
        self.assertEqual(history.read_memory_source(copy, self.actor, self.uid, second)["history"], "renamed")
        with patch.object(experience, "capture_grant", return_value=self.grant):
            experience.reform_empty(self.actor, self.uid, second, 1)
        self.assertEqual(json.loads(done.read_bytes())["revision"], 2)

    def test_legacy_archive_has_an_explicit_coverage_warning(self):
        with zipfile.ZipFile(self.archive, "w") as out:
            out.writestr("manifest.json", json.dumps({"version": 1, "files": {}}))
        result = restore(self.archive, self.root / "legacy")
        self.assertIn("experience_state_not_covered", result["limitations"])

    def test_unrecognized_nested_file_is_not_restored(self):
        import hashlib
        name = "chat_history/a/.formation-receipts/locations/unrelated.json"
        with zipfile.ZipFile(self.archive, "w") as out:
            out.writestr(name, b"{}")
            out.writestr("manifest.json", json.dumps({"version": 2, "files": {name: hashlib.sha256(b"{}").hexdigest()}}))
        with self.assertRaises(ValueError):
            restore(self.archive, self.root / "invalid")
        self.assertFalse((self.root / "invalid").exists())

    def test_event_moves_and_late_callback_cannot_recreate_deleted_events(self):
        self.assertTrue(self.event(self.uid))
        self.assertTrue(history.rename_history_file(self.actor, self.uid, "next"))
        self.assertEqual(events.read_history_events(self.actor, self.uid), [])
        self.assertEqual(len(events.read_history_events(self.actor, "next")), 1)
        self.assertFalse(self.event(self.uid))
        self.assertTrue(history.delete_history(self.actor, "next"))
        self.assertFalse(self.event("next"))
        self.assertFalse(Path(events._event_path(self.actor, "next")).exists())

    def test_rename_failure_keeps_original_pair_and_never_overwrites_destination(self):
        self.assertTrue(self.event(self.uid))
        target = Path(history._get_safe_history_path(self.actor, "next"))
        rename = os.rename

        def fail_transcript(src, dst):
            if Path(dst) == target:
                raise OSError("simulated failure")
            return rename(src, dst)

        with patch.object(os, "rename", side_effect=fail_transcript):
            self.assertFalse(history.rename_history_file(self.actor, self.uid, "next"))
        self.assertEqual(len(events.read_history_events(self.actor, self.uid)), 1)
        self.assertFalse(target.with_suffix(".events.jsonl").exists())
        target.with_suffix(".events.jsonl").write_bytes(b"other")
        self.assertFalse(history.rename_history_file(self.actor, self.uid, "next"))
        self.assertEqual(target.with_suffix(".events.jsonl").read_bytes(), b"other")

    def test_failed_publish_does_not_leave_new_pending_operation(self):
        turn = uuid4().hex
        target = Path(history._get_safe_history_path(self.actor, self.uid))
        replace = os.replace

        def fail_source(src, dst):
            if Path(dst) == target:
                raise OSError("simulated failure")
            return replace(src, dst)

        with patch.object(os, "replace", side_effect=fail_source), self.assertRaises(OSError):
            self.capture(turn)
        self.assertFalse(experience.centrally_managed_turn(self.actor, turn))
        self.capture(turn)
        self.assertTrue(experience.centrally_managed_turn(self.actor, turn))

    def test_reject_incompatible_or_misplaced_memory_on_load_and_save(self):
        repo = CharacterMemoryRepository()
        for key in memory_namespaces("role", "project"):
            path = repo.store_path(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'{"entries":[]}')
            store = repo.load(key)
            repo.save(key, store)
            for field, value in [("version", 999), ("version", True), ("conf_uid", "wrong")]:
                with self.subTest(key=key, field=field, value=value):
                    original = path.read_bytes()
                    modified = repo.load(key)
                    modified[field] = value
                    with self.assertRaises(ValueError):
                        repo.save(key, modified)
                    self.assertEqual(path.read_bytes(), original)
                    path.write_text(json.dumps(modified), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        repo.load(key)
                    path.write_bytes(original)
