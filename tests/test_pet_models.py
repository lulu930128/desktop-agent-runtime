import asyncio
import os
import unittest
from contextlib import AsyncExitStack
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from open_llm_vtuber.agent_workspace import local_choices, turn_models
from open_llm_vtuber.agent.stateless_llm.openai_compatible_llm import ProviderFailure
from open_llm_vtuber.agent_workspace.records import WorkError

LOCAL = dict(id="ollama:sample", name="sample", provider="ollama", selectable=True,
             status="supported", levels=["off","on"])
CLOUD = dict(id="gpt-6.3-astra", name="gpt-6.3-astra", provider="openai", selectable=True)
CATALOG = dict(models=[CLOUD,LOCAL])


class Routes(unittest.IsolatedAsyncioTestCase):
    async def test_first_definitive_rejection_only(self):
        for output, definitive, switched in (([],True,True),([],False,False),(["text"],True,False),
                                              ([["tool"]],True,False)):
            with self.subTest(output=output,definitive=definitive):
                async def remote(*args, **kwargs):
                    for part in output:
                        yield part
                    error = ProviderFailure("synthetic failure", "api_error")
                    error.model_rejected = definitive
                    yield error
                async def local(*args, **kwargs):
                    yield "synthetic local answer"
                settings=dict(model=CLOUD["id"], thinking="high", sources={})
                llm=NS(client=NS(base_url="https://api.openai.com/v1"), chat_completion=remote)
                ready=NS(chat_completion=local,model="sample",reasoning_capability=None)
                async with AsyncExitStack() as stack:
                    with patch.object(local_choices,"initialize",AsyncMock(return_value=ready)) as init:
                        agent=await turn_models.prepare(llm,settings,CATALOG,{},stack)
                        result=[item async for item in agent.chat_completion([],reasoning=NS(requested="high"))]
                        self.assertEqual(init.await_count,int(switched))
                        self.assertEqual(settings["provider"],"ollama" if switched else "openai")
                        if switched:self.assertEqual(result,["synthetic local answer"])
                        else:self.assertEqual(result[:-1],output)

    async def test_failed_local_load_uses_next_installed_choice(self):
        backup = dict(LOCAL, id="ollama:backup", name="backup")
        settings = dict(model=LOCAL["id"], thinking="on", sources={})
        ready = object()
        init = AsyncMock(side_effect=[WorkError("MODEL_UNAVAILABLE"), ready])
        with patch.object(local_choices, "initialize", init):
            async with AsyncExitStack() as stack:
                result = await turn_models.prepare(None, settings, dict(models=[backup, CLOUD, LOCAL]), {}, stack)
        self.assertIs(result, ready)
        self.assertEqual([call.args[0]["id"] for call in init.await_args_list], [LOCAL["id"], backup["id"]])
        self.assertEqual((settings["model"], settings["provider"], settings["fallbackFrom"]),
                         (backup["id"], "ollama", LOCAL["id"]))

    async def test_turn_closes_ollama_transport_on_success_and_load_failure(self):
        for load_ok in (True, False):
            with self.subTest(load_ok=load_ok):
                client = NS(close=AsyncMock())
                reply = NS(raise_for_status=lambda: None, json=lambda: {"done": load_ok})
                stub = NS(running_model=AsyncMock(return_value=None), client=client, require_local=lambda _: None, model="sample",
                          _local_catalog={}, _loopback_client=NS(post=AsyncMock(return_value=reply)),
                          discover_reasoning=AsyncMock(return_value=NS(status="supported")))
                with patch.object(local_choices, "OllamaLLM", return_value=stub), patch(
                    "open_llm_vtuber.agent.stateless_llm.local_model.local_digest", AsyncMock(return_value="digest")
                ):
                    async with AsyncExitStack() as stack:
                        if load_ok:
                            self.assertIs(await local_choices.initialize(LOCAL, stack), stub)
                        else:
                            with self.assertRaisesRegex(WorkError, "MODEL_UNAVAILABLE"):
                                await local_choices.initialize(LOCAL, stack)
                        client.close.assert_not_awaited()
                    client.close.assert_awaited_once()
                    self.assertEqual(client.max_retries, 0)

    async def test_failed_local_initialization_is_terminal(self):
        async with AsyncExitStack() as stack:
            with patch.object(local_choices,"initialize",AsyncMock(side_effect=WorkError("MODEL_UNAVAILABLE"))) as init:
                with self.assertRaisesRegex(WorkError,"MODEL_UNAVAILABLE"):
                    await turn_models.prepare(None, dict(model=LOCAL["id"]), CATALOG, {}, stack)
                self.assertEqual(init.await_count,1)


@unittest.skipUnless(os.getenv("PET_MODEL_LIVE_LOCAL")=="1","opt-in installed Ollama generation")
class LocalTurn(unittest.IsolatedAsyncioTestCase):
    async def test_real_local_only_workspace_turn(self):
        from test_lululab_runtime import WorkspaceTest
        s=WorkspaceTest()
        s.addCleanup=self.addCleanup
        s.addAsyncCleanup=self.addAsyncCleanup
        await s.asyncSetUp()
        s.managed_models()  # Synthetic OpenAI inventory. No cloud transport.
        s.kuro.agent_engine._use_mcpp=False
        target=dict(actor="kuro")
        data=await s.api("settings",target)
        items=[v for v in data["capabilities"]["models"] if v.get("provider")=="ollama" and v["selectable"]]
        self.assertTrue(items)
        option=next((v for v in items if v["name"]==local_choices.PREFERRED),items[0])
        thinking="off" if "off" in option["levels"] else "default"
        saved=await s.api("settingsUpdate",dict(target,scope="selection",settingsVersion=data["version"],
                          patch=dict(model=option["id"],thinking=thinking)),write=True)
        r=await s.api("send",dict(target,renderer="web-v1",settingsVersion=saved["version"],
                                  message="Only reply with OK. Do not call tools."),write=True)
        if "kuro" in s.g.active:
            await asyncio.wait_for(asyncio.shield(s.g.active["kuro"][0]),180)
        receipt=await s.api("receipt",dict(target,request=r["id"]))
        self.assertEqual(receipt["state"],"finished",receipt.get("error"))
        self.assertTrue(receipt["text"].strip())
        self.assertEqual(receipt["settings"]["provider"],"ollama")
        self.assertEqual(receipt["settings"]["modelName"],option["name"])
        self.assertTrue(any(row.get("meter_provider")=="ollama" and row.get("output_tokens",0)>0 for row in receipt["usage"]))
        self.assertFalse(s.calls)
        self.assertFalse(receipt["tools"])
        yuki=await s.api("settings",dict(actor="yuki"))
        self.assertFalse(yuki["selection"])
        # A temporary turn override cannot replace the actor's durable selection.
        self.assertEqual((await s.api("settings",target))["selection"],saved["selection"])
        print("LOCAL_RECEIPT",option["name"],receipt["state"],len(receipt["text"]),len(receipt["tools"]),receipt["usage"][0]["output_tokens"])
