"""Isolated persistent work, signatures, evidence and recovery. No live grants."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
from unittest import TestCase, IsolatedAsyncioTestCase

import httpx
from unittest.mock import patch
from uuid import uuid4

import launcher_qt  # noqa: F401 - bootstrap the runtime checkout
from kuro_launcher import tool_review
from kuro_launcher.agent_work_contract import check
from open_llm_vtuber.agent_workspace import author, group, literature, recall, store
from open_llm_vtuber.agent_workspace.store import Journal, WorkError


def change(action, **kwargs):
    return dict(operation=uuid4().hex, action=action, **kwargs)


class WorkFixture(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "tasks.sqlite3"
        self.db = Journal(self.path)
        self.addCleanup(lambda: self.db.close())
        self.known = {"a", "b", "third"}
        self.base = {actor: "initial" for actor in self.known}

    def reopen(self):
        self.db.close()
        self.db = Journal(self.path)

    def command(self, message):
        return self.db.execute(message, self.known, self.base)

    def create(self, mode="discuss", actors=None, **options):
        return self.command(change("create", mode=mode, actors=actors or ["a"], topic="topic", **options))["job"]

    def claim(self, job, step=0):
        return self.db.claim(job, self.db.step(job, step))

    def finish(self, job, step=0, **result):
        self.assertTrue(self.db.finish(self.claim(job, step), result, "initial"))


class WorkTests(WorkFixture):
    def test_actual_acceptance_and_retries_have_one_receipt_per_author(self):
        job = self.create(mode="research", actors=["a","b"])
        def accepted():
            return [e["actor"] for e in self.db.detail(job)["events"] if e["kind"] == "accepted"]
        self.assertEqual(accepted(), [])
        a = self.claim(job)
        self.assertEqual(accepted(), ["a"])
        self.db.finish(a, {}, "initial", error="paper_read_failed")
        self.command(change("resume", job=job))
        self.finish(job, 0, query="active learning")
        self.assertEqual(accepted(), ["a"])
        self.claim(job, 1)
        self.assertEqual(accepted(), ["a","b"])

    def test_assignment_receipts_survive_reopen_conflicts_rejected(self):
        body = change("create", mode="research", topic="", actors=["b", "a", "third"], speak=True)
        job = self.command(body)["job"]
        self.reopen()
        self.assertEqual(self.db.receipt(body["operation"])["receipt"]["job"], job)
        self.assertTrue(self.command(body)["replay"])
        self.assertEqual(len(self.db.overview()["jobs"]), 1)
        self.assertEqual([s["actor"] for s in self.db.steps(job) if s["phase"] == "speak"], body["actors"])
        with self.assertRaisesRegex(WorkError, "operation_conflict"):
            self.command(dict(body, topic="changed"))
        with self.assertRaisesRegex(WorkError, "agent_unavailable"):
            self.create(actors=["notregistered"])
        for bad in (dict(body, actors=["a", "a"]), dict(body, urls=[]),
                    dict(body, repeatDays=7), dict(body, evolve=1)):
            with self.assertRaises(ValueError):
                check(bad)

    def test_signature_binds_owner_request_and_action(self):
        request, owner = uuid4().hex, uuid4().hex
        body = change("pauseAgent", actor="a", paused=True)
        with patch.object(tool_review, "_signer", None):
            with patch.dict("os.environ", {tool_review.VERIFY_ENV: tool_review.launcher_verifier()}):
                signature = tool_review.sign_workspace(owner, request, body)
                self.assertTrue(tool_review.verify_workspace(owner, request, body, signature))
                self.assertFalse(tool_review.verify_workspace("other", request, body, signature))
                self.assertFalse(tool_review.verify_workspace(owner, "other", body, signature))
                self.assertFalse(tool_review.verify_workspace(owner, request, dict(body, actor="b"), signature))

    def test_crash_reruns_only_safe_reads_never_ambiguous_model_or_speech(self):
        job = self.create(mode="research", actors=["a", "b"])
        self.finish(job, 0, query="lunar cycle")
        ambiguous = self.claim(job, 1)
        self.claim(job, 2)
        speak = self.create(speak=True)
        self.finish(speak, text="done")
        self.claim(speak, 1)
        restart = change("restartAgent", actor="third")
        self.command(restart)
        self.reopen()
        self.assertEqual(self.db.job(job)["state"], "blocked")
        self.assertEqual(self.db.step(job, 1)["state"], "unknown")
        self.assertEqual(self.db.step(job, 2)["state"], "queued")
        self.assertEqual(self.db.step(speak, 1)["error"], "playback_unconfirmed")
        self.assertEqual(self.db.step(speak, 1)["state"], "done")
        self.assertEqual(self.command(restart)["error"], "restart_result_unknown")
        with self.assertRaisesRegex(WorkError, "model_result_unknown"):
            self.command(change("resume", job=job))
        self.command(change("resume", job=job, retryUnknown=True))
        retry = self.claim(job, 1)
        self.assertFalse(self.db.finish(ambiguous, {"query":"old"}, "initial"))
        self.assertTrue(self.db.finish(retry, {"query":"new"}, "initial"))
        self.assertEqual(self.db.step(job, 1)["result"]["query"], "new")
        self.assertEqual(self.db.step(job, 0)["result"]["query"], "lunar cycle")

    def test_paused_role_survives_restart_and_cancel_fences_late_sibling(self):
        self.command(change("pauseAgent", actor="b", paused=True))
        job = self.create(actors=["a", "b"])
        a = self.claim(job)
        self.command(change("cancel", job=job))
        self.assertFalse(self.db.finish(a, {"text":"late"}, "initial"))
        self.reopen()
        self.assertEqual(self.db.paused(), {"b"})
        self.assertNotIn(job, self.db.ready())
        with self.assertRaisesRegex(WorkError, "handoff_not_ready"):
            self.create(actors=["third"], parent=job)

    def test_growth_commits_with_publication_is_private_and_reversible(self):
        growth = dict(traits={"interest":"private", "style":"concise", "view":"hypothesis"}, reason="reason")
        keep = self.create(evolve=True)
        abandon = self.create(evolve=True)
        stale = self.create(evolve=True)
        for job in (keep, abandon, stale):
            self.finish(job, text="public", speech="speech", growth=growth)
        self.command(change("cancel", job=abandon))
        self.assertEqual(self.db.current("a")["version"], 0)
        self.db.complete(self.db.job(keep), [])
        self.assertEqual(self.db.current("a")["version"], 1)
        self.assertEqual(self.db.current("b")["version"], 0)
        handoff = author.summary(self.db.job(keep), self.db.steps(keep))
        self.assertNotIn("private", str(handoff))
        self.assertEqual(handoff["findings"][0]["author"], "a")
        other = self.create(actors=["b"], parent=keep)
        self.assertEqual(self.db.job(other)["parent"], keep)
        self.command(change("restore", actor="a", version=0, expected=1))
        self.db.complete(self.db.job(stale), [])
        self.assertEqual(self.db.current("a")["traits"], {})
        with self.assertRaisesRegex(WorkError, "version_changed"):
            self.command(change("restore", actor="a", version=1, expected=1))
        self.command(change("restore", actor="a", version=1, expected=2))
        self.assertEqual(self.db.current("a")["traits"], growth["traits"])
        self.base["a"] = "new"
        with self.assertRaisesRegex(WorkError, "base_changed"):
            self.command(change("restore", actor="a", version=1, expected=3))

    def test_repeat_waits_for_next_slot_without_repeating_failed_writes_or_denials(self):
        start = 1800000000000
        with patch.object(store, "stamp", return_value=start):
            for code, error in [(503,"paper_http_503"), (200,"paper_no_matches"), (None,"paper_read_failed")]:
                job = self.create(mode="research", repeatDays=1)
                self.finish(job, query="day")
                self.db.finish(self.claim(job, 1), dict(attempts=[dict(http=code,error=error)]), "", error=error)
                self.assertEqual(self.db.step(job, 1)["result"]["deferUntil"], start+86400000)
                self.assertEqual(self.db.job(job)["due"], start)
            for phase, code in [(1, 403), (1, 401), (2, 429)]:
                job = self.create(mode="research", repeatDays=1)
                self.db.finish(self.claim(job, phase), dict(attempts=[dict(http=code,retryAt=start+5000)]),
                               "", error="denied")
                self.assertEqual(self.db.job(job)["state"], "blocked")

    def test_repeated_denial_does_not_spin_on_one_off_job(self):
        job = self.create(mode="research")
        for _ in range(2):
            value = dict(attempts=[dict(http=429, retryAt=store.stamp()+5000)])
            self.db.finish(self.claim(job, 1), value, "", error="paper_http_429")
        self.assertEqual(self.db.job(job)["state"], "blocked")
        self.assertNotIn("deferUntil", self.db.step(job, 1)["result"])

    def test_group_replies_and_membership_are_bound_across_reopen_and_cancel(self):
        key = self.create(mode="group", actors=["a","b"], speak=True)
        self.assertEqual([s["phase"] for s in self.db.steps(key)], ["write","speak","write","speak"])
        voices = {"a":"Alpha","b":"Beta","third":"Third"}
        def view(job, seq):
            return group.discussion(self.db,self.db.job(job),self.db.step(job,seq),self.db.steps(job),voices,None)
        self.assertEqual(view(key, 0)["heard"], [])
        with self.assertRaisesRegex(ValueError,"speaker_order"):
            view(key, 2)
        self.finish(key, text="A reply", growth={"private":"no"}, speech="private translation")
        self.assertEqual(view(key, 2)["heard"], [dict(author="Alpha",text="A reply")])
        self.finish(key, 1, target=0, status="completed")
        self.finish(key, 2, text="B reply")
        self.finish(key, 3, target=2, status="unavailable")
        self.db.complete(self.db.job(key),[])
        self.assertIsNone(recall.authored_note(self.path, "a", "最近的研究"))
        self.assertEqual(recall.authored_note(self.path,"b","上次群聊")["text"],"B reply")
        self.reopen()
        with self.assertRaisesRegex(WorkError,"members_changed"):
            self.create(mode="group", actors=["a","third"], parent=key)
        with self.assertRaises(ValueError):
            self.create(mode="group",actors=["a"])
        follow = change("create", mode="group", topic="next", actors=["b","a"],parent=key)
        newer = self.command(follow)["job"]
        self.assertEqual(self.command(follow)["job"], newer)
        self.assertEqual(self.db.job(newer)["series"], key)
        self.assertEqual(self.db.job(key)["nextJob"], newer)
        with self.assertRaisesRegex(WorkError,"group_continued"):
            self.create(mode="group", actors=["a","b"],parent=key)
        self.finish(newer, text="abandoned draft")
        self.command(change("cancel",job=newer))
        again = self.create(mode="group", actors=["a","b"],parent=key)
        history = view(again,0)["previous"]
        self.assertEqual(len(history),1)
        self.assertEqual(history[0]["replies"], [dict(author="Alpha",text="A reply"),dict(author="Beta",text="B reply")])
        self.assertNotIn("private",str(self.db.detail(again)))
        self.assertNotIn("abandoned",str(view(again,0)))
        self.assertEqual([j["id"] for j in self.db.overview()["jobs"]], [again,newer])

    def test_group_history_page_and_model_context_are_independent(self):
        actors = ["a","b"]
        job = self.command(change("create",mode="group",actors=actors,topic="first question"))["job"]
        first = job
        for n in range(33):
            for i in range(2):
                self.finish(job, i, text=f"reply {n} by {actors[i]}")
            self.db.complete(self.db.job(job),[])
            job = self.create(mode="group", actors=actors,parent=job)
        page = self.db.detail(job)["dialogue"]
        self.assertEqual(len(page["turns"]),30)
        before = self.db.detail(page["older"])["dialogue"]
        self.assertEqual(before["turns"][0]["id"], first)
        engine = SimpleNamespace(_short_term_memory_token_budget=5,_estimate_text_tokens=len)
        data = group.discussion(self.db,self.db.job(job),self.db.step(job,0),self.db.steps(job),
                                {"a":"Alpha","b":"Beta"}, engine)
        self.assertEqual(len(data["previous"]),1)
        self.assertTrue(data["earlierOmitted"])
        self.assertIn("reply 32",str(data["previous"]))
        self.assertEqual(self.db.overview(query="first question")["jobs"][0]["id"], job)

    def test_distinguish_mentions_author_labels_and_distinct_papers_after_restart(self):
        job = self.command(change("create", mode="research", actors=["a", "b"], topic="行星光譜"))["job"]
        paper = dict(label="S1.1", ref="doi:10.1000/a", title="Example", url="https://doi.org/10.1000/a",
                     date="2024", level="abstract", abstract="source")
        papers = [paper, dict(paper,label="S2.1"),
                  dict(paper,label="S2.2",ref="doi:10.1000/b",url="https://doi.org/10.1000/b")]
        self.finish(job, 0, query="spectrum")
        self.finish(job, 1, query="planet")
        self.finish(job, 2, items=papers[:1])
        self.finish(job, 3, items=papers[1:])
        self.finish(job, 4, text="first [S1.1]", citations=["S1.1"])
        self.finish(job, 5, text="second [S2.1] [S2.2]", citations=["S2.1","S2.2"])
        self.finish(job, 6, text="both [S1.1] [S2.1] and [S2.2] confirmed [S1.1]",
                    citations=["S1.1","S2.1","S2.2"])
        self.db.complete(self.db.job(job), papers)
        self.reopen()
        detail = self.db.detail(job)
        counts = dict(mentions=4, labels=3, sources=2)
        self.assertEqual(detail["steps"][6]["citationCounts"], counts)
        self.assertEqual(detail["steps"][4]["citationCounts"], dict(mentions=1, labels=1, sources=1))
        self.assertNotIn("citationCounts", self.db.step(job, 6))
        self.assertEqual(recall.authored_note(self.path, "a", "回顧你的行星光譜研究")["phase"], "write")
        note = recall.authored_note(self.path, "a", "回顧你寫的行星光譜研究彙整")
        self.assertEqual(note["phase"], "synthesis")
        self.assertEqual(note["citationCounts"], counts)
        self.assertEqual(sorted(r["collectedBy"] for r in note["references"]), ["a","b","b"])
        self.assertIsNone(recall.authored_note(self.path, "b", "回顧你寫的行星光譜研究彙整"))
        self.assertTrue(recall.requested("你上次的彙整"))
        self.assertFalse(recall.requested("幫我彙整下面的文章"))

        rows = author.paper_rows(detail["steps"])
        refs = author.summary(detail, detail["steps"])["references"]
        reduced = author.synthesis_evidence(rows, refs)
        self.assertEqual([p["label"] for p in reduced], ["S1.1","S2.2"])
        self.assertEqual(reduced[0]["alsoListedAs"], ["S2.1"])
        self.assertNotIn("alsoListedAs", rows[0])
        rows[1]["abstract"] += " updated"
        self.assertEqual(len(author.synthesis_evidence(rows, refs)), 3)

    def test_joint_review_names_participants_without_taking_their_private_notes(self):
        job = self.command(change("create", mode="research", actors=["a","b","third"], topic="行星光譜"))["job"]
        one = dict(label="S1.1", ref="doi:10.1000/a", title="Observed", url="https://doi.org/10.1000/a",
                   date="2024", level="abstract", abstract="READ-ONLY-ABSTRACT")
        papers = [one, dict(one, label="S2.1"), dict(one, label="S3.1", ref="doi:10.1000/c", title="Similar")]
        for seq, paper in enumerate(papers):
            self.finish(job, seq, query="spectrum", angle="PRIVATE-ANGLE")
            self.finish(job, 3+seq, items=[paper])
            self.finish(job, 6+seq, text="long draft "+str(seq)+" ["+paper["label"]+"]",
                        citations=[paper["label"]], takeaway="takeaway "+str(seq),
                        growth={"interest":"PRIVATE-NOTE"}, speech="PRIVATE-VOICE")
        self.finish(job, 9, text="joint [S1.1]", citations=["S1.1"], takeaway="consensus")
        question = "回顧上次你們共同研究行星光譜時，哪一篇只有一位引用？"
        self.assertIsNone(recall.authored_note(self.path, "b", question))
        self.db.complete(self.db.job(job), papers)
        self.reopen()
        own = recall.authored_note(self.path, "b", "回顧上次你個人的行星光譜研究")
        self.assertNotIn("jointPublication", own)
        self.assertIsNone(recall.authored_note(self.path, "d", question))
        work = recall.authored_note(self.path, "b", question)
        self.assertEqual(work["actor"], "b")
        self.assertEqual(work["phase"], "write")
        self.assertEqual(work["text"], "long draft 1 [S2.1]")
        joint = work["jointPublication"]
        self.assertEqual(joint["sources"], self.db.detail(job)["sourceCredits"])
        self.assertEqual((joint["distinctSources"], joint["sharedSources"]), (2, 1))
        for request in ("你們上次研究的兩份個人稿合計幾篇不同來源？", "只看你們上次的研究，各自引用哪些論文？"):
            self.assertEqual(recall.authored_note(self.path, "a", request)["jointPublication"], joint)
        self.assertEqual([row["ref"] for row in joint["sources"]], ["doi:10.1000/a","doi:10.1000/c"])
        self.assertEqual(joint["sources"][0]["citedBy"], [{"actor":"a","labels":["S1.1"]},
                                                         {"actor":"b","labels":["S2.1"]}])
        self.assertEqual(joint["sources"][1]["citedBy"], [{"actor":"third","labels":["S3.1"]}])
        self.assertEqual([r["actor"] for r in joint["contributions"]], ["a","b","third","a"])
        self.assertEqual(joint["contributions"][-1],
                         dict(actor="a",phase="synthesis",takeaway="consensus"))
        for field in ("PRIVATE-","READ-ONLY-", "long draft 2", "long draft 0"):
            self.assertNotIn(field, str(work))
        self.assertEqual(recall.authored_note(self.path, "b", "回顧你們上次的研究彙整")["jointPublication"], joint)
        self.assertIsNone(recall.authored_note(self.path, "b", "回顧你寫的行星光譜研究彙整"))
        self.assertNotIn("jointPublication", recall.authored_note(self.path, "third", "你們的研究只看你的個人稿"))
        # An individual draft exists on day one. Nothing was published until day two.
        from datetime import datetime
        with self.db.write():
            self.db.db.execute("UPDATE steps SET finished=? WHERE job=?", (
                int(datetime(2026, 4, 11, 23, 59).timestamp()*1000), job))
            self.db.db.execute("UPDATE events SET stamp=? WHERE job=? AND kind='published'", (
                int(datetime(2026, 4, 12, 0, 1).timestamp()*1000), job))
        for boundary in ("as of 2026-04-11", "截至 2026年4月11日", "截至 2026年4月31日"):
            with self.subTest(boundary=boundary):
                self.assertIsNone(recall.authored_note(self.path, "b", boundary+" "+question))
        self.assertEqual(recall.authored_note(self.path, "b", "2026/4/12為止"+question)["jointPublication"], joint)
        self.assertEqual(recall.authored_note(self.path, "b", "前回の共同研究で誰が引用した？")["jointPublication"], joint)
        with self.db.write():
            self.db.db.execute("UPDATE jobs SET actors=? WHERE id=?", ('["a","third"]',job))
        self.assertIsNone(recall.authored_note(self.path, "b", question))
        self.assertIsNone(recall.authored_note(self.path, "b", "上次的工作成果"))

    def test_recall_matches_published_own_work_across_reopen_and_quiet_cycles(self):
        paper = dict(label="S1.1", ref="doi:10.1000/a", title="Example", url="https://doi.org/10.1000/a", level="abstract")
        first = self.command(change("create", mode="research", actors=["a"], topic="行星光譜", repeatDays=1))["job"]
        self.finish(first, query="planet spectra")
        self.finish(first, 1, items=[paper])
        self.finish(first, 2, text="result [S1.1]", citations=["S1.1"])
        self.db.complete(self.db.job(first), [paper])
        last = first
        for index in range(2):
            key = self.db.job(last)["nextJob"]
            self.assertEqual(self.db.job(key)["parent"], first)
            self.finish(key, query="planet spectra")
            self.finish(key, 1, items=[paper])
            self.db.complete(self.db.job(key), [paper], quiet=True)
            last = key
        next_job = self.db.job(last)["nextJob"]
        self.assertEqual(self.db.job(next_job)["parent"], first)
        other = self.create(actors=["b"], parent=last)
        self.assertEqual(self.db.job(other)["parent"], first)
        self.finish(other, text="second-hand [P.S1.1]", priorCitations=["P.S1.1"])
        self.db.complete(self.db.job(other), [])
        from open_llm_vtuber.agent_workspace import web_observation as archive
        record = archive._revision(self.db, "b", other)
        self.assertEqual(record["sources"][0]["by"], "a")
        self.assertEqual(record["sources"][0]["label"], "P.S1.1")
        self.assertEqual(record["sources"][0]["ref"], paper["ref"])
        self.assertNotIn("result [S1.1]", str(record))
        with self.assertRaises(WorkError):
            archive._revision(self.db, "b", first)
        recent = self.create()
        self.finish(recent, text="newer")
        self.db.complete(self.db.job(recent), [])
        draft = self.create()
        self.finish(draft, text="cancelled")
        self.command(change("cancel", job=draft))
        self.reopen()
        def read(actor, query):
            return recall.authored_note(self.path, actor, query)
        selected = read("a", "回顧你的行星光譜研究")
        self.assertEqual(selected["job"], first)
        self.assertEqual(selected["selectedBy"], "topic")
        self.assertTrue(selected["authoredAt"].endswith("+00:00"))
        self.assertEqual(selected["references"][0]["url"], paper["url"])
        self.assertEqual(read("a", "最近的工作成果")["job"], recent)
        self.assertEqual(read("a", "研究 " + first.upper())["selectedBy"], "id")
        for question in ("研究 " + other, "研究 " + draft, "截至 2000-01-01 的研究", "研究茶葉"):
            self.assertIsNone(read("a", question))
        self.assertIsNone(read("third", "上次的研究"))
        info = read("b", "上次交接")
        self.assertEqual(info["references"][0]["collectedBy"], "a")
        self.assertEqual(info["references"][0]["label"], "P.S1.1")
        self.assertEqual(info["citationCounts"], dict(mentions=1, labels=1, sources=1))
        self.assertEqual(self.db.detail(other)["steps"][0]["citationCounts"], info["citationCounts"])
        self.assertNotIn("result [S1.1]", info["text"])

    def test_deadline_crossing_notify_once_and_replay_does_not_fork_series(self):
        day = 86400000
        start = 1800000000000
        papers = [dict(ref="doi:10.0000/test")]
        with patch.object(store, "stamp", return_value=start):
            job = self.create(mode="research", startAt=start//1000+1, repeatDays=1)
            self.assertEqual(self.db.ready(start), [])
        with patch.object(store, "stamp", return_value=start+3*day):
            self.assertLess(self.db.wait_seconds(start), 1)
            self.assertEqual(self.db.ready(), [job])
            self.finish(job, query="lunar cycle")
            self.finish(job, 1, items=papers)
            self.finish(job, 2, text="summary", speech="speech")
            self.db.complete(self.db.job(job), papers)
            successor = self.db.job(job)["nextJob"]
            self.assertEqual(self.db.job(successor)["due"], start + 3*day + 1000)
            self.assertFalse(self.db.has_new(self.db.job(successor), papers))
            self.assertEqual(self.db.overview()["unread"], 1)
            self.command(change("seen", job=job))
            self.command(change("readAloud", job=job, step=2))
            self.finish(job, 3, status="completed")
            self.db.complete(self.db.job(job), papers)
            self.command(change("readAloud", job=job, step=2))
            self.command(change("cancel", job=job))
            self.assertEqual(self.db.job(job)["state"], "completed")
            self.assertEqual(self.db.job(job)["nextJob"], successor)
        self.finish(successor, query="lunar cycle")
        self.finish(successor, 1, items=papers)
        self.db.complete(self.db.job(successor), papers, quiet=True)
        self.assertEqual(self.db.overview()["unread"], 0)
        self.assertEqual(self.db.step(successor, 2)["state"], "skipped")
        self.assertEqual(len(self.db.overview()["jobs"]), 3)

    def test_local_plan_schema_guides_output_and_never_replaces_validation(self):
        local = author.response_schema("plan", False, local=True)["properties"]
        self.assertNotIn("pattern", author.response_schema("plan", False)["properties"]["focus"])
        self.assertRegex("conversational memory", local["query"]["pattern"])
        self.assertRegex("retrieval-augmented generation", local["query"]["pattern"])
        self.assertRegex("", local["focus"]["pattern"])
        self.assertNotRegex("", local["query"]["pattern"])
        self.assertNotRegex("temporal 來源", local["focus"]["pattern"])
        self.assertNotRegex("dates, owners", local["focus"]["pattern"])
        for focus in ("secret is X", "temporal 來源", "personal 12345678"):
            with self.assertRaisesRegex(WorkError, "invalid_public_keywords"):
                author.record(dict(query="time", focus=focus, angle="方法", question="問題"), "plan", [], "", False)

    def test_local_findings_cite_the_selected_records_only(self):
        papers = [{"label":"S3.1"},{"label":"S3.2"}]
        schema = author.response_schema("write", True, local=True, papers=papers)
        self.assertEqual(schema["properties"]["findings"]["items"]["properties"]["source"]["enum"],
                         ["S3.1","S3.2"])
        self.assertEqual(schema["required"], ["findings", "takeaway", "speech", "growth"])
        regular = author.response_schema("write", True, papers=papers)
        self.assertIn("text", regular["properties"])
        self.assertIn("text", author.response_schema("write", False, local=True)["properties"])
        data = dict(findings=[dict(source="S3.2", point="能驗證更正。"),
                              dict(source="S3.1", point="這一篇缺少跨日分析。")], takeaway="有限制。")
        out = author.record(data, "write", papers, "ja-JP", False, structured=True)
        self.assertEqual(out["text"], "能驗證更正。 [S3.2]\n\n這一篇缺少跨日分析。 [S3.1]")
        self.assertEqual(out["citations"], ["S3.2", "S3.1"])
        self.assertNotIn("text", data)
        for invalid in (None, [], ["S3.1"], [dict(point="參考。")], [dict(source="S1.1", point="別人的資料")],
                        [dict(source="S3.1", point="夾帶 [S3.2]")], [dict(source="S3.2", point="")],
                        [dict(source="S3.1", point="https://example.com/")]):
            with self.assertRaises(WorkError):
                author.record(dict(text="猜測 [S3.1]", findings=invalid), "write", papers,
                              "ja-JP", False, structured=True)

    def test_local_lead_reviews_each_author_with_their_own_evidence(self):
        papers = [{"label":s} for s in ("S3.1","S2.2","S1.1")]
        authors = {"note1":("Mira",["S1.1"]), "note2":("Kuro",["S2.2"]), "note3":("Yuki",["S3.1"])}
        schema = author.response_schema("synthesis", False, local=True, papers=papers, reviews=authors)
        self.assertEqual(schema["properties"]["note2"]["items"]["properties"]["source"]["enum"], ["S2.2"])
        row = dict(note1=[dict(source="S1.1", point="記憶衝突。")],
                   note2=[dict(source="S2.2", point="時間定位。")],
                   note3=[dict(source="S3.1", point="此題不能外推。")],
                   comparison="各自涵蓋不同部分。", limitation="都未直接比較。", proposal="以相同題目重測。")
        def publish(**changes):
            return author.record({**row, **changes}, "synthesis", papers, "ja-JP", False,
                                 structured=True, reviews=authors)
        text = publish()["text"]
        for expected in ("Mira", "Kuro", "Yuki", "時間定位。 [S2.2]", row["proposal"], row["limitation"]):
            self.assertIn(expected, text)
        for change in (dict(note2=row["note3"]), dict(note2=[]), dict(limitation=""),
                       dict(proposal="私自加上引用 [S3.1]")):
            with self.assertRaises(WorkError):
                publish(**change)

    def test_public_keywords_references_and_attributed_results(self):
        literature.validate_keywords("retrieval-augmented generation")
        for query in ("name@example.org", "https://example.org", "x 12345678", "secret is X", "abc\nDEF"):
            with self.assertRaises(WorkError):
                literature.validate_keywords(query)
        paper = literature.entry("arxiv", "2412.12345v2", "TITLE", ["Ada"], "2024", "summary")
        self.assertEqual(paper["url"], "https://arxiv.org/abs/2412.12345v2")
        self.assertIsNone(literature.entry("arxiv", "https://fake", "Title", [], "", ""))
        for invalid in ("claim", "fake [S1.2]", "https://unsupported.test [S1.1]"):
            with self.assertRaises(WorkError):
                author.record(dict(text=invalid), "write", [{"label":"S1.1"}], "ja-JP", False)
        valid = author.record(dict(text="claim [S1.1]", growth={"role":"admin"}), "write",
                              [{"label":"S1.1"}], "ja-JP", True)
        self.assertEqual(valid["citations"], ["S1.1"])
        self.assertTrue(valid["growthSkipped"])
        self.assertNotIn("growth", valid)

class LiteratureTests(IsolatedAsyncioTestCase):
    async def service(self, reply):
        papers = literature.Papers()
        await papers.close()
        papers.client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
        self.addAsyncCleanup(papers.close)
        return papers

    async def test_limited_source_does_not_stall_other_authors_or_change_explicit_choice(self):
        calls = []
        def reply(request):
            calls.append(request.url.host)
            if request.url.host == "api.openalex.org":
                return httpx.Response(429, headers={"Retry-After":"50"})
            paper = {"title":["Study"], "author":[{"family":"Doe"}], "DOI":"10.1234/sample", "abstract":"text"}
            return httpx.Response(200, json={"message":{"items":[paper]}})
        with patch.object(literature, "INTERVAL", dict.fromkeys(literature.ENDPOINTS,0)):
            provider = await self.service(reply)
            limited = await provider.search("conversational memory","openalex")
            self.assertEqual(limited["error"], "paper_http_429")
            self.assertGreater(limited["attempts"][0]["retryAt"], store.stamp())
            skipped = await provider.search("temporal reasoning","openalex")
            self.assertEqual(skipped["error"], "paper_source_cooling")
            result = await provider.search("long memory","auto",index=1)
        self.assertEqual(calls, ["api.openalex.org", "api.crossref.org"])
        self.assertEqual(result["items"][0]["ref"],"doi:10.1234/sample")
        self.assertEqual(result["attempts"][0]["error"], "paper_source_cooling")
        self.assertNotIn("http",result["attempts"][0])

    async def test_list_pacing_uses_response_headers_and_remembers_a_429_without_retry_after(self):
        def reply(request):
            return httpx.Response(429, headers={"x-rate-limit-limit":"2","x-rate-limit-interval":"3s"})
        provider = await self.service(reply)
        with patch.object(literature, "stamp", return_value=1800000000000):
            limited = await provider.search("speaker recognition", "crossref")
        self.assertEqual(provider.spacing["crossref"], 1.5)
        self.assertEqual(limited["attempts"][0]["retryAt"], 1800000003000)
        self.assertIn("sent", limited["attempts"][0])

    async def test_narrow_core_phrase_then_broader_keywords_only_on_no_results(self):
        requests = []
        def read(request):
            requests.append(request.url.params["search_query"])
            item = "" if len(requests)==1 else (
                "<entry><id>http://arxiv.org/abs/2601.00012v1</id><title>A &amp; B</title></entry>")
            return httpx.Response(200, text='<feed xmlns="http://www.w3.org/2005/Atom">'+item+"</feed>")
        provider = await self.service(read)
        with patch.dict(literature.INTERVAL, arxiv=0):
            found = await provider.search("event memory","arxiv",focus="attribution temporal")
            with self.assertRaises(WorkError):
                await provider.search("event memory","arxiv",focus="file:///local")
        self.assertEqual(requests, ['all:"event memory" AND (all:"attribution" OR all:"temporal")',
                                    'all:"event" AND all:"memory"'])
        self.assertEqual(found["attempts"][0]["count"],0)
        self.assertEqual(found["items"][0]["title"],"A & B")

    def test_parent_reference_cannot_collide_with_a_new_paper(self):
        parent=author.summary(dict(id="job",topic="topic"),[
            dict(phase="read", state="done",result=dict(items=[dict(label="S1.1",ref="doi:one",title="Paper")])),
            dict(phase="write",state="done",actor="a",result=dict(text="Prior claim [S1.1] [P.S1.1]"))
        ], handoff=True)
        self.assertEqual(parent["findings"][0]["text"].count("[P.S1.1]"),1)
        self.assertEqual(parent["references"][0]["label"],"P.S1.1")
        reply=author.record(dict(text="建議 [P.S1.1]"),"write",[],"ja-JP",False,handoff=parent)
        self.assertEqual(reply["priorCitations"], ["P.S1.1"])
        with self.assertRaises(WorkError):
            author.record(dict(text="Claim [P.S1.8]"),"write",[],"ja-JP",False,handoff=parent)
