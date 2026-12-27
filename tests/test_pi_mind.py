"""KURO-PI-1227 r1. Synthetic papers, notifications and private workspace only."""
import asyncio
from hashlib import sha256
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import launcher_qt  # noqa: F401
import test_life_v3 as fixture
import test_peer_review_history as peers
from test_life_v3 import K, Y, at
from open_llm_vtuber.agent_workspace import lab_workspace, life_actions, life_social, peer_review, voice


class ResearchEvidence(unittest.TestCase):
    def test_excerpt_is_not_a_verified_file_read(self):
        digest = sha256(b"abstract and body").hexdigest()
        result = NS(structured_content=dict(text="abstract", sha256=digest))
        receipt = lab_workspace.file_result(result, "read_personal_file", {})
        self.assertEqual((receipt["ok"], receipt["reason"]), (False, "personal_read_incomplete"))
        item = life_actions.evidence(dict(purpose="read"), {}, [dict(level="abstract")], "activity")
        self.assertFalse(item["actions"])
        self.assertEqual(item["sources"][0]["level"], "abstract")

    def test_old_error_and_duplicate_are_not_counted_as_confirmed_dispatches(self):
        def read(ok, reason=None, **more):
            return dict(tool="read_personal_file", ok=ok, reason=reason, **more)
        pick = dict(purpose="read", reasoning=dict(tools=[
            read(False, "tool_error"), read(False, "no_progress_finish_task"),
            read(False, "invalid_personal_path", outcome="not_sent"),
            read(False, "personal_path_unavailable", outcome="failed"), read(True)]))
        item = life_actions.evidence(pick, {}, [], "activity")
        self.assertEqual(item["status"], "partial")
        self.assertEqual([a["outcome"] for a in item["actions"]],
                         ["legacy_error", "duplicate_stopped", "not_sent", "failed", "succeeded"])
        self.assertTrue(all("readRevision" not in a for a in item["actions"]))
        self.assertIn("1 / 2", life_actions.reflection(item, "activity"))

    def test_repeat_after_verified_success_does_not_invent_a_failed_read(self):
        pick = dict(purpose="read", reasoning=dict(tools=[
            dict(tool="read_personal_file", ok=True),
            dict(tool="read_personal_file", ok=False, reason="no_progress_finish_task")]))
        item = life_actions.evidence(pick, {}, [], "activity")
        self.assertEqual(item["status"], "confirmed")
        self.assertIn("1 / 1", life_actions.reflection(item, "activity"))

    def test_save_is_not_research_evidence(self):
        item = life_actions.evidence(dict(purpose="research"), {}, [], "saved")
        self.assertEqual(item["status"], "partial")


class ReciprocalReview(unittest.TestCase):
    for method in ("setUp", "period", "invite"):
        locals()[method] = getattr(peers.PeerHistory, method)

    def test_first_reply_returns_to_the_citing_author_even_with_a_shared_reference(self):
        for author, recipient in ((K, Y), (Y, K)):
            job = self.invite(author, recipient)
            self.assertEqual(peer_review.cue_target(self.j.db, author, job), recipient)
            reply = dict(reply=dict(request=job, answer="compare_baseline"))
            first = self.period(recipient, reply)
            again = self.period(recipient, reply)
            self.assertEqual(peer_review.cue_target(self.j.db, recipient, first), author)
            self.assertIsNone(peer_review.cue_target(self.j.db, recipient, again))
            self.assertIsNone(peer_review.cue_target(self.j.db, author, job))
            view = peer_review.context(self.j, author, "write", {}, topic="PRIVATE")
            feedback = view["peerFeedback"][0]
            self.assertEqual((feedback["to"], feedback["ref"], feedback["level"]),
                             (recipient, "same-public-paper", "abstract"))
            self.assertNotIn("request", feedback)
            self.assertEqual(peer_review.context(self.j, author, "choose", {})["peerFeedback"][0]["request"], job)
            self.assertNotIn("PRIVATE", str(feedback))
        for invalid in (self.invite(cited=False), self.invite(source="private")):
            self.assertIsNone(peer_review.cue_target(self.j.db, K, invalid))


class Integration(unittest.IsolatedAsyncioTestCase):
    for method in ("override", "persona", "model", "paper", "start", "stop", "settle", "pick",
                   "create", "enable_personal", "cmd", "enable", "wait_for", "asyncSetUp",
                   "letters", "decide"):
        locals()[method] = getattr(fixture.LifeV3, method)

    async def test_revisit_tracks_checked_read_without_copying_the_manuscript(self):
        def respond(data, receipts, system):
            if "decision" in data:
                return dict(text="Synthetic revision", takeaway="draft only")
            if data["topics"] and not receipts:
                return dict(output=dict(read_personal_file=dict(path=data["topics"][0]["actorRelativePath"])))
            return self.decisions[K]

        self.enable_personal(respond)
        self.pick(K, "new", title="Clouds")
        key = await self.enable(first=True)
        first = await self.settle(key, polls=3000)
        self.pick(K, "continue", topic=key)
        self.now = at(17, "09:00")
        job = await self.settle(first["nextJob"], polls=3000)
        decision = self.calls[-1][2]
        self.assertNotIn("Synthetic revision", str(decision))
        self.assertEqual(decision["topics"][0]["progress"]["saved"], 1)
        self.assertEqual(decision["handoff"]["job"], key)
        self.assertEqual(job["experience"]["actions"][0]["readRevision"], key)
        self.assertEqual(job["experience"]["change"], "unchanged")
        self.now = at(17, "14:00")
        self.pick(K, "rest")
        rest = await self.settle(job["nextJob"], polls=3000)
        self.assertEqual(rest["outcome"], "rest")
        self.assertTrue(rest["nextJob"])
        progress = self.calls[-1][2]["topics"][0]["progress"]
        self.assertEqual((progress["saved"], progress["lastChange"]), (2, "unchanged"))

    async def test_cited_source_takes_priority_and_duplicate_read_does_not_fill_window(self):
        self.enable_personal(lambda data, *_: dict(text="Ocean [S1.1]", takeaway="verified")
                             if "decision" in data else self.decisions[K])
        self.pick(K, "new", title="Clouds", query="ocean circulation")
        key = await self.enable(first=True)
        first = await self.settle(key)
        self.pick(K, "continue", topic=key, query="ocean circulation")
        self.now = at(17, "09:00")
        second = await self.settle(first["nextJob"])
        with self.db.write():
            for job in (key, second["id"]):
                self.assertEqual(self.db.step(job, 2)["result"]["citations"], ["S1.1"])
                read = self.db.step(job, 1)["result"]
                paper = read["items"][0]
                read["items"].insert(0, dict(paper, ref="doi:other", label="S1.2"))
                self.db.db.execute("UPDATE steps SET result=? WHERE job=? AND seq=1",
                                   (json.dumps(read), job))
        knowledge = life_actions.review(self.db.db, K)["knowledge"]
        self.assertEqual([p["source"] for p in knowledge], ["doi:10.1234/sample", "doi:other"])
        self.assertTrue(knowledge[0]["cited"])
        self.assertFalse(knowledge[1]["cited"])
        self.assertEqual(knowledge[0]["job"], second["id"])
        self.assertFalse(life_actions.review(self.db.db, Y))

    async def setup_share(self):
        self.letters()
        self.desktop.recipients = lambda actor: {"test": NS()}
        self.decide(K, "social", "share/" + Y)
        self.responses[K] = "A quiet idea"
        return await self.enable(Y, "two")

    async def test_exchange_respects_preferences_and_cannot_replay_after_restart(self):
        await self.setup_share()
        voice._owner(self.desktop).prefs.values["mode"] = "dnd"
        with patch.object(self.desk.pet_activity, "emit") as emit:
            key = await self.enable(first=True)
            await self.settle(key)
            self.assertFalse(any(c.args[1] == "peer" for c in emit.call_args_list))
        self.assertEqual(len(life_social.exchanges(self.db.db, Y)), 1)
        await self.stop()
        await self.start()
        voice._owner(self.desktop).prefs.values["mode"] = "daily"
        with patch.object(self.desk.pet_activity, "emit") as emit:
            self.desk.pet_activity.completed(self.db, self.db.steps(key))
            self.assertFalse(any(c.args[1] == "peer" for c in emit.call_args_list))

    async def test_reciprocal_duplicate_preserves_both_letters_but_signals_once(self):
        y = await self.setup_share()
        with patch.object(self.desk.pet_activity, "emit") as emit:
            await self.settle(await self.enable(first=True))
            self.pick(K, "rest")
            self.decide(Y, "social", "share/" + K)
            self.responses[Y] = self.responses[K]
            self.now = at(17, "09:00")
            await self.settle(y)
            self.assertEqual(len(life_social.exchanges(self.db.db, K)), 2)
            self.assertEqual([c.args for c in emit.call_args_list if c.args[1] == "peer"], [(Y, "peer")])

    async def test_pending_rechecks_dnd_after_restart_without_moving_publication(self):
        await self.setup_share()
        future = asyncio.get_running_loop().create_future()
        self.desktop.channels["fixture"] = {Y: "client"}
        self.host.current_conversation_tasks = {"client": future}
        key = await self.enable(first=True)
        await self.settle(key)
        stamp = self.db.job(key)["updated"]
        self.assertTrue(self.db.db.execute(
            "SELECT 1 FROM events WHERE job=? AND kind='cue_wait'", (key,)).fetchone())
        await self.stop()
        voice._owner(self.desktop).prefs.values["mode"] = "dnd"
        future.set_result(None)
        await self.start()
        self.desk.wake.set()
        for _ in range(100):
            row = self.db.db.execute(
                "SELECT reason FROM events WHERE job=? AND kind='peer_cue'", (key,)).fetchone()
            if row:
                break
            await asyncio.sleep(.005)
        self.assertEqual(row[0], "dnd")
        self.assertEqual(stamp, self.db.job(key)["updated"])

    async def test_busy_release_rechecks_and_does_not_duplicate_both_roles(self):
        await self.setup_share()
        future = asyncio.get_running_loop().create_future()
        self.desktop.channels["fixture"] = {Y: "client"}
        self.host.current_conversation_tasks = {"client": future}
        with patch.object(self.desk.pet_activity, "emit") as emit:
            key = await self.enable(first=True)
            await self.settle(key)
            self.assertFalse(any(c.args[1] == "peer" for c in emit.call_args_list))
            future.set_result(None)
            for _ in range(100):
                if any(c.args == (Y, "peer") for c in emit.call_args_list):
                    break
                await asyncio.sleep(.005)
            self.desk.pet_activity.completed(self.db, self.db.steps(key))
            self.assertEqual([c.args for c in emit.call_args_list if c.args[1] == "peer"], [(Y, "peer")])
        await self.stop()
        await self.start()
        with patch.object(self.desk.pet_activity, "emit") as emit:
            self.desk.pet_activity.completed(self.db, self.db.steps(key))
            self.assertFalse(any(c.args[1] == "peer" for c in emit.call_args_list))

    async def test_simultaneous_companion_cues_after_playback(self):
        self.desktop.recipients = lambda actor: {"test": NS()}
        self.decide(K, "companion")
        self.decide(Y, "companion")
        player = dict(job="fixture", seq=1)
        self.desk.playback_changed(player, True)
        with patch.object(self.desk.pet_activity, "emit") as emit:
            keys = [await self.enable(K), await self.enable(Y, "two")]
            self.now = at(17, "09:00")
            for key in keys:
                await self.settle(key)
            self.assertFalse(any(c.args[1] == "peer" for c in emit.call_args_list))
            self.desk.playback_changed(player, False)
            for _ in range(100):
                if any(c.args[1] == "peer" for c in emit.call_args_list):
                    break
                await asyncio.sleep(.005)
            self.assertEqual(sum(c.args[1] == "peer" for c in emit.call_args_list), 1)
            self.assertCountEqual([self.db.detail(key)["experience"]["companion"] for key in keys],
                                  ["queued", "coalesced"])
