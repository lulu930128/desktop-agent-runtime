"""Windows isolation for the read-only publication and test-temp audit."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from devtools import lifecycle_audit as audit
from open_llm_vtuber.agent_workspace import lab_manifest, lab_runner, store


@unittest.skipUnless(os.name == "nt", "Windows owner pinning")
class Retention(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, KURO_AGENT_SPACES_ROOT=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.actor = next(iter(audit.SPACE_ACTORS))
        space = self.root / audit.SPACE_ACTORS[self.actor]
        self.project = space / "Projects" / "p"
        self.project.mkdir(parents=True)
        (space / ".actor-id").write_text(self.actor)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(store.SCHEMA)
        self.db.execute("""INSERT INTO jobs
            (id,series,mode,topic,actors,source,evolve,speak,repeatDays,created,due,updated,state)
            VALUES ('j','j','explore','',?,'fixture',0,0,0,0,0,0,'completed')""",
                        (json.dumps([self.actor]),))
        self.db.execute("""INSERT INTO steps(job,seq,actor,phase,state)
            VALUES ('j',0,?,'draft','completed')""",(self.actor,))

    def reserve(self, digit, *, legacy=False, unknown=False):
        suffix = digit * 64
        op = "personal:" + suffix
        ref = dict(actor=self.actor, job="j", seq=0, project="p")
        receipt = dict(ok=False, reason="personal_result_unknown", result="private output")
        path = None
        if not legacy:
            pub = dict(actor=self.actor, job="j", project="p", operation=op, previous=None)
            pub["inputs"] = lab_manifest.describe(lab_runner.snapshot(self.project, pub))
            output = {str(i):"YQ==" for i in range(12)}
            path = self.project / lab_runner.publish(self.project, output, publication=pub)
            ref.update(run=path.name, manifestHash=pub["manifestHash"], artifactCount=len(output))
            if not unknown:
                receipt = dict(ok=True, outputs=f"Projects/p/Runs/{path.name}",
                               manifestHash=pub["manifestHash"], artifactCount=len(output))
        self.db.executemany("INSERT INTO commands VALUES(?,?,?,0)", [
            ("lab-run:"+suffix, suffix, json.dumps(ref)), (op, suffix, json.dumps(receipt))])
        return path

    def test_unconfirmed_preserves_original_operations_without_recovery(self):
        self.reserve("a",legacy=True)
        self.reserve("b",unknown=True)
        self.db.execute("PRAGMA query_only=ON")
        with patch.object(store.Journal, "__init__", side_effect=AssertionError), \
                patch.object(lab_runner, "execute", side_effect=AssertionError):
            rows = audit.publication_evidence(self.db)
            self.assertEqual(rows, audit.publication_evidence(self.db))
        self.assertEqual([r["operation"] for r in rows], ["personal:"+x*64 for x in "ab"])
        self.assertEqual([r["decision"] for r in rows], ["review", "review"])
        self.assertIn("missing_checkpoint", rows[0]["issues"])
        self.assertIn("publication_receipt_mismatch", rows[1]["issues"])
        self.assertNotIn("private output", json.dumps(rows))

    def test_full_set_and_previous_independent_of_operation_order(self):
        first = self.reserve("c")
        self.reserve("b")
        self.reserve("a")
        self.db.execute("PRAGMA query_only=ON")
        rows = audit.publication_evidence(self.db)
        self.assertEqual([r["decision"] for r in rows], ["keep"] * 3)
        self.assertEqual(rows[1]["previous"], first.name)
        self.assertEqual(rows[0]["artifactCount"], 12)
        (first / "11").write_bytes(b"changed beyond preview")
        rows = audit.publication_evidence(self.db)
        self.assertEqual([r["decision"] for r in rows], ["review"] * 3)
        self.assertEqual(rows[2]["state"], "changed")
        self.assertIn("previous_unconfirmed", rows[0]["issues"])

    def test_actor_mismatch_and_missing_project(self):
        self.reserve("a",legacy=True)
        self.db.execute("UPDATE steps SET actor='unrelated'")
        self.project.rename(self.project.with_name("moved"))
        row, = audit.publication_evidence(self.db)
        self.assertEqual(row["decision"], "review")
        self.assertIn("project_not_found", row["issues"])
        self.assertIn("job_step_conflict", row["issues"])
        self.assertIsNone(row["artifactCount"])

    def test_never_follow_or_double_count_junctions(self):
        import _winapi
        run = self.root / "temp" / "run-example"
        a,b = (run / name for name in audit.SPACE_ACTORS.values())
        a.mkdir(parents=True)
        b.mkdir()
        (b / "sample").write_bytes(b"123")
        for source,target in [(a/"other",b), (b/"other",a), (a/"external",self.project)]:
            _winapi.CreateJunction(str(target),str(source))
            self.addCleanup(source.rmdir)
        receipt = audit.temp_exclusions(self.root)
        self.assertEqual(receipt["totals"]["bytes"], 3)
        self.assertEqual(receipt["totals"]["count"], 1)
        rows = receipt["exclusions"]
        self.assertEqual(sorted(r["boundary"] for r in rows), ["outside_or_unknown","same_run","same_run"])
        self.assertEqual(sum("pattern" in r for r in rows), 2)
        self.assertTrue(all(not r["countedViaLink"] and r["decision"] == "retain" for r in rows))
