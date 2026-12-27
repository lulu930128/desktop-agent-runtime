from dataclasses import replace
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, AsyncMock, patch
import os

from kuro_launcher.runtime_conf import build_runtime_conf
from open_llm_vtuber.config_manager import Config
from open_llm_vtuber.websocket_handler import WebSocketHandler
from open_llm_vtuber.agent.input_types import BatchInput, TextData, TextSource
from open_llm_vtuber.persona import Example, Exchange, resolve
from test_no_tool_query_truth import FixtureLLM

from open_llm_vtuber.service_context import ServiceContext


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "legacy.txt"
        self.ctx = ServiceContext()
        self.ctx.system_config = NS(tool_prompts={})
        self.ctx.character_config = NS(
            conf_name="fixture",
            conf_uid="fixture_01",
            persona_prompt="INLINE",
            persona_prompt_path=str(self.path),
            project_prompt_path="",
            tool_prompt_path="",
            response_style_prompt_path="",
            active_project_id="fixture",
        )
        self.ctx.agent_engine = Mock()

    async def test_blank_external_preserves_inline(self):
        self.path.write_text("\ufeff \n", encoding="utf-8")
        await self.ctx.refresh_system_prompt()
        self.assertIn("[Character Persona]\nINLINE", self.ctx.system_prompt)

    async def test_same_path_refresh_tracks_actual_content(self):
        self.path.write_text("first", encoding="utf-8")
        await self.ctx.refresh_system_prompt()
        before = self.ctx._agent_signature
        self.path.write_text("second", encoding="utf-8")
        await self.ctx.refresh_system_prompt()
        self.assertNotEqual(before, self.ctx._agent_signature)
        self.assertIn("second", self.ctx.agent_engine.set_system.call_args.args[0])


ROOT = Path(__file__).resolve().parents[1]


def config(key="yumi"):
    # The template supplies provider defaults. Never load the user's generated config.
    with (
        patch(
            "kuro_launcher.runtime_conf.find_base_conf",
            return_value=ROOT / "config_templates/conf.default.yaml",
        ),
        patch.dict(os.environ, {}, clear=True),
    ):
        data, role = build_runtime_conf(
            ROOT,
            ROOT / "characters" / (key + ".yaml"),
            None,
            "localhost",
            23456,
            "http://localhost",
            "localhost",
            18890,
            "A",
            "openai_llm",
            "B",
            "fixture",
            "C",
            "D",
            "E",
            "F",
            voice_id="yuki" if key == "yumi" else "kuro",
        )
    role.update(active_project_id="fixture")
    # Exercise a tool-free peer regardless of the local desktop's actual grants.
    if key == "yumi":
        role["agent_config"]["agent_settings"]["basic_memory_agent"].update(
            use_mcpp=False, mcp_enabled_servers=[]
        )
    return Config.model_validate(data)


class AdoptionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        for method in ("init_asr", "init_vad", "init_tts", "init_translate"):
            p = patch.object(ServiceContext, method)
            p.start()
            self.addCleanup(p.stop)
        for p in (
            patch(
                "open_llm_vtuber.service_context.Live2dModel",
                return_value=NS(
                    model_info={}, emo_str="", extract_emotion=lambda _: []
                ),
            ),
            patch(
                "open_llm_vtuber.agent.agent_factory.StatelessLLMFactory.create_llm",
                side_effect=lambda **kw: FixtureLLM(),
            ),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.config = config()
        self.default = ServiceContext()
        await self.default.load_from_config(self.config)
        self.ws = WebSocketHandler(self.default)
        self.a = await self.ws._init_service_context(AsyncMock(), "a")
        self.a.history_uid = "original"
        self.a.qt_history_context_id = "original-context"
        self.ws.client_contexts["a"] = self.a
        self.ws.client_connections["a"] = AsyncMock()
        self.ws.client_roles["a"] = "qt-primary"

    async def switch(self, data):
        return await self.ws.hot_switch_runtime_config(
            data, target_client_uid="a", request_id="fixture"
        )

    def selected_history(self):
        from open_llm_vtuber import chat_history_manager as history
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        env = patch.dict(os.environ, KURO_MEMORY_ROOT=str(Path(tmp.name) / "memory"))
        env.start()
        self.addCleanup(env.stop)
        actor = self.a.character_config.conf_uid
        selected = history.create_new_history(actor)
        history.store_message(actor, selected, "human", "selected")
        self.a.history_uid = selected
        self.a.agent_engine.set_memory_from_history(actor, selected)
        latest = history.create_new_history(actor)
        history.store_message(actor, latest, "human", "newest")
        history.touch_history_opened(actor, latest)
        self.assertEqual(history.get_resume_history_uid(actor), latest)
        return Path(history._get_safe_history_path(actor, selected)), latest

    async def test_rebuild_reloads_selected_older_history(self):
        path, _ = self.selected_history()
        old = self.a.agent_engine
        result = await self.ws.hot_switch_runtime_config(
            self.config.model_dump(), target_client_uid="a", request_id="rebuild", rebuild=True)
        self.assertIsNot(old, self.a.agent_engine)
        self.assertEqual(result["history_uid"], path.stem)
        self.assertEqual(self.a.history_uid, path.stem)
        self.assertEqual(self.a.agent_engine._memory_history_uid, path.stem)
        self.assertEqual(self.a.agent_engine._memory[-1]["content"], "selected")

    async def test_rebuild_preserves_context_on_corrupt_selection(self):
        path, _ = self.selected_history()
        before = [(c.agent_engine, c.config, c.history_uid) for c in (self.default, self.a)]
        for source in (path.with_suffix(".events.jsonl"), path):
            source.write_bytes(b"{")
            with self.assertRaises(ValueError):
                await self.ws.hot_switch_runtime_config(self.config.model_dump(), target_client_uid="a",
                                                        request_id=source.name, rebuild=True)
            self.assertEqual(source.read_bytes(), b"{")
            self.assertEqual(self.ws._last_switch["state"], "rejected")
            self.assertEqual(self.a.qt_history_context_id, "original-context")
            self.assertFalse(self.a.qt_profile_switching)
            self.assertEqual(before, [(c.agent_engine, c.config, c.history_uid) for c in (self.default, self.a)])
            self.assertEqual(self.a.agent_engine._memory[-1]["content"], "selected")
            self.ws.client_connections["a"].send_text.assert_not_awaited()
            source.unlink()

    async def test_project_resume_and_legacy_ws_fetch(self):
        path, latest = self.selected_history()
        data = self.config.model_dump()
        data["character_config"]["active_project_id"] = "other"
        result = await self.switch(data)
        self.assertEqual(result["history_uid"], latest)
        self.assertEqual(self.a.agent_engine._memory[-1]["content"], "newest")
        self.ws.client_roles["a"] = "frontend"
        await self.ws._route_message(self.ws.client_connections["a"], "a",
                                     dict(type="fetch-and-set-history", history_uid=path.stem))
        self.assertEqual(self.a.history_uid, path.stem)
        self.assertEqual(self.a.agent_engine._memory[-1]["content"], "selected")

    async def test_bindings_and_no_tools_reconnect(self):
        for key, name, enabled in (("kuro", "kuro", True), ("yumi", "yuki", False)):
            role = Config.model_validate(config(key).model_dump()).character_config
            self.assertEqual(
                (role.conf_name, role.conf_uid, role.live2d_model_name),
                (key, key + "_01", key),
            )
            self.assertEqual(role.tts_config.gpt_sovits_tts.voice_id, name)
            self.assertTrue(role.character_name.startswith(name.title()))
            self.assertEqual(resolve(role).persona_id, name)
            self.assertFalse(role.persona_prompt or role.persona_prompt_path)
            self.assertEqual(
                role.agent_config.agent_settings.basic_memory_agent.use_mcpp, enabled
            )
        self.a.agent_engine._memory.append({"role": "user", "content": "private A"})
        self.a.agent_engine._memory_conf_uid = "only-A"
        self.a.agent_engine._turn_chat_speech["policy"] = "only-A"
        with patch(
            "open_llm_vtuber.service_context.resolve",
            side_effect=AssertionError("disk reread"),
        ):
            b = await self.ws._init_service_context(AsyncMock(), "b")
        for other in (b, self.default):
            self.assertIsNot(other.agent_engine, self.a.agent_engine)
            self.assertFalse(other.agent_engine._memory)
            self.assertNotEqual(other.agent_engine._memory_conf_uid, "only-A")
            self.assertNotEqual(
                other.agent_engine._turn_chat_speech["policy"], "only-A"
            )
            self.assertEqual(other.persona_status(), self.a.persona_status())

    async def test_failure_before_publication_and_next_valid_reload(self):
        data = self.config.model_dump()
        role = data["character_config"]
        before = [
            (c.config, c.agent_engine, c.persona_status(), c.history_uid)
            for c in (self.default, self.a)
        ]
        role.update(conf_uid="other", persona_package_path="missing-manifest.yaml")
        with self.assertRaises(ValueError):
            await self.switch(data)
        role.update(persona_package_path="", persona_prompt="NEXT")
        with patch.object(
            self.a, "prepare_config", side_effect=RuntimeError("active failed")
        ):
            with self.assertRaisesRegex(RuntimeError, "active failed"):
                await self.switch(data)
        self.assertEqual(
            self.ws.get_launcher_status()["last_switch"]["state"], "rejected"
        )
        self.assertEqual(self.a.qt_history_context_id, "original-context")
        self.ws.client_connections["a"].send_text.assert_not_awaited()
        self.assertEqual(
            before,
            [
                (c.config, c.agent_engine, c.persona_status(), c.history_uid)
                for c in (self.default, self.a)
            ],
        )
        role["conf_uid"] = "yumi_01"
        agent = self.a.agent_engine
        agent._memory.append({"role": "assistant", "content": "keep"})
        receipt = await self.switch(data)
        self.assertIs(agent, self.a.agent_engine)
        self.assertEqual(agent._memory[-1]["content"], "keep")
        self.assertEqual(receipt["history_uid"], "original")
        status = self.ws.get_launcher_status()
        self.assertEqual(receipt["persona"], status["default_persona"])
        self.assertEqual(status["persona"], status["default_persona"])
        self.assertEqual(status["last_switch"]["state"], "adopted")
        self.assertIn("NEXT", agent._system)

    async def test_refresh_reaches_real_no_tool_composer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "project"
            path.write_text("OLD_PROJECT", encoding="utf-8")
            data = self.config.model_dump()
            data["character_config"]["project_prompt_path"] = str(path)
            await self.switch(data)
            agent = self.a.agent_engine

            async def ask():
                batch = BatchInput([TextData(TextSource.INPUT, "我累了")])
                return [event async for event in agent.chat(batch)]

            await ask()
            old = self.a.persona_status()
            path.write_text("NEW_PROJECT", encoding="utf-8")
            await self.ws.launcher_refresh_memory(target_client_uid="a")
            await ask()
            self.assertNotEqual(
                old["system_digest"], self.a.persona_status()["system_digest"]
            )
            self.assertEqual(self.default.persona_status(), self.a.persona_status())
            first, second = agent._llm.calls
            self.assertIn("OLD_PROJECT", first[1])
            self.assertIn("NEW_PROJECT", second[1])
            style = self.a.persona.expression("zh-TW")
            self.assertIn(style, second[1])
            self.assertNotIn(style, str(agent._memory))

    async def test_prompt_mode_keeps_first_system_through_tool_reply(self):
        agent = self.a.agent_engine
        agent.prompt_mode_flag = True
        agent._mcp_prompt_string = "PROMPT_MODE"
        agent._tool_executor = Mock()
        agent._tool_executor.process_tool_from_prompt_json.return_value = [
            {"name": "fixture"}
        ]

        async def execute(**kwargs):
            yield {
                "type": "final_tool_results",
                "results": [{"content": "fixture result"}],
            }

        agent._tool_executor.execute_tools = execute
        calls = []

        async def completion(messages, system, tools):
            calls.append(system)
            self.assertIsNone(tools)
            if len(calls) == 1:
                agent.set_system("NEXT_VERSION")
                yield '{"tool":"fixture","arguments":"{}","mcp_server":"test"}'
            else:
                yield "done"

        agent._llm.chat_completion = completion
        events = [item async for item in agent._openai_tool_interaction_loop([], [])]
        self.assertIn("done", events)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        self.assertIn(self.a.persona.static_text, calls[1])
        self.assertIn("PROMPT_MODE", calls[1])
        self.assertNotIn("NEXT_VERSION", calls[1])

    async def test_dispatch_freezes_styles_examples_and_static_across_provider_loops(
        self,
    ):
        from contextlib import nullcontext
        from open_llm_vtuber.agent.stateless_llm.claude_llm import AsyncLLM as Claude
        from open_llm_vtuber.mcpp.tool_manager import ToolManager
        from open_llm_vtuber.mcpp.types import ToolCallObject, ToolCallFunctionObject
        from open_llm_vtuber.persona.turn import PersonaTurnContext

        for mode in ("native", "Claude", "prompt"):
            with self.subTest(mode=mode):
                agent = self.a.agent_engine
                example = Example(id="fixture", locale="zh-TW", scene="support", source="test",
                                  turns=(Exchange(user="u", assistant="FROZEN_EXAMPLE"),))
                persona = replace(self.a.persona, examples=(example,))
                turn = PersonaTurnContext(
                    "FROZEN_SYSTEM",
                    persona,
                    "yumi_01",
                    "h",
                    "p",
                    "t",
                    "ja-JP",
                    "summary",
                    "dual_lane",
                    "FROZEN_SPEECH",
                )
                agent.persona = resolve(dict(persona_prompt="MUTABLE_PERSONA"))
                agent.set_system("MUTABLE_SYSTEM")
                agent._use_mcpp = True
                agent._tool_manager = ToolManager()
                agent._tool_executor = Mock()
                agent._tool_executor.turn_session.return_value = nullcontext()
                agent._tool_executor.process_tool_from_prompt_json.return_value = [
                    {"name": "fixture"}
                ]
                agent._mcp_prompt_string = "PROMPT_MODE"
                calls = []

                async def execute(**kwargs):
                    agent.set_system("CHANGED_DURING_TOOL")
                    if mode == "prompt":
                        # Exercise the existing prompt-mode branch after native dispatch.
                        agent.prompt_mode_flag = True
                    yield {
                        "type": "final_tool_results",
                        "results": [{"content": "fixture result"}],
                    }

                async def completion(messages, system, tools):
                    calls.append((system, tools))
                    if len(calls) == 1 and mode == "Claude":
                        yield dict(
                            type="tool_use_complete",
                            data=dict(name="fixture", id="1", input={}),
                        )
                        yield dict(type="message_stop")
                    elif len(calls) == 1:
                        yield [
                            ToolCallObject(
                                id="1", function=ToolCallFunctionObject("fixture", "{}")
                            )
                        ]
                    elif mode == "prompt" and len(calls) == 2:
                        yield '{"tool":"fixture","arguments":"{}","mcp_server":"test"}'
                    elif mode == "Claude":
                        yield dict(type="text_delta", text="done")
                        yield dict(type="message_stop")
                    else:
                        yield "done"

                agent._tool_executor.execute_tools = execute
                agent._llm = (
                    Claude.__new__(Claude) if mode == "Claude" else FixtureLLM()
                )
                agent._llm.chat_completion = completion
                batch = BatchInput(
                    [TextData(TextSource.INPUT, "今天好累")], persona_turn=turn
                )
                _ = [event async for event in agent.chat(batch)]
                self.assertEqual(len(calls), 3 if mode == "prompt" else 2)
                for system, _ in calls:
                    for marker in (
                        "FROZEN_SYSTEM",
                        "FROZEN_SPEECH",
                        "FROZEN_EXAMPLE",
                        persona.expression("zh-TW"),
                    ):
                        self.assertIn(marker, system)
                    self.assertNotIn("MUTABLE_SYSTEM", system)
                    self.assertNotIn("CHANGED_DURING_TOOL", system)
                if mode == "prompt":
                    self.assertIsNone(calls[-1][1])
                    self.assertIn("PROMPT_MODE", calls[-1][0])

    async def test_uid_round_trip_reopen_and_legacy_rollback(self):
        from open_llm_vtuber import chat_history_manager as history
        from open_llm_vtuber.character_memory_repository import (
            CharacterMemoryRepository,
        )

        roles = {key: config(key) for key in ("kuro", "yumi")}
        # Isolate storage and disable external discovery for this persistence fixture.
        for cfg in roles.values():
            cfg.character_config.agent_config.agent_settings.basic_memory_agent.use_mcpp = False
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"KURO_MEMORY_ROOT": tmp}),
            patch(
                "open_llm_vtuber.conversation_history_index._CONVERSATION_HISTORY_INDEX"
            ),
        ):
            previous = Path.cwd()
            os.chdir(tmp)
            try:
                threads = {}
                for key, cfg in roles.items():
                    uid = cfg.character_config.conf_uid
                    threads[key] = history.create_new_history(uid)
                    history.store_message(
                        uid, threads[key], "ai", "private-" + key, name=key
                    )
                    repo = CharacterMemoryRepository()
                    store = repo.load(uid)
                    store["entries"].append({"content": "memory-" + key})
                    repo.save(uid, store)
                for key in ("kuro", "yumi", "kuro"):
                    cfg = roles[key]
                    receipt = await self.switch(cfg.model_dump())
                    self.assertEqual(receipt["history_uid"], threads[key])
                    agent = self.a.agent_engine
                    self.assertEqual(agent._memory_conf_uid, key + "_01")
                    self.assertEqual(agent._memory[-1]["content"], "private-" + key)
                    self.assertEqual(
                        CharacterMemoryRepository().load(key + "_01")["entries"][0][
                            "content"
                        ],
                        "memory-" + key,
                    )
                for key, cfg in roles.items():
                    role = cfg.character_config
                    role.persona_package_path = ""
                    role.persona_prompt = "legacy"
                    restored = ServiceContext()
                    await restored.load_from_config(
                        Config.model_validate(cfg.model_dump())
                    )
                    restored.agent_engine.set_memory_from_history(
                        role.conf_uid, threads[key]
                    )
                    self.assertEqual(
                        restored.agent_engine._memory[-1]["content"], "private-" + key
                    )
                    self.assertEqual(
                        history.get_history(role.conf_uid, threads[key])[0]["name"], key
                    )
                    self.assertEqual(
                        CharacterMemoryRepository().load(role.conf_uid)["entries"][0][
                            "content"
                        ],
                        "memory-" + key,
                    )
                self.assertFalse(Path("chat_history/yuki_01").exists())
                self.assertFalse(
                    CharacterMemoryRepository().store_path("yuki_01").exists()
                )
            finally:
                os.chdir(previous)

    def test_legacy_style_never_borrows_another_role(self):
        from open_llm_vtuber.conversations import single_conversation as single

        items = [{"name": "other", "speech_style_prompt_ja": "wrong"}]
        with patch.object(single, "_load_model_dict_items", return_value=items):
            self.assertEqual(single._load_speech_style_prompt(self.a), "")
            items.append({"name": "yumi", "speech_style_prompt_ja": "own"})
            self.assertEqual(single._load_speech_style_prompt(self.a), "own")

    async def test_settled_request_cannot_publish_after_late_arrival(self):
        status = self.ws.get_launcher_status()
        self.assertEqual(status["switches_in_flight"], [])
        settled = await self.ws.settle_profile_switch("late", status["profile_owner"])
        self.assertEqual(settled["settled_request_id"], "late")
        data = self.config.model_dump()
        data["launcher_profile_id"] = "late"
        with self.assertRaisesRegex(RuntimeError, "already settled"):
            await self.ws.hot_switch_runtime_config(
                data, request_id="late", owner=status["profile_owner"]
            )
        with self.assertRaisesRegex(RuntimeError, "owner changed"):
            await self.ws.hot_switch_runtime_config(
                data, request_id="late", owner="previous-owner"
            )
        self.assertEqual(
            self.ws.get_launcher_status()["profile_id"], status["profile_id"]
        )
        self.ws.client_connections["a"].send_text.assert_not_awaited()

    async def test_reused_agent_failure_rolls_back_both_systems(self):
        data = self.config.model_dump()
        data["character_config"].update(persona_package_path="", persona_prompt="REPLACEMENT")
        before = self.ws.get_launcher_status()

        def fail_after_change(text):
            self.a.agent_engine._system = text
            raise RuntimeError("setter failed")

        with patch.object(self.a.agent_engine, "set_system", side_effect=fail_after_change):
            with self.assertRaisesRegex(RuntimeError, "setter failed"):
                await self.switch(data)
        after = self.ws.get_launcher_status()
        for field in ("persona", "default_persona", "current_history_uid"):
            self.assertEqual(after[field], before[field])
        self.assertEqual(self.a.qt_history_context_id, "original-context")
        self.ws.client_connections["a"].send_text.assert_not_awaited()

    async def test_refresh_is_atomic_when_default_setter_mutates_then_fails(self):
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "role"
            shutil.copytree(ROOT / "prompts/persona/yuki", package)
            data = self.config.model_dump()
            data["character_config"]["persona_package_path"] = str(package / "manifest.yaml")
            await self.switch(data)
            other = await self.ws._init_service_context(AsyncMock(), "unrelated")
            pair = (self.a, self.default)

            def identity(ctx):
                return (ctx.agent_engine, ctx.agent_engine._llm, ctx.history_uid,
                        getattr(ctx, "qt_history_context_id", None), ctx.config)

            def version(ctx):
                return (ctx.persona_status(), ctx._agent_signature, ctx.system_prompt,
                        ctx.agent_engine._system, ctx.agent_engine.persona, ctx.persona)

            identities = [identity(c) for c in pair]
            old = [version(c) for c in pair]
            untouched = version(other)
            core = package / "core.md"
            core.write_text(core.read_text(encoding="utf-8") + "\nREFRESH_B", encoding="utf-8")
            original = self.default.agent_engine.set_system

            def fail_after_write(prompt):
                original(prompt)
                raise RuntimeError("default refresh fault")

            with patch.object(self.default.agent_engine, "set_system", side_effect=fail_after_write):
                with self.assertRaisesRegex(RuntimeError, "default refresh fault"):
                    await self.ws.launcher_refresh_memory(target_client_uid="a")
            self.assertTrue(old == [version(c) for c in pair], "partial refresh publication")
            self.assertEqual(identities, [identity(c) for c in pair])
            self.assertEqual(untouched, version(other))

            receipt = await self.ws.launcher_refresh_memory(target_client_uid="a")
            self.assertTrue(receipt["ok"])
            self.assertNotEqual(old[0][0]["content_digest"], self.a.persona.content_digest)
            self.assertEqual(version(self.a), version(self.default))
            for c in pair:
                self.assertIn("REFRESH_B", c.agent_engine._system)
                self.assertIs(c.agent_engine.persona, c.persona)
            self.assertEqual(identities, [identity(c) for c in pair])
            self.assertEqual(untouched, version(other))
