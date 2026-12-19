"""Real profile, history, composer and local read-only MCP. No production stores."""

import copy
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from test_persona_runtime import ROOT, config
from test_no_tool_query_truth import FixtureLLM
from open_llm_vtuber import chat_history_manager as history
from open_llm_vtuber.conversations import single_conversation as single
from open_llm_vtuber.conversations.speech_presentation import (
    SPEECH_LANE_MARKER,
    SPEECH_LANE_CONTRACT,
)
from open_llm_vtuber.mcpp.types import ToolCallObject, ToolCallFunctionObject
from open_llm_vtuber.persona import resolve
from open_llm_vtuber.service_context import ServiceContext
from open_llm_vtuber.websocket_handler import WebSocketHandler


class WireModel(FixtureLLM):
    """Only the provider is scripted. Recover the unknown value from its tool input."""

    async def chat_completion(self, messages, system=None, tools=None):
        self.calls.append(copy.deepcopy((messages, system, tools)))
        if tools:
            names = [t["function"]["name"] for t in tools]
            if len(self.calls) == 1:
                name = "kuro_discover"
                args = {"service": "kuro-web", "load": ["get_current_time"]}
            elif len(self.calls) == 2:
                (name,) = [n for n in names if n != "kuro_discover"]
                args = {"timezone": "Asia/Taipei"}
            else:
                name = None
            if name:
                yield [
                    ToolCallObject(
                        id=str(uuid4()),
                        function=ToolCallFunctionObject(name, json.dumps(args)),
                    )
                ]
                return
            result = [m for m in messages if m.get("role") == "tool"]
            fact = re.search(
                r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+\+08:00", str(result[-1])
            )
            reply = fact.group() + "，狀態尚未確認。" if fact else "缺少工具證據。"
        else:
            reply = "今天先休息一下。"
        yield (
            reply
            + SPEECH_LANE_MARKER
            + json.dumps(
                dict(
                    contract=SPEECH_LANE_CONTRACT,
                    locale="ja-JP",
                    policy="summary",
                    text="まだ確認できません。",
                    emotion="neutral",
                )
            )
        )


class PersonaJourney(unittest.IsolatedAsyncioTestCase):
    def create_model(self, **kwargs):
        return WireModel()

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT.parent / ".tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root)
        settings = self.root / "settings.yaml"
        settings.write_text("fixture: true\n", encoding="utf-8")
        server = json.loads(
            (ROOT / "mcp_servers.json").read_text(encoding="utf-8-sig")
        )["mcp_servers"]["kuro-web"]
        server.update(
            command=sys.executable,
            args=[str(ROOT / "local_mcp/web_tools_server.py")],
        )
        Path("mcp_servers.json").write_text(
            json.dumps({"mcp_servers": {"kuro-web": server}}), encoding="utf-8"
        )
        for item in (
            patch.dict(
                os.environ,
                KURO_MEMORY_ROOT=str(self.root / "memory"),
                KURO_LAUNCHER_SETTINGS_FILE=str(settings),
            ),
            patch(
                "open_llm_vtuber.conversation_history_index._CONVERSATION_HISTORY_INDEX"
            ),
            patch.object(single, "finish_pending_turns", return_value=(False, [])),
            patch.object(single, "formation_policy_digest", return_value=""),
            patch.object(single, "_load_tts_pronunciation_entries", return_value=[]),
            patch(
                "open_llm_vtuber.tts.gpt_sovits_tts.TTSEngine.async_generate_audio",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch(
                "open_llm_vtuber.service_context.Live2dModel",
                side_effect=lambda key: SimpleNamespace(
                    model_info={"name": key}, emo_str="", extract_emotion=lambda _: []
                ),
            ),
            patch(
                "open_llm_vtuber.agent.agent_factory.StatelessLLMFactory.create_llm",
                side_effect=self.create_model,
            ),
            patch.object(ServiceContext, "init_asr"),
            patch.object(ServiceContext, "init_vad"),
            patch.object(ServiceContext, "init_translate"),
        ):
            item.start()
            self.addCleanup(item.stop)
        from open_llm_vtuber import conversation_history_index as index

        index._CONVERSATION_HISTORY_INDEX.search.return_value = []
        self.roles = {key: config(key) for key in ("kuro", "yumi")}
        role = self.roles["kuro"].character_config
        basic = role.agent_config.agent_settings.basic_memory_agent
        self.assertIn("kuro-web", basic.mcp_enabled_servers)
        basic.mcp_enabled_servers = ["kuro-web"]
        self.threads = {}
        for key in self.roles:
            uid = key + "_01"
            thread = history.create_new_history(uid)
            history.store_message(uid, thread, "human", "PRIVATE_" + key)
            self.threads[key] = thread
        await self.start()

    async def start(self):
        self.default = ServiceContext()
        await self.default.load_from_config(self.roles["kuro"].model_copy(deep=True))
        self.addAsyncCleanup(self.default.close)
        self.ws = WebSocketHandler(self.default)
        self.socket = AsyncMock()
        self.active = await self.ws._init_service_context(
            self.socket.send_text, "active"
        )
        self.addAsyncCleanup(self.active.close)
        self.ws.client_contexts["active"] = self.active
        self.ws.client_connections["active"] = self.socket
        self.ws.client_roles["active"] = "qt-primary"

    async def select(self, key):
        await self.ws._route_message(
            self.socket,
            "active",
            dict(
                type="fetch-and-set-history",
                client_uid="active",
                request_id=uuid4().hex,
                expected_history_uid=self.active.history_uid or "",
                history_uid=self.threads[key],
                **self.ws._history_identity(self.active),
            ),
        )
        self.assertEqual(self.active.history_uid, self.threads[key])

    async def switch(self, key):
        cfg = self.roles[key].model_copy(deep=True)
        cfg.launcher_profile_id = uuid4().hex
        result = await self.ws.hot_switch_runtime_config(
            cfg.model_dump(),
            target_client_uid="active",
            request_id=cfg.launcher_profile_id,
        )
        self.assertEqual(result["history_uid"], self.threads[key])
        self.assertEqual(result["persona"], result["default_persona"])
        self.check_role(key)

    def check_role(self, key):
        voice = "yuki" if key == "yumi" else key
        status = self.ws.get_launcher_status()
        self.assertEqual(status["conf_uid"], key + "_01")
        self.assertEqual(status["voice_id"], voice)
        self.assertEqual(status["persona"], status["default_persona"])
        self.assertEqual(
            status["persona"]["content_digest"],
            resolve(self.roles[key].character_config).content_digest,
        )
        self.assertIsNot(self.active.agent_engine, self.default.agent_engine)
        self.assertFalse(self.default.agent_engine._memory)
        self.assertEqual(self.active.agent_engine._memory_conf_uid, key + "_01")
        self.assertEqual(
            self.active.agent_engine._memory_history_uid, self.threads[key]
        )
        for ctx in (self.active, self.default):
            self.assertEqual(ctx.tts_engine.voice_id, voice)
            self.assertEqual(ctx.live2d_model.model_info["name"], key)
            self.assertEqual(ctx.agent_engine._use_mcpp, key == "kuro")
            self.assertEqual(ctx.tool_executor is None, key == "yumi")

    async def test_dialogue_across_profiles(self):
        await self.select("kuro")
        for key, other in (("kuro", "yumi"), ("yumi", "kuro"), ("kuro", "yumi")):
            if key != self.active.character_config.conf_name:
                await self.switch(key)
            self.check_role(key)
            agent = self.active.agent_engine
            llm = agent._llm
            question = (
                "請用時間工具查台北目前時間，保留完整 ISO 值。"
                if key == "kuro"
                else "我累了"
            )
            answer = await single.process_single_conversation(
                self.active, self.socket.send_text, "active", question
            )
            rows = history.get_history(key + "_01", self.threads[key], strict=True)
            self.assertTrue(answer)
            self.assertFalse(self.default.agent_engine._memory)
            self.assertEqual(rows[-1]["content"], answer)
            self.assertEqual(
                rows[-1]["name"], self.roles[key].character_config.character_name
            )
            calls = [c for c in llm.calls if self.active.persona.static_text in c[1]]
            self.assertEqual(len(calls), 3 if key == "kuro" else 1)
            for messages, system, tools in calls:
                self.assertIn("PRIVATE_" + key, str(messages))
                self.assertNotIn("PRIVATE_" + other, str(messages))
                self.assertNotIn(
                    resolve(self.roles[other].character_config).static_text, system
                )
                self.assertEqual(bool(tools), key == "kuro")
            if key == "kuro":
                self.fact = answer.split("，")[0]
                self.assertRegex(self.fact, r"T\d\d:\d\d:\d\d\.\d+\+08:00$")
                self.assertNotIn(self.fact, str(calls[0][0]))
                self.assertIn("尚未確認", answer)
                self.assertIn(self.fact, str(calls[-1][0]))
            else:
                self.assertNotIn(self.fact, str(calls))
                self.assertIn(self.active.persona.expression("zh-TW"), calls[0][1])
                self.assertNotRegex(calls[0][1], "魯魯|ルル")
                self.assertEqual(answer, "今天先休息一下。")
        await self.switch("kuro")
        self.assertIs(agent, self.active.agent_engine)
        await self.ws.launcher_refresh_memory(target_client_uid="active")
        self.check_role("kuro")
        await self.start()
        await self.ws._route_message(
            self.socket,
            "active",
            dict(
                type="fetch-history-list",
                client_uid="active",
                request_id=uuid4().hex,
                **self.ws._history_identity(self.active),
            ),
        )
        response = json.loads(self.socket.send_text.await_args.args[0])
        self.assertEqual(response["type"], "history-list")
        self.assertFalse(response["current_history_uid"])
        self.assertFalse(self.active.history_uid)
        await self.select("kuro")
        self.check_role("kuro")
        self.assertIn(self.fact, str(self.active.agent_engine._memory))
        self.assertFalse(Path("chat_history/yuki_01").exists())

    async def test_resume_selected_older_thread_after_switch(self):
        newer = history.create_new_history("kuro_01")
        history.store_message("kuro_01", newer, "human", "NOT_SELECTED")
        await self.select("kuro")
        self.assertEqual(history.get_history_list("kuro_01")[0]["uid"], newer)
        await self.switch("yumi")
        await self.switch("kuro")
        self.assertNotIn("NOT_SELECTED", str(self.active.agent_engine._memory))

        # Legacy bootstrap uses the same automatic decision. A new primary
        # instead lists and explicitly selects, covered in the dialogue case.
        self.ws.pending_history_bootstrap["active"] = True
        self.ws.client_roles["active"] = "frontend"
        self.active.history_uid = ""
        await self.ws._handle_create_history(self.socket, "active", {})
        self.assertEqual(self.active.history_uid, self.threads["kuro"])

    async def test_empty_selection_beats_synthetic_metadata(self):
        self.threads["yumi"] = history.create_new_history("yumi_01")
        newer = history.create_new_history("yumi_01")
        history.store_message("yumi_01", newer, "human", "NEWER")
        legacy = Path("chat_history/yumi_01/legacy.json")
        legacy.write_text(
            json.dumps(
                [dict(role="human", content="LEGACY", timestamp="2000-01-01T00:00:00")]
            ),
            encoding="utf-8",
        )
        before = legacy.read_bytes()
        await self.switch_to_empty_selection()
        self.assertEqual(legacy.read_bytes(), before)
        self.assertEqual(history.get_metadata("yumi_01", "legacy"), {})
        self.assertEqual(
            history.get_history("yumi_01", self.threads["yumi"], strict=True), []
        )
        self.assertFalse(self.active.agent_engine._memory)

    async def switch_to_empty_selection(self):
        # Enter Yuki, explicitly open an empty non-latest thread, then switch twice.
        cfg = self.roles["yumi"].model_copy(deep=True)
        await self.ws.hot_switch_runtime_config(
            cfg.model_dump(), target_client_uid="active", request_id=uuid4().hex
        )
        await self.select("yumi")
        await self.switch("kuro")
        await self.switch("yumi")


class LegacyResume(unittest.TestCase):
    def test_real_timestamps_and_offsets_without_synthesized_now(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous = Path.cwd()
            os.chdir(tmp)
            try:
                root = Path("chat_history/legacy")
                root.mkdir(parents=True)

                def write(uid, rows):
                    (root / (uid + ".json")).write_text(
                        json.dumps(rows), encoding="utf-8"
                    )

                write(
                    "recent",
                    [
                        dict(
                            role="human",
                            timestamp="2025-05-01T02:00:00Z",
                            content="one",
                        )
                    ],
                )
                write(
                    "older",
                    [
                        dict(
                            role="metadata",
                            last_opened_at="invalid",
                            updated_at="2025-05-01T09:00:00+08:00",
                        )
                    ],
                )
                write("unknown", [])
                self.assertEqual(history.get_resume_history_uid("legacy"), "recent")
                write(
                    "older",
                    [dict(role="metadata", last_opened_at="2025-05-01T09:00:00+08:00")],
                )
                write(
                    "recent",
                    [dict(role="metadata", last_opened_at="2025-05-01T02:00:00Z")],
                )
                self.assertEqual(history.get_resume_history_uid("legacy"), "recent")
                self.assertEqual(history.get_resume_history_uid("other"), "")
            finally:
                os.chdir(previous)
