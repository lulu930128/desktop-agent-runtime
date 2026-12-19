"""Synthetic correspondence in the real, isolated workspace journal."""
import asyncio
from pathlib import Path
import tempfile
from unittest import TestCase

import launcher_qt  # noqa: F401 - bootstrap the runtime checkout
from open_llm_vtuber.agent_workspace import peer_review, store, web_observation

K, Y = "kuro_01", "yumi_01"


class PeerHistory(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "mail.sqlite3"
        self.j = store.Journal(self.path)
        self.addCleanup(lambda: self.j.close())
        self.now = 0

    def period(self, actor, decision, *, offer=None, state="completed", source="arxiv", cited=True):
        self.now += 1
        job = f"{self.now:032x}"
        outcome = "saved" if offer else "rest"
        self.j.db.execute("""
            INSERT INTO jobs(id,series,mode,topic,actors,source,evolve,speak,repeatDays,
                             created,due,updated,state,outcome)
            VALUES(?,?,'explore','PRIVATE',?,'auto',0,0,0,?,?,?,?,?)
        """, (job, job, store.pack([actor]), self.now, self.now, self.now, state, outcome))
        steps = [("choose", decision)]
        if offer:
            paper = dict(source=source, title="Public title", label="S1.1", ref="same-public-paper",
                         level="abstract", abstract="Public abstract", ignored="PRIVATE")
            steps += [
                ("read", dict(items=[paper], query="PRIVATE")),
                ("write", dict(text="PRIVATE", citations=["S1.1"] if cited else [],
                               offer=dict(to=offer, source="S1.1", question="limits"))),
                ("save", dict(revision=job)),
            ]
        for seq, (phase, row) in enumerate(steps):
            self.j.db.execute("""
                INSERT INTO steps(job,seq,actor,phase,state,finished,result)
                VALUES(?,?,?,?,'done',?,?)
            """, (job, seq, actor, phase, self.now, store.pack(row)))
        return job

    def invite(self, sender=K, recipient=Y, *, topic="PRIVATE", **options):
        return self.period(sender, dict(topicId=topic), offer=recipient, **options)

    def answer(self, request, answer, actor=Y, **options):
        self.period(actor, dict(reply=dict(request=request, answer=answer)), **options)

    def choose(self, actor):
        return peer_review.context(self.j, actor, "choose", {})

    def test_outbound_display_limit_does_not_hide_pending_or_late_reply(self):
        with self.j.write():
            oldest = self.invite()
            for _ in range(120):
                self.invite(Y, K)
        self.assertEqual(len(peer_review.letters(self.j, Y)), 100)
        view = self.choose(Y)
        self.assertEqual([q["request"] for q in view["peerQuestions"]], [oldest])
        self.assertNotIn("PRIVATE", str(view))
        self.answer(oldest, "check_sample")
        self.assertNotIn("peerQuestions", self.choose(Y))
        display = asyncio.run(web_observation.read(self.j, Y, "library", dict(kind="peers")))["rows"]
        self.assertEqual(len(display), 100)
        self.assertEqual(display[0]["request"], oldest)
        self.assertEqual(display[0]["answer"], "check_sample")
        self.assertNotIn("excerpt", str(display))
        self.assertNotIn("PRIVATE", str(display))

    def test_first_valid_recipient_reply_and_same_topic_are_independent_of_recency(self):
        with self.j.write():
            late = self.invite(topic="older")
            previous = self.invite(topic="older")
            self.answer(previous, "replicate")
            for _ in range(105):
                self.answer(self.invite(topic="other"), "insufficient")
            self.answer(late, "PRIVATE")
            self.answer(late, "pass", actor=K)
            self.answer(late, "replicate", state="running")
        self.assertEqual(self.choose(Y)["peerQuestions"][0]["request"], late)
        self.answer(late, "check_sample")
        self.answer(late, "pass")
        self.answer(self.invite(topic="older"), "pass")
        latest = self.choose(K)["peerFeedback"]
        self.assertEqual([q["answer"] for q in latest], ["pass", "check_sample", "insufficient"])
        self.assertEqual(latest[1]["request"], late)
        self.assertNotIn("excerpt", str(latest))
        related = peer_review.context(self.j, K, "write", {}, topic="older")["peerFeedback"]
        self.assertEqual([q["answer"] for q in related], ["check_sample", "replicate"])
        self.assertNotIn("request", str(related))
        self.assertNotIn("PRIVATE", str(related))
        self.assertNotIn("peerFeedback", peer_review.context(self.j, Y, "write", {}, topic="older"))

    def test_rotation_advances_after_replies_and_two_new_arrivals_each_period(self):
        with self.j.write():
            original = {self.invite() for _ in range(117)}
        seen = set()
        for period in range(60):
            if period == 15:
                self.j.close()
                self.j = store.Journal(self.path)
            view = self.choose(Y)
            keys = [q["request"] for q in view["peerQuestions"]]
            self.assertEqual(len(set(keys)), 3)
            self.assertEqual(keys[0], f"{self.now:032x}")
            seen.update(keys)
            row = dict(choice="rest")
            output = dict(reply=keys[-1] + "/pass" if period % 2 else "", peerThrough="PRIVATE")
            peer_review.attach(row, output, view, [])
            self.assertEqual("reply" in row, bool(period % 2))
            self.assertNotIn("PRIVATE", str(row))
            with self.j.write():
                self.period(Y, row)
                self.invite()
                self.invite()
        self.assertFalse(original - seen)

    def test_only_saved_cited_public_papers_between_distinct_known_roles_are_visible(self):
        with self.j.write():
            self.invite(cited=False)
            self.invite(state="blocked")
            self.invite(recipient=K)
            self.invite(sender="other")
            self.invite(source="private")
        for actor in (K, Y, "other"):
            self.assertEqual(self.choose(actor), {})
            self.assertEqual(peer_review.letters(self.j, actor), [])
