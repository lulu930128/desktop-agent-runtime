from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

from open_llm_vtuber.agent.agents.local_continuation import MARK, chat_completion
from open_llm_vtuber.agent.stateless_llm.openai_compatible_llm import ProviderFailure
from open_llm_vtuber.agent.stateless_llm.reasoning import ReasoningTurn, Capability


class Fake:
    workspace_options = {}
    _local_catalog = "loopback"
    reasoning_capability = Capability("fixture")

    def __init__(self, *answers):
        self.answers = iter(answers)
        self.calls = []

    async def chat_completion(self, messages, system, reasoning, **kwargs):
        self.calls.append((messages, system, reasoning.requested, kwargs))
        frames, row = next(self.answers)
        reasoning.requests.append(row)
        for value in frames:
            yield value


class Continuation(IsolatedAsyncioTestCase):
    async def collect(self, llm, history=None):
        messages = history or [dict(role="user", content="Complete ten steps")]
        return [item async for item in chat_completion(llm, ReasoningTurn("off"), messages, "test", tools=["tool"])]

    async def test_single_turn_no_round_limit(self):
        answers = [([str(i), "\n", MARK[:5], MARK[5:]], {}) for i in range(1, 10)]
        llm = Fake(*answers, (["10"], {}))
        self.assertEqual("".join(await self.collect(llm)), "\n\n".join(map(str, range(1, 11))))
        for history, system, level, kwargs in llm.calls:
            self.assertEqual(sum(m["role"]=="user" for m in history), 1)
            self.assertEqual(level, "off")
            self.assertEqual(kwargs["tools"], ["tool"])

    async def test_handoff_and_approval(self):
        llm = Fake((["步驟一。是否要我繼續？"], {}), (["步驟二"], {}))
        self.assertEqual("".join(await self.collect(llm)), "步驟一。\n\n步驟二")
        for text in ("需授權。是否要繼續？", "請選擇 A 或 B。", "完成。"):
            self.assertEqual("".join(await self.collect(Fake(([text], {})))), text)

    async def test_tools_failures_and_repeat(self):
        tools = [SimpleNamespace(id="a")]
        failure = ProviderFailure("failed", "connection")
        for value in [tools, failure]:
            self.assertIs((await self.collect(Fake(([value], {}))))[-1], value)
        chunk = (["step\n"+MARK], {})
        self.assertEqual((await self.collect(Fake(chunk, chunk)))[-1].code, "local_no_progress")

    async def test_reject_and_length(self):
        history = [dict(role="user", content="old"), dict(role="assistant", content="old"),
                   dict(role="user", content="current")]
        llm = Fake(([ProviderFailure("ctx","local_response")],dict(http_status=400,ollama_error="context_length")),
                   (["one",ProviderFailure("cut","local_context")],dict(continuable=True)), (["two"], {}))
        self.assertEqual("".join(await self.collect(llm,history)), "onetwo")
        self.assertEqual(llm.calls[1][0],history[-1:])
        self.assertEqual(len(history),3)

    async def test_rejection_preserves_desk_note_and_tool_evidence(self):
        history = [dict(role="user", content="old"), dict(role="assistant", content="old"),
                   dict(role="user", content="AGENT_NOTE_JSON {}"), dict(role="user", content="current"),
                   dict(role="assistant", content="", tool_calls=[{"id": "a"}]),
                   dict(role="tool", content="receipt", tool_call_id="a")]
        llm = Fake(([ProviderFailure("ctx", "local_response")], dict(http_status=400, ollama_error="context_length")),
                   (["done"], {}))
        self.assertEqual("".join(await self.collect(llm, history)), "done")
        self.assertEqual(llm.calls[1][0], history[2:])

    async def test_cloud_and_stop(self):
        llm = Fake((["step\n"+MARK], {}))
        llm._local_catalog = None
        self.assertEqual(await self.collect(llm), ["step\n"+MARK])
        llm = Fake((["step\n"+MARK], {}))
        stream = chat_completion(llm, ReasoningTurn(), [], "test")
        await stream.__anext__()
        await stream.aclose()
        self.assertEqual(len(llm.calls),1)
