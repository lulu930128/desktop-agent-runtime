import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import httpx
from openai import APIError, RateLimitError

from open_llm_vtuber.agent.stateless_llm.openai_compatible_llm import AsyncLLM, ProviderFailure
from test_gpt6_responses_routing import FakeStream


def fragment(args):
    fn = NS(name="lookup", arguments=args)
    call = NS(index=0, id="one", type="function", function=fn)
    return NS(choices=[NS(delta=NS(tool_calls=[call], content=None))])


class CompatibleStream(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.llm = AsyncLLM("compatible", "https://example.invalid/v1", "fixture")
        await self.llm.client.close()
        self.create = AsyncMock()
        self.llm.client = NS(chat=NS(completions=NS(create=self.create)))
        self.request = httpx.Request("POST", "https://example.invalid/v1")

    async def collect(self):
        return [item async for item in self.llm.chat_completion([], tools=[{"type": "function"}])]

    async def test_empty_usage_chunks_do_not_end_fragments(self):
        empty = NS(choices=[])
        stream = FakeStream([empty, fragment('{"a":'), empty, fragment("1}"), empty])
        self.create.return_value = stream
        events = await self.collect()
        self.assertEqual(events[0][0].function.arguments, '{"a":1}')
        self.assertTrue(stream.closed)

    async def test_unsupported_is_per_request(self):
        self.create.side_effect = [
            APIError("model does not support tools", self.request, body=None),
            FakeStream([fragment("{}")]),
        ]
        self.assertEqual(await self.collect(), ["__API_NOT_SUPPORT_TOOLS__"])
        events = await self.collect()
        self.assertTrue(self.llm.support_tools)
        self.assertEqual(self.create.await_args.kwargs["tools"], [{"type": "function"}])
        self.assertEqual(events[0][0].function.name, "lookup")

    async def test_rate_limit_is_typed(self):
        self.create.side_effect = RateLimitError(
            "private-fixture", response=httpx.Response(429, request=self.request), body=None
        )
        (failure,) = await self.collect()
        self.assertIsInstance(failure, ProviderFailure)
        self.assertEqual(failure.code, "rate_limit")
        self.assertNotIn("private-fixture", failure)
