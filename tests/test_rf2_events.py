"""RF2 event persistence at real conversation boundaries, synthetic inputs only."""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Event
from time import perf_counter
from types import ModuleType, SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from open_llm_vtuber import chat_event_manager as events, chat_history_manager as histories
from open_llm_vtuber import event_append
from open_llm_vtuber.agent.output_types import Actions, DisplayText, SentenceOutput
from open_llm_vtuber.agent.stateless_llm.reasoning import capability
from open_llm_vtuber.conversations import single_conversation as single, group_conversation as group


class EventTransactions(IsolatedAsyncioTestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        self.root = Path(scratch.name)
        os.chdir(self.root)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, KURO_MEMORY_ROOT=str(self.root/"memory"),
                                       KURO_MEMORY_ENCODER_DIR="", KURO_MEMORY_RERANKER_DIR="",
                                       KURO_LAUNCHER_SETTINGS_FILE=str(self.root/"settings.yaml")))
        self.k = histories.create_new_history("kuro")
        self.y = histories.create_new_history("yuki")
        self.args = dict(conf_uid="kuro", history_uid=self.k, event_type="tool_call")

    async def test_cancel_twice_drains_original_and_other_actor_is_independent(self):
        worker, release = Event(), Event()
        finish = event_append._finish

        def paused(stream, offset, data):
            if b"original" in data:
                worker.set()
                self.assertTrue(release.wait(10))
            finish(stream, offset, data)

        detail = {"nested": ["original"], "token": "unredacted"}
        with patch.object(event_append, "_finish", paused):
            task = asyncio.create_task(events.store_history_event_async(
                **self.args, detail=detail, compact_detail=False))
            try:
                self.assertTrue(await asyncio.to_thread(worker.wait, 10))
                detail["nested"].append("mutated")
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
                other = await events.store_history_event_async(
                    conf_uid="yuki", history_uid=self.y, event_type="model_usage")
                self.assertEqual(other.state, "committed")
                self.assertFalse(task.done())
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        row, = events.read_history_events("kuro", self.k, strict=True)
        self.assertEqual(row["detail"], {"nested": ["original"], "token": "[redacted]"})
        self.assertNotEqual(row["id"], other.event_id)

    async def test_not_written_vs_published_and_fsync_failure(self):
        notify = AsyncMock()
        with patch("os.replace", side_effect=PermissionError):
            failed = await events.store_history_event_async(**self.args, notify=notify)
        self.assertEqual(failed.state, "not_written")
        self.assertFalse(events.read_history_events("kuro", self.k, strict=True))
        with patch("os.fsync", side_effect=[None, OSError("interrupted")]) as sync:
            pending = await events.store_history_event_async(**self.args, notify=notify)
            self.assertEqual(sync.call_count, 2)
        self.assertEqual(pending.state, "pending")
        self.assertEqual([json.loads(call.args[0])["history_state"] for call in notify.await_args_list],
                         ["not_written", "pending"])
        for _ in range(2):
            row, = events.read_history_events("kuro", self.k, strict=True)
            self.assertEqual(row["id"], pending.event_id)

    async def test_skip_and_group_use_turn_identity_even_when_focus_changes(self):
        async def chat(batch):
            batch.metadata["_reasoning_turn"].begin(capability("openai_llm", "gpt-6-luna"))["status"] = "completed"
            ctx.history_uid = self.y
            ctx.character_config.conf_uid = "yuki"
            yield dict(type="tool_call_status", status="completed", tool_name="offline")

        for skip in (True, False):
            ctx = NS(character_config=NS(conf_uid="kuro", character_name="fixture", active_project_id="p"),
                     history_uid=self.k, agent_engine=NS(chat=chat))
            state = NS(conversation_history=[], memory_index={"a": 0}, group_queue=[])
            await group.handle_group_member_turn("a", state, {"a": ctx}, {"a": NS(send_text=AsyncMock())},
                AsyncMock(), ["a"], None, None, NS(task_list=[]), {"skip_history": skip})
            self.assertEqual(len(events.read_history_events("kuro", self.k)), int(not skip))
        row, = events.read_history_events("kuro", self.k, strict=True)
        self.assertEqual(row["detail"]["project_id"], "p")
        self.assertFalse(events.read_history_events("yuki", self.y, strict=True))

    async def test_close_while_worker_owns_intent(self):
        # Let asyncio.run cancel outstanding turns and shut its executor down.
        started, release = Event(), Event()
        finish = event_append._finish
        def pause(*args):
            started.set()
            self.assertTrue(release.wait(10))
            return finish(*args)
        async def shutdown():
            task = asyncio.create_task(events.store_history_event_async(**self.args))
            self.assertTrue(await asyncio.to_thread(started.wait, 10))
            asyncio.get_running_loop().call_later(.01, release.set)
            return task
        with patch.object(event_append, "_finish", pause):
            task = await asyncio.to_thread(lambda: asyncio.run(shutdown()))
        self.assertTrue(task.cancelled())
        self.assertEqual(len(events.read_history_events("kuro", self.k, strict=True)), 1)

    async def test_interleaved_tool_turns(self):
        # The baseline uses its own single-turn caller and event writer. Other
        # owners, fake model, real message persistence and display remain fixed.
        repo = Path(__file__).resolve().parents[1]
        def baseline(name):
            path = "Open-LLM-VTuber/src/open_llm_vtuber/" + name + ".py"
            env = {key: os.environ[key] for key in ("SystemRoot", "SystemDrive", "ProgramData",
                                                     "PATH", "TEMP", "TMP") if key in os.environ}
            source = subprocess.check_output(["git", "show", "2bc45e5:" + path], cwd=repo, env=env)
            module = ModuleType("open_llm_vtuber." + name.replace("/", "."))
            module.__package__ = module.__name__.rpartition(".")[0]
            module.__file__ = str(repo / path)
            exec(compile(source, str(repo / path), "exec"), module.__dict__)
            return module

        old = baseline("conversations/single_conversation")
        writer = baseline("chat_event_manager")
        writer.event_append = baseline("event_append")
        old.store_history_event = writer.store_history_event
        for module in (old, single, single, old):
            await self.run_pair(module)

    async def run_pair(self, module):
        starts, gaps, tool_times, first, idle = {}, [], [], [], []
        actors = {actor: histories.create_new_history(actor) for actor in ("kuro", "yuki")}
        finished = {}
        commit = module.store_history_event if module is not single else events._commit_event
        def timed(*args, **kw):
            result = commit(*args, **kw)
            finished[args[0] if args else kw["conf_uid"]] = perf_counter()
            return result

        async def run(actor, uid):
            async def chat(batch):
                turn = batch.metadata["_reasoning_turn"]
                turn.begin(capability("openai_llm", "gpt-6-luna"))["status"] = "completed"
                for i in range(12):
                    for status in ("running", "completed"):
                        starts[actor] = perf_counter()
                        yield dict(type="tool_call_status", tool_name=actor, tool_id=str(i), status=status)
                yield SentenceOutput(DisplayText("fixture"), "", Actions(), speech_lane=True)
                yield dict(type="speech_lane", state="silent")

            async def send(raw):
                payload = json.loads(raw)
                if payload.get("display_text", {}).get("text") == "fixture":
                    first.append(perf_counter()-start)
                if payload.get("type") == "tool_call_status" and payload["status"] == "completed":
                    tool_times.append(perf_counter()-starts[actor])
                if payload.get("text") == "conversation-chain-end":
                    idle.append(perf_counter()-finished[actor])
                await asyncio.sleep(0)

            ctx = NS(character_config=NS(conf_uid=actor, character_name=actor, human_name="user", avatar=""),
                     history_uid=uid, agent_engine=NS(chat=chat), tts_engine=None, asr_engine=None,
                     live2d_model=NS(extract_emotion=lambda _: []))
            result = await module.process_single_conversation(ctx, send, actor, "fixture", session_emoji="test")
            self.assertEqual(result, "fixture")

        async def heartbeat():
            while True:
                before = perf_counter()
                await asyncio.sleep(.001)
                gaps.append(perf_counter()-before)

        with ExitStack() as stack:
            stack.enter_context(patch.object(module if module is not single else events,
                "store_history_event" if module is not single else "_commit_event", timed))
            stack.enter_context(patch.object(module, "finish_pending_turns", return_value=(True, ["upsert"])))
            stack.enter_context(patch.object(module, "_load_tts_pronunciation_entries", return_value=[]))
            stack.enter_context(patch.object(module, "_load_speech_style_prompt", return_value=""))
            stack.enter_context(patch.object(module, "formation_policy_digest", return_value=""))
            stack.enter_context(patch("open_llm_vtuber.personal_experience.capture_grant", return_value=None))
            stack.enter_context(patch("open_llm_vtuber.conversations.tts_manager.prepare_audio_payload",
                side_effect=lambda audio_path, display_text, actions: dict(type="audio", display_text=display_text.to_dict())))
            pulse = asyncio.create_task(heartbeat())
            start = perf_counter()
            try:
                await asyncio.gather(*(run(*item) for item in actors.items()))
            finally:
                pulse.cancel()
                await asyncio.gather(pulse, return_exceptions=True)
        for actor, uid in actors.items():
            rows = events.read_history_events(actor, uid, strict=True)
            self.assertEqual([row["type"] for row in rows], ["tool_call"]*12+["model_usage", "memory_update"])
            self.assertEqual([row["detail"]["tool_id"] for row in rows[:12]], list(map(str, range(12))))
            self.assertTrue(all(row["detail"]["tool_name"] == actor for row in rows[:12]))
        self.assertEqual((len(first), len(tool_times), len(idle)), (2, 24, 2))
        def metrics(values):
            return [round(sorted(values)[(p*len(values)-1)//100]*1000, 3) for p in (50, 95, 100)]
        print(json.dumps(dict(label="candidate" if module is single else "2bc45e5",
            ms="p50/p95/max", heartbeat=metrics(gaps), first=metrics(first),
            tool=metrics(tool_times), commitToIdle=metrics(idle))), flush=True)
