"""Exercise actor-bound model tool calls with an isolated root and real stdio owner."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import uuid4

import yaml

from kuro_launcher.agent_work_contract import SPACE_ACTORS
from kuro_launcher.config import agent_spaces_root
from open_llm_vtuber.agent_workspace import exploration
from open_llm_vtuber.agent_workspace.space_files import operate
from open_llm_vtuber.mcpp.mcp_client import MCPClient
from open_llm_vtuber.mcpp.server_registry import ServerRegistry
from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.tool_manager import ToolManager, ToolSelection
from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy


ROOT = Path(__file__).resolve().parents[1]
LLM = ROOT / "Open-LLM-VTuber"
OWNER = "kuro-filesystem"


class PersonalFiles(IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.space = self.root / "spaces"
        env = patch.dict(os.environ, KURO_AGENT_SPACES_ROOT=str(self.space))
        env.start()
        self.addCleanup(env.stop)
        for actor, role in SPACE_ACTORS.items():
            folder = self.space / role
            (folder / "Calendar").mkdir(parents=True)
            (folder / ".actor-id").write_text(actor, encoding="utf-8")

    def test_launch_setting_and_missing_volume(self):
        path = self.root / "launcher.yaml"
        path.write_text("paths: {}", encoding="utf-8")
        self.assertEqual(agent_spaces_root(path, ROOT, {}), ROOT.parent / "AgentSpaces")
        self.assertEqual(agent_spaces_root(path, ROOT, os.environ), self.space)
        missing = self.root / "disconnected"
        path.write_text(yaml.safe_dump({"paths": {"agent_spaces_root": str(missing)}}), encoding="utf-8")
        adopted = agent_spaces_root(path, ROOT, os.environ)
        self.assertEqual(adopted, missing)
        with patch.dict(os.environ, KURO_AGENT_SPACES_ROOT=str(adopted)):
            for actor in SPACE_ACTORS:
                with self.assertRaises(ValueError):
                    operate(actor, "list")
        self.assertFalse(missing.exists())

    def test_boundaries_and_readable_immutable_revisions(self):
        actor = "kuro_01"
        topic, rev = uuid4().hex, uuid4().hex
        receipt = exploration.save(actor, rev, {"topicId": topic, "title": "draft"},
                                   {"text": "first"}, {})
        address = f"{topic}/{rev}.md"
        self.assertIn("first", operate(actor, "read", address)["text"])
        for path in (address, topic, "Calendar", ".ACTOR-ID", "../Yuki", "C:/other",
                     "text.txt:stream", "NUL.txt", "folder./file", "ACTOR-I~1"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                operate(actor, "move", path, destination="renamed")
        for operation, args in (("save", {"content": "second"}), ("mkdir", {})):
            with self.assertRaises(ValueError):
                operate(actor, operation, address, **args)
        outside = self.root / "private"
        outside.write_text("other", encoding="utf-8")
        alias = self.space / "Kuro" / "alias"
        os.link(outside, alias)
        with self.assertRaises(ValueError):
            operate(actor, "read", "alias")
        import _winapi
        junction = self.space / "Kuro" / "linked"
        _winapi.CreateJunction(str(self.space / "Yuki"), str(junction))
        with self.assertRaises(ValueError):
            operate(actor, "save", "linked/new.txt", content="bad")
        self.assertFalse((self.space / "Yuki/new.txt").exists())
        self.assertIn("first", exploration.read_revision(actor, dict(receipt, topicId=topic)))

    async def test_actor_model_tools_across_turns_and_restart(self):
        source = json.loads((LLM / "mcp_servers.json").read_text(encoding="utf-8"))["mcp_servers"][OWNER]
        for profile in ("kuro", "yumi"):
            role = yaml.safe_load((LLM / f"characters/{profile}.yaml").read_text(encoding="utf-8"))
            agent = role["character_config"]["agent_config"]["agent_settings"]["basic_memory_agent"]
            self.assertIn(OWNER, agent["mcp_enabled_servers"])
        # Only the filesystem owner is started. Resolve its production launch command
        # against the normal Host cwd, since this suite runs from a disposable cwd.
        source.update(command=str((LLM / source["command"]).resolve()),
                      args=[str(LLM / source["args"][0])])
        config = self.root / "servers.json"
        config.write_text(json.dumps({"mcp_servers": {OWNER: source}}), encoding="utf-8")
        registry = ServerRegistry(config)
        adapter = ToolAdapter(registry)
        _, openai, claude = await adapter.get_tools([OWNER])
        manager = ToolManager(openai, claude, adapter.get_last_formatted_tools_dict())
        manager.bind_discovery(adapter, [OWNER])
        names = [f"{OWNER}::{name}" for name in source["allowed_tools"] if name != "search_past_conversations"]

        from open_llm_vtuber.agent_workspace.store import Journal
        from open_llm_vtuber.mcpp.operation_journal import OperationJournal
        journal = Journal(self.root / "chat.sqlite3")
        self.addCleanup(journal.close)
        async def turn(actor, steps, turn_id=""):
            selection = ToolSelection(manager, "OpenAI")
            selection.turn_id = turn_id or uuid4().hex
            loaded = await selection.discover({"load": names}, ToolPolicy.load_default())
            self.assertEqual(set(loaded["loaded"]), set(names))
            selection.descriptors()
            executor = ToolExecutor(MCPClient(registry), manager, actor=actor)
            executor.bind_operations(OperationJournal(journal), actor)
            async with executor.turn_session(project_id="fixture", history_uid="fixture"):
                for name, args, expected, ok in steps:
                    info = manager.tools[f"{OWNER}::{name}"]
                    self.assertNotIn("actor", info.input_schema["properties"])
                    call = dict(name=info.api_name, id=uuid4().hex, input=args)
                    events = [e async for e in executor.execute_tools([call], "OpenAI", selection)]
                    status = [e for e in events if e.get("type") == "tool_call_status"][-1]
                    self.assertEqual(status["status"] == "completed", ok, (name, status))
                    self.assertIn(expected, str(events[-1]))

        for actor in SPACE_ACTORS:
            await turn(actor, [
                ("list_personal_files", {}, "Calendar", True),
                ("create_personal_folder", {"path": "手稿"}, "手稿", True),
                ("save_personal_file", {"path": "手稿/雨.txt", "text": actor}, "雨.txt", True),
                ("move_personal_file", {"path": "手稿/雨.txt", "destination": "手稿/夜雨.txt"}, "夜雨", True),
                ("move_personal_file", {"path": "手稿", "destination": "隨筆"}, "隨筆", True),
                ("save_personal_file", {"path": "隨筆/夜雨.txt", "text": "overwrite"}, "", False),
                ("read_personal_file", {"path": "../Yuki/隨筆/夜雨.txt"}, "", False),
            ])
        for actor, role in SPACE_ACTORS.items():
            await turn(actor, [("read_personal_file", {"path": "隨筆/夜雨.txt"}, actor, True)])
            folder = self.space / role
            self.assertEqual({p.name for p in folder.iterdir()}, {".actor-id", "Calendar", "隨筆"})
            self.assertEqual((folder / "隨筆/夜雨.txt").read_text(encoding="utf-8"), actor)

        from open_llm_vtuber.agent_workspace.life import state
        plan=dict(title="個人閱讀",when="2098-01-01T09:00:00+08:00",wake=False)
        await turn("kuro_01",[("create_my_plan",plan,"個人閱讀",True),("list_my_plans",{},"個人閱讀",True)])
        key=next(iter(state(journal,"kuro_01")["plans"]))
        await turn("yumi_01",[("cancel_my_plan",dict(id=key,expected=1),"invalid_or_changed_plan",False)])
        await turn("kuro_01",[("reschedule_my_plan",dict(plan,id=key,expected=1,title="晚間閱讀"),"晚間閱讀",True),
                              ("cancel_my_plan",dict(id=key,expected=2),"cancelled",True)])
        self.assertTrue(state(journal,"kuro_01")["plans"][key]["cancelled"])
        replay_turn = uuid4().hex
        folder = self.space / "Kuro"
        (folder / "a.txt").write_text("original")
        move = {"path": "a.txt", "destination": "b.txt"}
        await turn("kuro_01", [("move_personal_file", move, "b.txt", True)], replay_turn)
        (folder / "b.txt").rename(folder / "c.txt")
        (folder / "a.txt").write_text("new")
        await turn("kuro_01", [("move_personal_file", move, "prior_reply_received", True)], replay_turn)
        self.assertFalse((folder / "b.txt").exists())
        self.assertEqual((folder / "a.txt").read_text(), "new")

        from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent
        from open_llm_vtuber.agent.input_types import BatchInput, TextData, TextSource
        from open_llm_vtuber.mcpp.types import ToolCallFunctionObject, ToolCallObject
        from open_llm_vtuber.persona import Persona
        from open_llm_vtuber.persona.turn import PersonaTurnContext
        from test_no_tool_query_truth import FixtureLLM
        for actor in SPACE_ACTORS:
            model = FixtureLLM()
            index = 0
            async def stream(messages, system=None, tools=None):
                nonlocal index
                self.assertIn("Calendar/", system)
                calls = [("kuro_discover", {"load": [f"{OWNER}::read_personal_file"]}),
                         (manager.tools[f"{OWNER}::read_personal_file"].api_name, {"path": "隨筆/夜雨.txt"})]
                if index < len(calls):
                    name, args = calls[index]
                    self.assertIn(name, [t["function"]["name"] for t in tools])
                    index += 1
                    yield [ToolCallObject(id=uuid4().hex, function=ToolCallFunctionObject(
                        name=name, arguments=json.dumps(args)))]
                else:
                    self.assertIn(actor, str(messages[-1]))
                    yield "讀到了。"
            model.chat_completion = stream
            executor = ToolExecutor(MCPClient(registry), manager, actor=actor)
            chat = BasicMemoryAgent(model, "fixture", SimpleNamespace(extract_emotion=lambda _: []),
                                    use_mcpp=True, tool_manager=manager, tool_executor=executor, segment_method="regex")
            chat.set_memory_from_history(actor, "")
            persona = Persona(actor, "fixture", "fixture", "digest")
            identity = PersonaTurnContext("fixture", persona, actor, "", "", "t", "ja-JP", "summary", "dual_lane", "")
            batch = BatchInput([TextData(TextSource.INPUT, "今天想做什麼？")], persona_turn=identity)
            _ = [event async for event in chat.chat(batch)]
            self.assertEqual(index, 2)
