import json
import unittest

import httpx

from open_llm_vtuber.agent.stateless_llm.ollama_llm import OllamaLLM
from open_llm_vtuber.agent.stateless_llm.openai_compatible_llm import ProviderFailure


class NativeChat(unittest.IsolatedAsyncioTestCase):
    async def run_chat(self, frames, status=200, options=None):
        llm = OllamaLLM("sample", "http://127.0.0.1:11434/v1", unload_at_exit=False)
        self.addAsyncCleanup(llm.client.close)
        requests = []
        def handle(req):
            if req.url.path == "/api/ps":
                return httpx.Response(200, json={"models":[{"name":"sample","context_length":16384,
                                                            "size_vram":75,"size":100}]})
            requests.append(json.loads(req.content))
            return httpx.Response(status, text="\n".join(json.dumps(f) for f in frames))
        llm._loopback_client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(llm._loopback_client.aclose)
        llm._local_catalog = "http://127.0.0.1:11434/api/tags"
        llm.workspace_options = {"num_ctx":16384}
        llm.workspace_load = {"preload_ms":12}
        llm.workspace_prompt = {"persona":21,"memory":6,"directory":6,"user_index":0}
        row = {"mapped":options,"status":"pending"}
        events = [v async for v in llm._ollama_stream([{"role":"user","content":"fixture"}],"test system",
                                                      [],row)]
        self.assertFalse(requests[0]["truncate"])
        self.assertEqual(requests[0]["options"]["num_ctx"], 16384)
        self.assertEqual("think" in requests[0], options is not None)
        self.assertEqual(row["local"]["context_length"],16384)
        return events,row

    async def test_no_think_native_and_reported_counters(self):
        _,row = await self.run_chat([{"model":"sample","message":{"content":"reply"},"done":True,"done_reason":"stop",
                                      "prompt_eval_count":71,"eval_count":5,"eval_duration":500000000}])
        self.assertEqual((row["reported_model"],row["input_tokens"],row["output_tokens"],row["eval_ns"]),
                         ("sample",71,5,500000000))
        self.assertEqual(row["local"]["estimate"]["input"],2)
        self.assertEqual(row["local"]["estimate"]["persona"],7)

    async def test_errors_do_not_persist_provider_echo(self):
        events,row = await self.run_chat([{"code":"context_length_exceeded",
                                           "error":"context length exceeded: PRIVATE CONTENT"}],400)
        self.assertIsInstance(events[-1],ProviderFailure)
        self.assertEqual((row["http_status"],row["ollama_error"],row["ollama_code"]),
                         (400,"context_length","context_length_exceeded"))
        self.assertNotIn("PRIVATE",str(row))

    async def test_thinking_without_text_or_call_is_an_incomplete_response(self):
        events,row = await self.run_chat([{"model":"sample","message":{"thinking":"PRIVATE"},"done":True,
                                          "done_reason":"stop"}],options=False)
        self.assertIsInstance(events[-1],ProviderFailure)
        self.assertEqual(row["ollama_error"],"empty_response")
        self.assertNotIn("PRIVATE",str(row))

    async def test_native_tool_reply_is_restored_only_for_matching_call_and_stays_private(self):
        llm = OllamaLLM("sample", "http://127.0.0.1:11434/v1", unload_at_exit=False)
        self.addAsyncCleanup(llm.client.close)
        requests = []
        native_call = {"function":{"index":0,"name":"read_ticket","arguments":{}}}
        def handle(req):
            requests.append(json.loads(req.content))
            frames = ([{"message":{"thinking":"private-fixture"}},{"message":{"tool_calls":[native_call]}}]
                      if len(requests)==1 else [{"message":{"content":"answer"}}])
            return httpx.Response(200, text="\n".join(json.dumps(e) for e in [*frames,{"done":True,"done_reason":"stop"}]))
        llm._loopback_client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(llm._loopback_client.aclose)
        llm._local_catalog = "http://127.0.0.1:11434/api/tags"
        llm.workspace_replies = {}
        rows = [{"mapped":None},{"mapped":None}]
        messages = [{"role":"user","content":"Read ticket"}]
        events = [v async for v in llm._ollama_stream(messages, "system", [], rows[0])]
        call = events[0][0]
        self.assertNotIn("private-fixture", str(events))
        messages += [{"role":"assistant","tool_calls":[{"id":call.id,"function":{"name":"read_ticket","arguments":"{}"}}]},
                     {"role":"tool","tool_call_id":call.id,"content":"answer"}]
        text = [v async for v in llm._ollama_stream(messages, "system", [], rows[1])]
        self.assertEqual(text, ["answer"])
        self.assertEqual(requests[-1]["messages"][-2], {"role":"assistant","content":"","thinking":"private-fixture","tool_calls":[native_call]})
        self.assertEqual(requests[-1]["messages"][-1]["tool_name"], "read_ticket")
        self.assertNotIn("private-fixture", str(rows)+str(messages))


class WindowTests(unittest.IsolatedAsyncioTestCase):
    async def run_model(self, system, reject=0, status=400):
        model = "qwen38-27b-iq3s:latest"
        llm = OllamaLLM(model, "http://127.0.0.1:11434/v1", unload_at_exit=False)
        self.addAsyncCleanup(llm.client.close)
        sent = []

        def handle(req):
            if req.url.path == "/api/ps":
                return httpx.Response(200, json={"models": []})
            sent.append(json.loads(req.content))
            if len(sent) <= reject:
                return httpx.Response(status, json={"error": "the prompt is longer than the context length"})
            return httpx.Response(200, json={"message": {"content": "done"}, "done": True, "done_reason": "stop"})

        llm._loopback_client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(llm._loopback_client.aclose)
        llm._local_catalog = "http://127.0.0.1:11434/api/tags"
        llm.workspace_options = {"num_ctx": 16384}
        llm.workspace_load = {}
        row = {"mapped": True}
        events = [e async for e in llm._ollama_stream([{"role": "user", "content": "input"}], system, [], row)]
        for req in sent:
            self.assertEqual(req["messages"][0]["content"], system)
            self.assertEqual(req["messages"][-1]["content"], "input")
            self.assertFalse(req["truncate"] or req["shift"])
            self.assertTrue(req["think"])
        return [v["options"]["num_ctx"] for v in sent], events, row

    async def test_preflight_keeps_entire_persona(self):
        windows, events, _ = await self.run_model("完整人格" * 4500)
        self.assertEqual(windows, [24576])
        self.assertEqual(events, ["done"])

    async def test_rejection_retries_only_before_stream(self):
        windows, events, row = await self.run_model("persona", 1)
        self.assertEqual(windows, [16384, 24576])
        self.assertEqual(events, ["done"])
        self.assertNotIn("ollama_error", row)
        self.assertEqual(row["local"]["rejected_contexts"], [16384])
        windows, events, _ = await self.run_model("persona", 1, 500)
        self.assertEqual(windows, [16384])
        self.assertIsInstance(events[0], ProviderFailure)

    def test_digest_scoped_gpu_profiles(self):
        from kuro_launcher.local_chat_models import gpu_layers, CONTEXT, WORK_CONTEXT
        name = "qwen38-27b-q3kxl:latest"
        self.assertEqual((CONTEXT[name], WORK_CONTEXT[name]), (16384, 8192))
        self.assertEqual(gpu_layers("40f7bf97fac3ea9f", 16384), {"num_gpu": 58})
        self.assertEqual(gpu_layers("40f7bf97fac3ea9f", 32768), {"num_gpu": 52})
        self.assertEqual(gpu_layers("unmeasured", 16384), {})

    def test_long_windows_stay_model_specific(self):
        from kuro_launcher.local_chat_models import chat_window
        for model in ("qwen3.5:9b-q4_K_M", "gemma4:12b"):
            self.assertEqual(chat_window(model, 32768, 61552), 65536)
            self.assertEqual(chat_window(model, 32768, 125552), 131072)
        self.assertEqual(chat_window("qwen2.5:7b", 32768, 61552), 32768)
        self.assertEqual(chat_window("unknown", 8192, 61552), 8192)

    async def test_bounded_recovery(self):
        windows, events, _ = await self.run_model("persona", 5)
        self.assertEqual(windows, [16384, 24576, 32768])
        self.assertIn("上下文", str(events[0]))
