"""Agent registry and the local model inference boundary on real loopback sockets."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import launcher_qt  # noqa: F401
from kuro_launcher.agent_profiles import read_agents, validate_local_provider
from open_llm_vtuber.agent.stateless_llm.openai_compatible_llm import AsyncLLM, ProviderFailure
from open_llm_vtuber.agent.stateless_llm_factory import LLMFactory


class RegistryTests(unittest.TestCase):
    def test_multiple_roles_without_name_or_count_assumptions(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "desktop_agents.yaml"
            agents = [dict(id=f"user_{i}", aliases=[f"Role{i}"]) for i in range(4)]
            agents[-1].update(local_only=True, headless=True, model="local")
            file.write_text(json.dumps(dict(version=1, agents=agents)), encoding="utf8")
            roles = read_agents(Path(d))
            self.assertEqual(len(roles), 4)
            self.assertTrue(roles["user_3"].headless)
            for extra in (dict(id="../other"), dict(id="USER_0"), dict(id="x", aliases=["role3"]),
                          dict(id="x", local_only=1), dict(id="x", grant=True)):
                file.write_text(json.dumps(dict(version=1, agents=agents+[extra])), encoding="utf8")
                with self.assertRaises(ValueError):
                    read_agents(Path(d))

    def test_only_explicit_local_provider(self):
        for url in ("https://api.openai.com/v1", "https://127.0.0.1.invalid/v1",
                    "http://host@127.0.0.1/v1", "file:///tmp/model"):
            with self.assertRaises(ValueError):
                validate_local_provider("openai_compatible_llm", dict(model="local", base_url=url))
        for provider, model in (("openai_llm", "local"), ("ollama_llm", "model:cloud")):
            with self.assertRaises(ValueError):
                validate_local_provider(provider, dict(model=model, base_url="http://127.0.0.1:11434/v1"))
        validate_local_provider("openai_compatible_llm", dict(model="local", base_url="http://[::1]:1234/v1"))
        validate_local_provider("llama_cpp_llm", dict(model_path="model.gguf"))


    def test_local_profile_uses_only_its_own_effective_model_settings(self):
        from kuro_launcher.runtime_conf import build_runtime_conf
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            inherited = dict(model="remote", base_url="https://example.invalid", llm_api_key="SYNTHETIC_CLOUD")
            configs = dict(ollama_llm=inherited)
            (folder/"conf.yaml").write_text(json.dumps(dict(
                character_config=dict(agent_config=dict(llm_configs=configs)))), encoding="utf8")
            config = dict(base_url="http://127.0.0.1:11434/v1", model="fixture")
            agent = dict(agent_settings=dict(basic_memory_agent=dict(llm_provider="ollama_llm", use_mcpp=False)),
                         llm_configs=dict(ollama_llm=config))
            file = folder/"role.yaml"
            def compose():
                file.write_text(json.dumps(dict(character_config=dict(conf_uid="other",agent_config=agent))),
                                encoding="utf8")
                return build_runtime_conf(folder,file,None,"127.0.0.1",1,"bridge","127.0.0.1",2,
                    "TEST_PROVIDER","openai_llm","TEST_MODEL","remote","TEMP_KEY","INJECT_FLAG",
                    "TEST_KEY","TEST_OTHER",local_only=True)
            with patch.dict("os.environ",dict(TEST_PROVIDER="openai_llm",TEST_KEY="SYNTHETIC_CLOUD")):
                runtime, role = compose()
                self.assertEqual(role["agent_config"]["llm_configs"]["ollama_llm"], dict(config,llm_api_key="local"))
                self.assertNotIn("SYNTHETIC_CLOUD",json.dumps(runtime))
                basic = role["agent_config"]["agent_settings"]["basic_memory_agent"]
                self.assertEqual(basic["llm_provider"],"ollama_llm")
                self.assertFalse(basic["use_mcpp"])
                config.pop("base_url")
                with self.assertRaises(ValueError):
                    compose()

    def test_no_implicit_remote_factory(self):
        for model in ("name-cloud", "name:CLOUD", "  model", "model "):
            with self.assertRaises(ValueError):
                LLMFactory.create_llm("openai_compatible_llm", local_only=True, model=model,
                                      base_url="http://127.0.0.1:11434/v1")
        with self.assertRaises(ValueError):
            LLMFactory.create_llm("openai_llm", local_only=True, model="cloud")


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_provider_socket_does_not_follow_redirect_or_inherit_cloud_values(self):
        requests = []

        async def receive(reader, writer):
            header = await reader.readuntil(b"\r\n\r\n")
            requests.append(header)
            if len(requests) == 1:
                answer = b"307 Temporary Redirect\r\nLocation: /other"
            else:
                answer = b"403 Forbidden"
            writer.write(b"HTTP/1.1 " + answer + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(receive, "127.0.0.1", 0)
        async with server, self._local_model(server) as model:
            messages = [dict(role="user", content="test")]
            chunks = [item async for item in model.chat_completion(messages)]
        self.assertEqual(len(requests), 1)
        self.assertNotIn(b"SYNTHETIC_CLOUD", requests[0])
        self.assertIsInstance(chunks[-1], ProviderFailure)

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _local_model(self, server):
        url = "http://127.0.0.1:%s/v1" % server.sockets[0].getsockname()[1]
        with patch.dict("os.environ", dict(OPENAI_API_KEY="SYNTHETIC_CLOUD", OPENAI_ORG_ID="SYNTHETIC_CLOUD",
                                           OPENAI_PROJECT_ID="SYNTHETIC_CLOUD")):
            model = AsyncLLM("local", url, llm_api_key=None, organization_id=None, project_id=None)
            model.client.max_retries = 0
            try:
                yield model
            finally:
                await model.client.close()

    async def test_catalog_checked_each_time_and_replaced_alias_gets_no_prompt(self):
        tag = dict(name="fixture:latest", digest="2" * 64, size=200)
        catalog = {"models": [tag]}
        native_result = dict(message={"role":"assistant","content":"ok"}, done=True, done_reason="stop",
                             prompt_eval_count=132, eval_count=7)
        traffic = []

        async def serve(reader, writer):
            header = await reader.readuntil(b"\r\n\r\n")
            method, target, _ = header.splitlines()[0].split()
            headers = dict(line.split(b": ",1) for line in header.splitlines()[1:] if b": " in line)
            body = await reader.readexactly(int(headers.get(b"Content-Length", b"0")))
            traffic.append((method,target,header,body))
            if method == b"GET":
                payload = json.dumps(catalog).encode()
                media = b"application/json"
            elif target == b"/api/chat":
                media = b"application/json"
                payload = json.dumps(native_result).encode()
            else:
                media = b"text/event-stream"
                payload = (b'data: {"choices":[{"index":0,"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\n'
                           b'data: [DONE]\n\n')
            writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: "+media+
                         b"\r\nContent-Length: "+str(len(payload)).encode()+b"\r\n\r\n"+payload)
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        endpoint = "http://127.0.0.1:%s/v1/" % server.sockets[0].getsockname()[1]
        async with server:
            with patch("requests.post", side_effect=AssertionError("no warmup or unload")):
                model = LLMFactory.create_llm("ollama_llm", local_only=True, base_url=endpoint, model="fixture")
                try:
                    async def request():
                        return [chunk async for chunk in model.chat_completion(
                            [dict(role="user",content="SYNTHETIC_PRIVATE")])]
                    self.assertEqual(model.local_evidence, {"state":"pending"})
                    self.assertEqual(await request(), ["ok"])
                    self.assertEqual(model.local_evidence, {"state":"ollama_catalog", "digest":"2"*16})
                    bad = [
                        [dict(tag, remote_model="upstream")], [dict(tag, remote_host="upstream")],
                        [dict(tag,size=0)], [dict(tag,digest=None)], [dict(tag,name="other")],
                        [], [tag, tag], "invalid",
                    ]
                    for invalid in bad:
                        catalog["models"] = invalid
                        failure, = await request()
                        self.assertIsInstance(failure, ProviderFailure)
                        self.assertEqual(failure.code,"local_unverified")
                        self.assertEqual(model.local_evidence, {"state":"unverified"})
                    self.assertEqual([t for m,t,_,_ in traffic if m==b"POST"], [b"/v1/chat/completions"])
                    checks = [(t,h,b) for m,t,h,b in traffic if m==b"GET"]
                    self.assertEqual(len(checks), len(bad)+1)
                    for target, header, body in checks:
                        self.assertEqual((target,body), (b"/api/tags", b""))
                        self.assertNotIn(b"SYNTHETIC_", header)
                        self.assertNotIn(b"Authorization:", header)
                    self.assertIn(b"SYNTHETIC_PRIVATE",traffic[1][3])
                    catalog["models"] = [dict(tag, digest="1"*64)]
                    self.assertEqual(await request(),["ok"])
                    self.assertEqual(model.local_evidence["digest"],"1"*16)
                    self.assertNotIn("response_format", json.loads(traffic[-1][3]))
                    model.response_schema = dict(type="object", properties={"value":dict(type="string")})
                    model.work_num_ctx = 16384
                    self.assertEqual(await request(), ["ok"])
                    sent = json.loads(traffic[-1][3])
                    self.assertEqual(traffic[-1][1], b"/api/chat")
                    self.assertNotIn(b"Authorization:", traffic[-1][2])
                    self.assertEqual(sent["format"], model.response_schema)
                    self.assertFalse(sent["truncate"])
                    self.assertFalse(sent["shift"])
                    self.assertEqual(sent["options"]["num_ctx"], 16384)
                    self.assertEqual(model.last_usage, dict(input_tokens=132, output_tokens=7, cached_tokens=None))
                    native_result["done_reason"] = "length"
                    failure, = await request()
                    self.assertEqual(failure.code, "local_context")
                    self.assertNotIn("ok", str(failure))
                    native_result.clear()
                    native_result["error"] = "the prompt is longer than the context length PRIVATE"
                    failure, = await request()
                    self.assertEqual(failure.code, "local_context")
                    self.assertNotIn("PRIVATE", str(failure))
                    self.assertEqual([t for m,t,_,_ in traffic[-6:] if m == b"POST"], [b"/api/chat"]*3)
                    catalog["models"] = []
                    failure, = await request()
                    self.assertEqual(failure.code, "local_unverified")
                    self.assertEqual(traffic[-1][0], b"GET")
                    self.assertIsNone(model.last_usage)
                finally:
                    await model.client.close()
