"""KURO-PI-1227 P8. Synthetic inputs and deterministic display, no network or generative model."""
import asyncio
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
from test_turn_recall import MemoryCase
from kuro_launcher.memory_profiles import PROFILES
from open_llm_vtuber import character_memory_manager as memory, chat_history_manager as history
from open_llm_vtuber import personal_experience as experience
from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent
from open_llm_vtuber.agent.input_types import BatchInput, TextData, TextSource
from open_llm_vtuber.agent.output_types import SentenceOutput
from open_llm_vtuber.agent_workspace.runtime import Workspace
from open_llm_vtuber.agent_workspace.store import Journal, WorkError
from open_llm_vtuber.memory_semantics import local_encoder
from open_llm_vtuber.persona import Persona
from open_llm_vtuber.persona.turn import PersonaTurnContext


class Echo:
    """Expose every fixture marker reaching the provider, including via old assistant turns."""
    async def chat_completion(self, messages, system=None, **kwargs):
        self.input = system + json.dumps(messages, ensure_ascii=False)
        self.messages = messages
        yield "seen " + " ".join(sorted(set(re.findall(r"PI[A-Z]{3,}", self.input)))) + "."


class Visibility(MemoryCase):
    def setUp(self):
        super().setUp()
        os.environ[experience.SETTING] = ""
        self.actor = "fixtureKuro"
        self.peer = "fixtureYuki"
        self.thread = history.create_new_history(self.actor)

    def agent(self, actor=None, thread="", scope="inherit"):
        agent = BasicMemoryAgent(Echo(), "fixture", SimpleNamespace(extract_emotion=lambda _: []),
                                 segment_method="regex")
        agent.set_memory_from_history(actor or self.actor, thread)
        agent.project_memory = scope
        return agent

    def ask(self, agent, question="lighthouse", *, persona="fixture", turn=None):
        actor, thread = agent._memory_conf_uid, agent._memory_history_uid
        identity = turn or uuid4().hex
        context = PersonaTurnContext("fixture", Persona(actor, "test", "fixture", persona),
                                     actor, thread, "", identity, "ja-JP", "summary", "dual_lane", "")
        request = BatchInput([TextData(TextSource.INPUT, question)], metadata={"memory_turn_id": identity},
                             persona_turn=context)

        async def consume():
            return "".join([x.display_text.text async for x in agent.chat(request) if isinstance(x, SentenceOutput)])
        return asyncio.run(consume())

    def test_cross_month_correction_suppresses_source_in_both_history_views(self):
        turn = uuid4().hex
        old = "lighthouse PIOLD"
        with patch.object(history, "_now_iso", return_value="2026-01-31T23:59:59+08:00"):
            history.store_message(self.actor, self.thread, "human", old, turn_id=turn, completion="received")
            history.store_message(self.actor, self.thread, "ai", "PIOLD", turn_id=turn, completion="complete")
        memory.add_character_memory(self.actor, old, history_uid=self.thread, evidence=dict(
            observed_at="2026-01-31T23:59:59+08:00", character_id=self.actor, turn_id=turn))
        initial, = memory.list_character_memories(self.actor)
        with patch.object(memory, "_now_iso", return_value="2026-02-01T00:00:01+08:00"):
            self.assertTrue(memory.revise_character_memory(self.actor, "", initial["id"], "lighthouse PINEW",
                                                           expected_digest=memory.review_digest(initial)))
        self.assertEqual(self.ask(self.agent(), "截至2026-01-31 lighthouse"), "seen PIOLD.")
        for thread in [self.thread, "elsewhere"]:
            with self.subTest(thread=thread):
                self.assertEqual(self.ask(self.agent(thread=thread)), "seen PINEW.")
        self.assertIn(old, str(history.get_history(self.actor, self.thread)))
        active, = memory.list_character_memories(self.actor)
        self.assertTrue(memory.update_character_memory_status(self.actor, active["id"], "disabled"))
        self.assertEqual(self.ask(self.agent(thread=self.thread)), "seen .")
        self.assertTrue(memory.delete_character_memory(self.actor, active["id"]))
        self.assertEqual(self.ask(self.agent()), "seen .")

    def test_superseded_name_removes_only_original_source(self):
        for day, name in [("2026-01-31", "PIOLD"), ("2026-02-01", "PINEW")]:
            self.assertTrue(memory.add_character_memory(
                self.actor, "叫我" + name, memory_type="identity", history_uid=self.thread,
                evidence=dict(character_id=self.actor, turn_id=name, observed_at=day + "T08:00:00Z")))
        self.assertEqual(memory.suppressed_sources(self.actor), {(self.thread, "PIOLD")})
        self.assertEqual(self.ask(self.agent(), "叫我"), "seen PINEW.")

    def test_opt_out_before_formation_live_and_reopened(self):
        turn = uuid4().hex
        question = "PISECRET，請不要記住這一輪。"
        history.store_message(self.actor, self.thread, "human", question, turn_id=turn,
                              completion="received", capture_live_source=True)
        history.store_message(self.actor, self.thread, "ai", "PISECRET", turn_id=turn, completion="complete")
        self.assertTrue(history.get_history(self.actor, self.thread)[-1]["memory_excluded"])
        agent = self.agent()
        self.assertEqual(self.ask(agent, question, turn=turn), "seen PISECRET.")
        agent.handle_interrupt("PISECRET")
        for label, reader in [("live", agent), ("restart", self.agent(thread=self.thread))]:
            with self.subTest(case=label):
                self.assertEqual(self.ask(reader), "seen .")
        messages = history.get_history(self.actor, self.thread)
        event = dict(type="tool_call", summary="PISECRET", detail=dict(turn_id=turn))
        self.assertFalse(agent.prepare_history_memory(messages, [event]))

    def test_interrupted_partial_keeps_withdrawal_boundary(self):
        agent = self.agent()
        agent._memory_turn_id = "active"
        agent._experience_turn = "active", ("old",)
        agent._add_message("earlier", "user")
        agent.handle_interrupt("PIPARTIAL")
        self.assertEqual(self.ask(agent), "seen .")

    def test_scoped_shared_provenance_onnx_and_lexical(self):
        memory.add_character_memory(self.actor, "lighthouse PISHARED", scope_level="global_user",
                                    evidence=dict(observed_at="2026-01-31T12:00:00Z", character_id=self.actor))
        memory.add_character_memory(self.actor, "lighthouse PIPRIVATE")
        root = Path(__file__).resolve().parents[1] / "models/retrieval"
        for hybrid in [False, True, False]:
            with self.subTest(hybrid=hybrid):
                for key, profile in PROFILES.items():
                    os.environ[key] = str(root / profile) if hybrid else ""
                self.assertEqual(bool(local_encoder()), hybrid)
                agent = self.agent(self.peer, scope="personal")
                self.assertEqual(self.ask(agent), "seen PISHARED.")
                self.assertIn("fixtureKuro", agent._llm.input)
                self.assertIn("2026-01-31", agent._llm.input)
                self.assertNotIn("PIPRIVATE", agent._llm.input)

    def test_current_central_revision_and_withdrawal_after_model_switch(self):
        thread = history.create_new_history(self.peer)
        agent = self.agent(self.peer, thread)
        cfg = dict(read=[dict(character_id=self.peer, project_id="")])
        row = dict(record_id="record", applicable=True, version=1, title="PIOLD",
                   sources=[dict(received_by_agent=self.actor, event_local_date="2026-01-31")])
        reads = []
        def respond(request):
            reads.append(request.url.params["role"])
            return httpx.Response(200, json=dict(items=[row], coverage="fixture"))
        with patch.object(experience, "settings", return_value=cfg), patch.object(
                experience, "client", lambda _: httpx.Client(base_url="http://fixture.invalid/",
                                                            transport=httpx.MockTransport(respond))):
            self.assertEqual(self.ask(agent, "我上次去過哪裡？"), "seen PIOLD.")
            self.assertIn(self.actor, agent._llm.input)
            turn = agent._memory_turn_id
            history.store_message(self.peer, thread, "human", "我上次去過哪裡？",
                                  turn_id=turn, completion="received")
            history.store_message(self.peer, thread, "ai", "PIOLD", turn_id=turn, completion="complete",
                                  experience_refs=agent.experience_references(turn))
            row.update(version=2, title="PINEW")
            agent._set_llm(Echo())
            self.assertEqual(self.ask(agent, "上一句呢？"), "seen PINEW.")
            row.update(applicable=False)
            agent = self.agent(self.peer, thread)
            self.assertEqual(self.ask(agent, "上一句呢？"), "seen .")
            self.assertEqual(reads, [self.peer] * 3)
            cfg["read"].clear()
            self.assertEqual(self.ask(agent, "我上次去過哪裡？"), "seen .")
            self.assertEqual(len(reads), 3)

    def test_growth_restart_restore_and_actor_binding(self):
        desk = Workspace(SimpleNamespace())
        path = self.root / "work.sqlite3"
        desk.journal = Journal(path)
        self.addCleanup(lambda: desk.journal.close())
        def command(action, **fields):
            return desk.journal.execute(dict(operation=uuid4().hex, action=action, **fields),
                                        {self.actor, self.peer}, {self.actor:"fixture", self.peer:"fixture"})
        job = command("create", mode="discuss", actors=[self.actor], topic="ink", evolve=True)["job"]
        db = desk.journal
        growth = dict(traits=dict(interest="PITRAIT", style="concise", view="testing"), reason="draft")
        db.finish(db.claim(job, db.step(job, 0)), dict(text="test", growth=growth), "fixture")
        db.complete(db.job(job), [])
        db.close()
        desk.journal = Journal(path)
        def read(actor, base="fixture"):
            agent = self.agent(actor, scope="role")
            desk.bind(SimpleNamespace(agent_engine=agent))
            return self.ask(agent, persona=base)
        self.assertEqual(read(self.actor), "seen PITRAIT.")
        self.assertEqual(read(self.peer), "seen .")
        self.assertEqual(read(self.actor, "different"), "seen .")
        command("restore", actor=self.actor, version=0, expected=1)
        self.assertEqual(read(self.actor), "seen .")
        with self.assertRaises(WorkError):
            command("restore", actor=self.actor, version=1, expected=1)
        command("restore", actor=self.actor, version=1, expected=2)
        self.assertEqual(desk.journal.current(self.actor)["version"], 3)
        self.assertEqual(read(self.actor), "seen PITRAIT.")
