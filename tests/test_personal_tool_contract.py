"""P0 contract through PersonalTurn and the installed personal-workspace stdio owner."""
import asyncio
import hashlib
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from kuro_launcher.agent_work_contract import SPACE_ACTORS
from kuro_launcher.config import agent_spaces_root
from open_llm_vtuber.agent_workspace import exploration, lab_runner, personal_turn
from open_llm_vtuber.mcpp.tool_result import ToolResult


class PersonalToolContract(IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=os.environ["PROJECT_TEST_TEMP"])
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.env = patch.dict(os.environ, KURO_AGENT_SPACES_ROOT=str(self.root))
        self.env.start()
        self.addCleanup(self.env.stop)
        self.receipts = {}
        for actor, folder in SPACE_ACTORS.items():
            (self.root / folder).mkdir()
            (self.root / folder / ".actor-id").write_text(actor, encoding="utf-8")

    def turn(self, actor):
        profile = NS(character_config=NS(conf_uid=actor, agent_config=NS(agent_settings=NS(
            basic_memory_agent=NS(use_mcpp=True, mcp_enabled_servers=["kuro-filesystem", "kuro-web"])))))
        journal = NS(
            receipt=lambda key: dict(found=key.startswith("life:lock:") or key in self.receipts,
                                     receipt=self.receipts.get(key)),
            step=lambda *args: dict(state="running", attempt="t"),
            reserve_personal=lambda key, **kw: self.receipts.update({
                key: dict(ok=False, reason="personal_result_unknown")}),
            finish_personal=self.receipts.__setitem__,
        )
        step = dict(actor=actor, job=uuid4().hex, seq=1, attempt="t")
        turn = personal_turn.PersonalTurn.for_step(journal, step, profile, "", None, lab=True)
        self.addAsyncCleanup(turn.stack.aclose)
        return turn

    async def test_paired_stdio(self):
        import _winapi

        turns = {actor: self.turn(actor) for actor in SPACE_ACTORS}
        revisions = {actor: exploration.save(actor, uuid4().hex,
                     dict(topicId=uuid4().hex, title="舊稿"), dict(text=actor), {})
                     for actor in turns}
        for actor, turn in turns.items():
            with self.subTest(actor=actor):
                other = next(a for a in turns if a != actor)
                call = turn.call
                _winapi.CreateJunction(str(self.root / SPACE_ACTORS[other]),
                                       str(self.root / SPACE_ACTORS[actor] / "other"))
                listed = await call("list_personal_files", dict(path=""))
                self.assertTrue(listed["ok"], listed)
                display = revisions[actor]["address"]
                relative = display.partition("/")[2]
                self.assertIn(relative.split("/")[0], [entry["path"] for entry in listed["entries"]])
                raw = await turn.client.call_tool("personal-workspace", "read_file", {"path": display},
                                                  expected_read_only=True)
                self.assertTrue(raw.result_received)
                self.assertEqual((raw.status, raw.reason_code), ("failed", "personal_path_unavailable"))
                old_address = await call("read_personal_file", dict(path=display))
                self.assertEqual((old_address["reason"], old_address["path"]),
                                 ("use_actor_relative_path", relative))
                old = await call("read_personal_file", dict(path=relative))
                self.assertTrue(old["ok"], old)
                self.assertEqual(old["sha256"], revisions[actor]["digest"])
                self.assertIn(actor, old["result"])
                for bad in ("../" + revisions[other]["address"], revisions[other]["address"], "C:/file"):
                    refused = await call("read_personal_file", dict(path=bad))
                    self.assertEqual(refused["outcome"], "not_sent", refused)
                rejected = await call("read_personal_file", dict(path="other/.actor-id"))
                self.assertFalse(rejected["ok"])
                rejected = await call("list_personal_files", dict(path="other"))
                self.assertEqual(rejected["reason"], "invalid_personal_path", rejected)

                path = "Notes/工作.json"
                self.assertTrue((await call("create_personal_folder", dict(path="Notes")))["ok"])
                original = '{ "actor": "' + actor + '" }\r\n'
                saved = await call("save_personal_file", dict(path=path, text=original))
                self.assertTrue(saved["ok"], saved)
                read = await call("read_personal_file", dict(path=path))
                self.assertEqual(read["result"], original)
                self.assertEqual(read["sha256"], hashlib.sha256(original.encode()).hexdigest())
                edit = dict(path=path, old=actor, new="修訂", expected_sha256="0"*64)
                fail = await call("patch_text_file", edit)
                self.assertEqual((fail["outcome"], fail["reason"]), ("failed", "revision_conflict"), fail)
                repeated = await call("patch_text_file", edit)
                self.assertEqual(repeated["outcome"], "duplicate_stopped", repeated)
                edited = await call("patch_text_file", dict(edit, expected_sha256=read["sha256"]))
                self.assertTrue(edited["ok"], edited)
                match = await call("search_text", dict(path=path, query="修訂"))
                self.assertIn("修訂", match["result"])
                self.assertEqual((await call("search_text", dict(path=path, query=" ")))["reason"], "empty_query")
                updated = await call("read_personal_file", dict(path=path))
                self.assertTrue((await call("save_personal_file",
                                            dict(path="Notes/另存.json", text=updated["result"])))["ok"])
                denied = await call("save_personal_file", dict(path=relative, text="overwrite"))
                self.assertEqual(denied["reason"], "protected_personal_path")
                blocked = await call("search_web", dict(query="ocean waves"))
                self.assertEqual(blocked["reason"], "private_context")
                for copy in (path, "Notes/另存.json"):
                    self.assertEqual((self.root / SPACE_ACTORS[actor] / copy).read_bytes(),
                                     original.replace(actor, "修訂").encode())

    async def test_no_redispatch_after_missing_receipt(self):
        turn = self.turn("kuro_01")
        result = ToolResult(status="unknown", is_error=True, result_received=False,
                            may_have_executed=True, reason_code="timeout")

        async def sent(*args, dispatch_guard, **kw):
            self.assertFalse(dispatch_guard())
            return result

        dispatch = AsyncMock(side_effect=sent)
        turn.client = NS(call_tool=dispatch)
        args = dict(path="draft.txt", text="x")
        first = await turn.call("save_personal_file", args)
        replay = await turn.call("save_personal_file", args)
        self.assertEqual(first["outcome"], "result_unknown")
        self.assertEqual(replay["outcome"], "result_unknown")
        self.assertTrue(replay["replay"])
        dispatch.assert_awaited_once()

    async def test_public_query_preflight(self):
        turn = self.turn("kuro_01")
        for query in ("", "C:/personal", "ocean\nwaves", "my token", "ocean 1234567"):
            result = await turn.call("search_web", dict(query=query))
            self.assertEqual((result["outcome"], result["reason"]), ("not_sent", "invalid_public_keywords"))
        self.assertIsNone(turn.client)
        call = AsyncMock(return_value=ToolResult(content_items=[dict(type="text", text="ocean")]))
        turn.client = NS(call_tool=call)
        self.assertTrue((await turn.call("search_web", dict(query="  海洋  波浪 ")))["ok"])
        self.assertEqual(call.await_args.args[2], {"query": "海洋 波浪"})

    async def test_run_project_result_categories(self):
        actor = "kuro_01"
        turn = self.turn(actor)
        project = self.root / SPACE_ACTORS[actor] / "Projects" / "p0"
        args = dict(project=project.name, command="true")
        sandbox = AsyncMock(side_effect=[
            asyncio.TimeoutError(), dict(exit=124, log="guest timeout"),
            dict(exit=0, log="bad paths", files={"a": "YQ==", "A/b": "Yg=="}),
        ])
        with patch.object(lab_runner, "sandbox", sandbox):
            missing = await turn.call("run_project", args)
            self.assertEqual((missing["outcome"], missing["reason"]), ("not_sent", "project_not_found"))
            sandbox.assert_not_awaited()
            project.mkdir(parents=True)
            unknown = await turn.call("run_project", args, ordinal=1)
            self.assertEqual((unknown["outcome"], unknown["reason"]), ("result_unknown", "lab_timeout"))
            replay = await turn.call("run_project", args, ordinal=1)
            self.assertTrue(replay["replay"])
            sandbox.assert_awaited_once()
            timed_out = await turn.call("run_project", args, ordinal=2)
            self.assertEqual((timed_out["outcome"], timed_out["reason"]), ("failed", "command_timeout"))
            refused = await turn.call("run_project", args, ordinal=3)
            self.assertEqual((refused["outcome"], refused["reason"]), ("failed", "invalid_output"))
            self.assertFalse((project / "Runs").exists())

    @skipUnless(os.getenv("KURO_LAB_READ_EXISTING") == "1", "read-only check of existing revisions")
    async def test_existing_revisions_read_only(self):
        repo = Path(__file__).resolve().parents[1]
        root = agent_spaces_root(repo / "kuro_launcher.settings.yaml", repo, {})
        with patch.dict(os.environ, KURO_AGENT_SPACES_ROOT=str(root)):
            for actor, role in SPACE_ACTORS.items():
                with self.subTest(actor=actor):
                    turn = self.turn(actor)
                    listing = await turn.call("list_personal_files", dict(path=""))
                    dirs = [e["path"] for e in listing["entries"]
                            if e["kind"] == "folder" and len(e["path"]) == 32]
                    candidates = []
                    for folder in sorted(dirs)[:1]:
                        children = await turn.call("list_personal_files", dict(path=folder))
                        candidates.extend(e["path"] for e in children["entries"]
                                          if e["kind"] == "file" and e["path"].endswith(".md"))
                    self.assertTrue(candidates)
                    relative = sorted(candidates)[0]
                    direct = await turn.client.call_tool("personal-workspace", "read_file",
                                                        dict(path=f"{role}/{relative}"), expected_read_only=True)
                    self.assertEqual((direct.status, direct.reason_code), ("failed", "personal_path_unavailable"))
                    wrong = await turn.call("read_personal_file", dict(path=f"{role}/{relative}"))
                    self.assertEqual(wrong.get("path"), relative)
                    result = await turn.call("read_personal_file", dict(path=relative))
                    self.assertTrue(result["ok"], result.get("reason"))
                    self.assertEqual(result["sha256"], hashlib.sha256((root / role / relative).read_bytes()).hexdigest())
