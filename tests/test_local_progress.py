import unittest
from types import SimpleNamespace
from open_llm_vtuber.mcpp.local_pages import LocalPages, PAGE, WIDTH
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.agent.stateless_llm.ollama_llm import ChatProgress, estimate_chat


class LocalProgress(unittest.IsolatedAsyncioTestCase):
    async def test_overflow_is_reversible_and_does_not_repeat_tool(self):
        pages = LocalPages()
        original = "原始目錄" * 24000
        msgs = [dict(role="system", content="完整人格"), dict(role="user", content="要求"),
                dict(role="assistant", content="", tool_calls=[dict(id="r")]),
                dict(role="tool", tool_call_id="r", content=original),
                dict(role="tool", tool_call_id="write", content="receipt" * 3000)]
        pages.record(msgs, {"r": "list_dir"})
        view = pages.project(msgs)
        self.assertEqual(view[:3], msgs[:3])
        self.assertEqual(view[-1], msgs[-1])
        self.assertLess(estimate_chat({"messages":view}), 16000)
        self.assertEqual(msgs[3]["content"], original)
        self.assertIsNone(LocalPages().read({"result":1, "page":1}))
        self.assertIsNone(pages.read({"result":1, "page":False}))
        self.assertIsNone(pages.read({"result":2, "page":1}))
        executor = object.__new__(ToolExecutor)
        selection = SimpleNamespace(advertised={}, local_pages=pages)
        events = [e async for e in executor.execute_tools(
            [dict(name=PAGE, id="p", args=dict(result=1, page=2))], "OpenAI", selection)]
        self.assertEqual(events[0]["status"], "completed")
        self.assertIn(original[WIDTH:WIDTH+40], events[-1]["results"][0]["content"])

    def test_progress_only_counts(self):
        events = []
        turn = SimpleNamespace(public_activity=lambda *args:events.append(args), requests=[{}], paged_results=3)
        row = dict(local=dict(requested_context=32768, estimated_input=16000))
        progress = ChatProgress(turn, row)
        progress.update("讀取上下文")
        progress.update("正在思考", "SECRET")
        row.update(input_tokens=15000, output_tokens=31)
        progress.update("整理回覆", final=True)
        self.assertNotIn("SECRET", str(events))
        self.assertIn("約 16,000", events[0][1])
        self.assertIn("15,031 / 32,768", events[-1][1])
        self.assertIn("已整理 3", events[-1][1])

    async def test_shared_profile_is_turn_local_and_timer_is_cancelled(self):
        from kuro_launcher.local_chat_models import gpu_layers
        from unittest.mock import patch
        digest = "85af69ec2fde013a"
        self.assertEqual(gpu_layers(digest, 24576, 5*1024**3), {"num_gpu":32})
        self.assertEqual(gpu_layers(digest, 24576), {"num_gpu":58})
        events = []
        progress = ChatProgress(SimpleNamespace(public_activity=lambda *a: events.append(a)),
                                dict(local=dict(requested_context=24576, estimated_input=17000)))
        progress.update("讀取上下文")
        with patch("asyncio.get_running_loop") as get_loop:
            loop = get_loop.return_value
            loop.time.side_effect = [20, 25]
            with progress.waiting(True):
                loop.call_later.call_args.args[1]()
            loop.call_later.return_value.cancel.assert_called_once()
        self.assertIn("本輪已等 5 秒", events[-1][1])
        self.assertIn("顯存", events[-1][1])

    async def test_other_model_unloaded(self):
        import httpx
        from open_llm_vtuber.agent.stateless_llm.ollama_llm import OllamaLLM
        models = [{"name": "other", "size_vram": 5*1024**3}]
        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={"models": models}))) as client:
            llm = SimpleNamespace(_loopback_client=client, _local_catalog="http://localhost/api/tags",
                                  workspace_replies={}, model="test")
            await OllamaLLM.running_model(llm)
            self.assertEqual(llm.other_vram, 5*1024**3)
            models.clear()
            await OllamaLLM.running_model(llm)
            self.assertEqual(llm.other_vram, 0)
