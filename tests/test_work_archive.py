"""A work snapshot must remain inert until a separate, authorized adoption."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
import zipfile

from open_llm_vtuber.agent_workspace.store import Journal, WorkError, validate_database
from open_llm_vtuber.mcpp.operation_journal import Attempt, OperationJournal
from open_llm_vtuber import memory_maintenance as maintenance


class ArchiveTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.root = self.directory / "conversation"
        (self.root / "chat_history" / "a").mkdir(parents=True)
        (self.root / "chat_history/a/sample.json").write_text("[]")
        self.path = self.directory / "private/workspace.sqlite3"
        self.archive = self.directory / "private.zip"
        self.copy = self.directory / "restored"
        self.db = Journal(self.path)
        self.addCleanup(self.db.close)

    def create(self, mode="discuss", **kw):
        body = dict(action="create", operation=uuid4().hex, actors=["a","b"], topic="test", mode=mode, **kw)
        return self.db.execute(body, {"a","b"}, {"a":"old","b":"new"})["job"]

    def test_cli_workspace_is_explicit_verified_and_never_opened_as_a_worker(self):
        import os
        import subprocess
        import sys

        self.create()
        root = Path(__file__).resolve().parents[1]
        env = {key:value for key,value in os.environ.items() if not key.startswith("KURO_")}
        env["PYTHONPATH"] = os.pathsep.join([str(root / "Open-LLM-VTuber/src"), str(root)])
        def run(command, folder, *options):
            proc = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "open_llm_vtuber.memory_maintenance",
                command, folder, self.archive, *options], cwd=self.directory, env=env, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf8", "replace")[-500:])
            return json.loads(proc.stdout)
        record = run("backup", self.root, "--workspace", self.path)
        self.assertEqual(record["archive_version"], 3)
        self.assertTrue(record["workspace"])
        info = run("restore", self.copy)
        self.assertEqual(info["archive_version"], 3)
        self.assertTrue(info["verified"] and info["workspace"])
        self.assertTrue((self.copy / maintenance._WORK_MEMBER).is_file())
        self.assertFalse((self.copy / "agent-work/workspace.sqlite3").exists())

    def test_wal_copy_and_restore_preserve_all_owners_without_claims(self):
        key = self.create()
        self.create("group")
        self.create("research", repeatDays=1, startAt=2000000000)
        self.db.claim(key, self.db.step(key, 0))
        self.db._grow("a", "old", {"style": "brief"}, "fixture", None)
        receipts = OperationJournal(self.db)
        attempt = Attempt(("owner::tool", "target"),"owner-operation","b",None,"hist","turn","call")
        self.assertEqual(receipts.reserve(attempt, "schema", "policy"), "")
        self.assertTrue(Path(str(self.path)+"-wal").stat().st_size)
        (self.path.parent / "credential.txt").write_text("private")
        with patch.object(Journal, "recover", side_effect=AssertionError("No recovery during restore")):
            record = maintenance.backup(self.root, self.archive, workspace=self.path)
            self.assertTrue(record["workspace"])
            self.assertEqual(record["archive_version"],3)
            expected = list(self.db.db.iterdump())
            self.create()
            info = maintenance.restore(self.archive, self.copy)
            self.assertTrue(info["workspace"])
            self.assertEqual(info["files"],2)
            target = self.copy / maintenance._WORK_MEMBER
            self.assertEqual([f.name for f in target.parent.iterdir()], [target.name])
            self.assertFalse((self.copy / "agent-work/workspace.sqlite3").exists())
            with closing(sqlite3.connect(target.as_uri()+"?mode=ro",uri=True)) as db:
                validate_database(db,full=True)
                self.assertEqual(list(db.iterdump()), expected)
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0],"delete")
                self.assertEqual(db.execute("SELECT count(*) FROM steps WHERE state='running'").fetchone()[0],1)
        with closing(Journal(target)) as rebuilt:
            self.assertEqual(rebuilt.job(key)["state"],"blocked")
            self.assertEqual(rebuilt.step(key,0)["state"],"unknown")
            self.assertIn(attempt.operation,OperationJournal(rebuilt).pending("b"))
            self.assertEqual(rebuilt.current("a")["version"],1)
        self.assertEqual(self.db.job(key)["state"],"running")
        with self.assertRaises(FileExistsError):
            maintenance.restore(self.archive, self.copy)
        with self.assertRaises(FileExistsError):
            maintenance.backup(self.root, self.archive, workspace=self.path)

    def test_uncommitted_changes_are_not_included_and_v2_remains_explicit(self):
        original = self.create()
        self.db.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.db.execute("UPDATE jobs SET state='cancelled'")
            maintenance.backup(self.root, self.archive, workspace=self.path)
        finally:
            self.db.db.rollback()
        maintenance.restore(self.archive, self.copy)
        with closing(Journal(self.copy/maintenance._WORK_MEMBER)) as copy:
            self.assertEqual(copy.job(original)["state"],"queued")
        old = self.directory / "v2.zip"
        self.assertEqual(maintenance.backup(self.root, old)["archive_version"],2)
        info = maintenance.restore(old, self.directory / "v2")
        self.assertFalse(info["workspace"])
        self.assertEqual(info["archive_version"],2)

    def test_foreign_database_or_trigger_cannot_be_published_or_recovered(self):
        key = self.create()
        self.db.claim(key, self.db.step(key,0))
        self.db.db.execute("CREATE TRIGGER extra AFTER UPDATE ON jobs BEGIN DELETE FROM commands; END")
        with self.assertRaisesRegex(WorkError, "work_database_conflict"):
            maintenance.backup(self.root, self.archive, workspace=self.path)
        self.assertFalse(self.archive.exists())
        with self.assertRaisesRegex(WorkError,"work_database_conflict"):
            Journal(self.path)
        self.assertEqual(self.db.job(key)["state"],"running")
        self.assertTrue(self.db.receipt(key)["found"])
        self.db.db.execute("DROP TRIGGER extra")
        self.db.db.execute("ALTER TABLE jobs RENAME COLUMN source TO broken")
        with self.assertRaisesRegex(WorkError,"work_database_conflict"):
            Journal(self.path)

    def test_even_a_correct_digest_does_not_authorize_an_unrecognized_database(self):
        foreign = self.directory / "other.sqlite3"
        with closing(sqlite3.connect(foreign)) as db:
            db.execute("CREATE TABLE jobs(id INTEGER)")
            db.execute("PRAGMA user_version=1")
        for version, include in ((3,True),(2,True),(3,False)):
            data = foreign.read_bytes()
            name = maintenance._WORK_MEMBER
            files = {name:hashlib.sha256(data).hexdigest()} if include else {}
            with zipfile.ZipFile(self.archive, "w") as out:
                if include:
                    out.writestr(name,data)
                out.writestr("manifest.json",json.dumps(dict(version=version,files=files)))
            with self.assertRaises(ValueError):
                maintenance.restore(self.archive,self.copy)
            self.assertFalse(self.copy.exists())
