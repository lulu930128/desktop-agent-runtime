"""Failure isolation in the real SQLite owner and asyncio scheduler."""
import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import uuid4

from test_agent_workspace import WorkFixture, change
from open_llm_vtuber.agent_workspace import author, store
from open_llm_vtuber.agent_workspace.runtime import Workspace
from open_llm_vtuber.agent_workspace.store import Journal, WorkError, pack, stamp


class IsolationTests(IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.desk = Workspace(NS(paused=set(), channels={}))
        self.db = self.desk.journal = Journal(Path(temp.name) / "workspace.sqlite3")
        self.addCleanup(self.db.close)
        self.connection = self.db.db
        self.calls = []

    def change(self, action, **kw):
        return self.db.execute(dict(operation=uuid4().hex, action=action, **kw), {"a", "b"}, {})

    def job(self, actor, **kw):
        return self.change("create", actors=[actor], mode=kw.pop("mode","discuss"), topic="case", **kw)["job"]

    async def run_step(self, job, step):
        self.calls.append((step["actor"], step["phase"]))
        self.db.finish(step, dict(text="ok", speech="test"), "baseline")

    async def run_queue(self, run=None):
        self.desk._run = run or self.run_step
        worker = asyncio.create_task(self.desk._drive())
        try:
            async def wait():
                while self.desk.active or self.desk.wake.is_set() or self.db.ready():
                    if worker.done():
                        return
                    await asyncio.sleep(0)
            await asyncio.wait_for(wait(), 3)
            self.assertFalse(worker.done())
            self.assertEqual(self.desk.status()["state"], "ready")
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    async def test_bad_json_actor_count_and_missing_steps_are_local(self):
        broken = [self.job("a") for _ in range(6)]
        intact = self.job("b")
        for sql, key in zip([
            "UPDATE steps SET result='[' WHERE job=?",
            "UPDATE jobs SET actors='{}' WHERE id=?",
            "DELETE FROM steps WHERE job=?",
            "UPDATE steps SET actor='b' WHERE job=?",
            "UPDATE steps SET result='false' WHERE job=?",
            "UPDATE jobs SET due='today' WHERE id=?",
        ], broken):
            self.connection.execute(sql, (key,))
        await self.run_queue()
        self.assertEqual(self.calls, [("b", "write")])
        self.assertEqual(self.db.job(intact)["state"], "completed")
        self.assertEqual(self.db.counts()["blocked"], len(broken))
        self.assertEqual(len(self.db.overview()["jobs"]), len(broken) + 1)
        self.assertEqual(self.connection.execute("SELECT result FROM steps WHERE job=?", (broken[0],)).fetchone()[0],"[")
        self.db.recover()
        for key in broken:
            self.assertEqual(self.db.detail(key)["problem"], "work_data_invalid")
            with self.assertRaisesRegex(WorkError, "work_data_invalid"):
                self.change("resume", job=key, retryUnknown=True)
            self.assertEqual(self.change("cancel", job=key)["state"], "cancelled")
        self.assertFalse(self.db.ready())

    async def test_cooldowns_keep_valid_evidence_and_corrupted_reads_never_dispatch(self):
        due = stamp() + 60_000
        bad = [self.job("a", mode="research") for _ in range(3)]
        payloads = ['{"retryAt":', pack(dict(deferUntil="next")),
                    pack(dict(attempts=[1,dict(source="arxiv",retryAt=due)]))]
        for key, value in zip(bad, payloads):
            self.connection.execute("UPDATE steps SET result=? WHERE job=? AND phase='read'",(value, key))
        self.assertEqual(self.db.source_cooldowns(), {"arxiv":due})
        self.assertEqual(self.desk.status()["state"], "ready")
        self.job("b")
        await self.run_queue()
        self.assertEqual(self.calls, [("b","write")])
        self.assertEqual(self.db.counts()["blocked"], 3)

    async def test_receipt_failure_and_task_cancellation_are_not_model_retries(self):
        broken, normal = self.job("a"), self.job("b")

        async def lost(job, step):
            if job["id"] == broken:
                raise ValueError("malformed response")
            await self.run_step(job, step)

        await self.run_queue(lost)
        first = self.db.step(broken, 0)
        self.assertEqual(first["state"], "unknown")
        self.assertEqual(self.db.job(normal)["state"], "completed")
        self.db.recover()
        with self.assertRaisesRegex(WorkError, "model_result_unknown"):
            self.change("resume", job=broken)
        self.change("resume", job=broken, retryUnknown=True)
        late = self.db.claim(broken, self.db.step(broken,0))
        self.db.lost_receipt(broken, 0, first["attempt"])
        self.assertEqual(self.db.step(broken,0)["state"], "running")
        self.assertTrue(self.db.finish(late, dict(text="OK"), "base"))
        more = self.job("a")

        async def cancelled(job, step):
            raise asyncio.CancelledError()

        await self.run_queue(cancelled)
        self.assertEqual(self.db.job(broken)["state"], "completed")
        self.assertEqual(self.db.step(more, 0)["state"], "unknown")
        self.assertEqual(self.calls, [("b","write")])

    async def test_cancelled_replay_does_not_hide_or_start_another_request(self):
        key = self.job("a")
        await self.run_queue()
        self.change("readAloud", job=key, step=0)
        self.change("cancel", job=key)
        self.assertFalse(self.db.ready())
        self.change("readAloud", job=key, step=0)
        await self.run_queue()
        self.assertEqual(self.calls, [("a","write"), ("a","speak")])
        self.assertEqual([s["state"] for s in self.db.steps(key)], ["done","cancelled","done"])
        self.assertEqual(self.db.job(key)["state"], "completed")
        self.change("readAloud", job=key, step=0)
        self.connection.execute("UPDATE steps SET actor='b' WHERE seq=3 AND job=?",(key,))
        await self.run_queue()
        self.assertEqual(self.db.job(key)["state"], "blocked")
        self.assertEqual(len(self.calls), 2)

    async def test_global_sql_failure_stops_claims_but_status_still_works(self):
        key = self.job("a")
        with patch.object(self.db, "claim", side_effect=sqlite3.OperationalError()):
            await self.desk._drive()
        self.assertEqual(self.desk.status()["state"], "failed")
        self.assertFalse(self.calls)
        self.assertEqual(self.db.step(key,0)["state"], "queued")
        self.desk.failure = ""
        with patch.object(self.db, "counts", side_effect=sqlite3.DatabaseError()):
            self.assertEqual(self.desk.status()["state"], "failed")
        self.assertEqual(self.desk.failure, "DatabaseError")

    async def test_malformed_highlight_never_obscures_another_publication(self):
        a, b = self.job("a"), self.job("b")
        await self.run_queue()
        self.connection.execute("UPDATE steps SET result='[false]' WHERE job=?", (b,))
        self.assertEqual(self.db.highlight()["id"],a)
        self.assertEqual(self.db.detail(b)["problem"], "work_data_invalid")
        self.change("seen",job=b)
        self.assertEqual(self.db.counts()["unread"], 1)


class WorkflowTests(WorkFixture):
    def test_deferred_author_reopens_at_reset_and_does_not_repeat_other_steps(self):
        start = 1800000000000
        reset = start + 5000
        with patch.object(store, "stamp", return_value=start):
            job = self.create(mode="research", actors=["a","b"])
            for index in range(2):
                self.finish(job, index, query="lunar cycle")
            self.finish(job, 2, items=[dict(ref="first")])
            limited = dict(http=429, source="crossref", retryAt=reset, error="paper_http_429")
            self.db.finish(self.claim(job, 3), dict(attempts=[limited]), "", error=limited["error"])
            self.finish(job, 4, text="kept")
            before = self.db.steps(job)
            self.reopen()
            self.assertEqual(self.db.source_cooldowns(), {"crossref":reset})
            desk = Workspace(NS(paused=set()))
            desk.journal = self.db
            self.assertEqual(desk._dispatch(job, reset-1), reset)
            self.assertEqual(self.db.wait_seconds(start, reset), 5)
            self.assertEqual(self.db.counts()["deferredReads"], 1)
            self.assertEqual(self.db.counts()["nextDue"], reset)
            self.assertEqual(self.db.step(job, 3)["state"], "queued")
            self.command(change("pause", job=job))
            self.assertNotIn(job, self.db.ready(reset))
            self.command(change("resume", job=job))
        with patch.object(store, "stamp", return_value=reset):
            self.assertEqual(self.db.source_cooldowns(), {})
            self.finish(job, 3, attempts=[dict(http=200, source="crossref")], items=[dict(ref="second")])
            self.assertEqual(self.db.steps(job)[:3], before[:3])
            self.assertEqual(self.db.step(job, 4), before[4])
            read = self.db.step(job, 3)
            self.assertNotIn("deferUntil", read["result"])
            self.assertIsNone(read["error"])
            self.assertEqual([a["http"] for a in read["result"]["attempts"]], [429, 200])

    def test_highlight_is_a_private_read_of_published_unseen_work_only(self):
        first = self.command(change("create", mode="discuss", actors=["a","b"], topic="Peer % Review"))["job"]
        self.finish(first, text="my paper", takeaway="note 1")
        self.finish(first, 1, text="other paper", takeaway="note 2")
        self.finish(first, 2, text="joint", takeaway="a finding")
        self.assertIsNone(self.command(dict(action="highlight"))["highlight"])
        self.db.complete(self.db.job(first), [])
        second = self.create()
        self.assertEqual([r["id"] for r in self.db.overview(query="peer %")["jobs"]], [first])
        self.assertEqual([r["id"] for r in self.db.overview(query="%")["jobs"]], [first])
        self.assertFalse(self.db.overview(actor="third",query="peer")["jobs"])
        self.assertEqual([r["id"] for r in self.db.overview(query="topic")["jobs"]], [second])
        preview = self.command(dict(action="highlight"))["highlight"]
        self.assertEqual((preview["actor"],preview["id"],preview["takeaway"]), ("a", first, "a finding"))
        self.assertEqual(self.db.overview()["unread"], 1)
        desk = Workspace(NS(paused=set()))
        desk.journal = self.db
        public = desk.status()
        self.assertEqual(public["unread"], 1)
        self.assertNotIn("a finding", str(public))
        self.assertNotIn(first, str(public))
        self.assertNotIn("Peer", str(public))
        self.command(change("seen",job=first))
        self.assertIsNone(self.command(dict(action="highlight"))["highlight"])
        with self.assertRaises(ValueError):
            self.command(dict(action="highlight",actor="a"))
        with self.assertRaises(ValueError):
            self.command(dict(action="overview",query=[]))

    def test_private_context_follows_baseline_and_restored_version(self):
        desk = Workspace(None)
        desk.journal = self.db
        def context(actor="a", base="initial", query="晚安"):
            return asyncio.run(desk.context(actor, base, query))
        keep = self.create(evolve=True)
        growth = dict(traits={"interest":"biology", "style":"example", "view":"tentative"}, reason="new data")
        self.finish(keep, text="public", growth=growth)
        self.assertIsNone(context(query="上次的研究"))
        self.db.complete(self.db.job(keep), [])
        body, style = context()
        self.assertEqual(style, author.STYLES["example"])
        self.assertEqual(json.loads(body)["self"]["version"], 1)
        self.assertIsNone(context(query="截至2001年2月1日，你上次的研究"))
        self.assertIsNone(context(query="截至2001年2月29日，你上次的研究"))
        self.assertNotIn("authoredWork", body)
        self.assertIsNone(context("b", query="上次的研究"))
        self.assertIsNone(context(base="changed"))
        self.command(change("restore", actor="a", version=0, expected=1))
        self.assertIsNone(context())
        self.command(change("restore", actor="a", version=1, expected=2))
        body = json.loads(context(query="上次的研究")[0])
        self.assertEqual(body["self"]["sourceJob"], keep)
        self.assertEqual(body["self"]["restoredFrom"], 1)
        self.assertEqual(body["self"]["version"], 3)
        self.assertEqual(body["authoredWork"]["text"], "public")
        self.assertNotIn("reason", body["self"])
