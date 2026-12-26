"""Synthetic life receipts, real Journal and scheduler. No real inference or personal data."""
import asyncio
import json
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx

import test_local_lab as lab
from test_autonomous_life import K, at
from open_llm_vtuber.agent_workspace import author, life, life_time as clock, local_choices


class WakeTests(IsolatedAsyncioTestCase):
    for method in ("override", "persona", "model", "paper", "start", "stop", "settle", "pick",
                   "create", "enable_personal", "cmd", "enable", "wait_for", "asyncSetUp"):
        locals()[method] = getattr(lab.LocalLab, method)

    def installed(self):
        rows = [dict(id=lab.MODEL, provider="ollama", name=local_choices.PREFERRED, levels=["off"], selectable=True)]
        discover = AsyncMock(return_value=rows)
        self.override(patch.object(local_choices, "discover", discover))
        return discover

    async def test_dec24_late_bad_write_does_not_cancel_rest(self):
        self.installed()
        self.now = at(24, "14:01") + 6000
        self.pick(K, "new", title="觀星筆記")

        def factory(**kwargs):
            async def respond(messages, system):
                if "decision" in json.loads(messages[0]["content"]):
                    self.now += 9000
                    yield json.dumps(dict(text="完成記錄。", takeaway="下次再看。",
                                          next_intent=dict(kind="revisit", requested_at="14:00")))
                else:
                    yield json.dumps(dict(self.decisions[K], next_intent=dict(
                        kind="rest_until", requested_at="2026-12-24T14:05:00+08:00")))
            return NS(model=kwargs["model"], chat_completion=respond, last_usage=self.usage)

        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        key = await self.enable(K, lab.MODEL, True)
        job = await self.settle(key)
        self.assertEqual(self.now, at(24, "14:01") + 15000)
        self.assertEqual(self.db.job(job["nextJob"])["due"], at(24, "14:05"))
        self.assertEqual(life.state(self.db, K)["reason"], "rest_until")
        self.assertTrue(any(e["kind"] == "life_fallback" for e in job["events"]))
        with self.db.write():
            life.repair(self.db, self.now)
        self.assertEqual(life.current(self.db, K)["id"], job["nextJob"])

    def test_relative_time_and_legacy_schema(self):
        now = at(24, "22:59")
        def parse(**kw):
            return clock.intent(dict(next_intent=dict(kind="revisit", **kw)), {}, now)
        for fields in (dict(requested_at="PT90M"), dict(after_minutes=90), dict(requested_at="+90m"),
                       dict(requested_at="2026-12-24T16:29:00Z")):
            self.assertEqual(parse(**fields)["at"], at(25, "00:29"))
        for fields in (dict(after_minutes=True), dict(requested_at="PT0M"),
                       dict(planned_minutes=15), dict(requested_at="2026-12-24T23:00:00"),
                       dict(after_minutes=1, requested_at="PT2M")):
            self.assertEqual(parse(**fields)["fallback"], "invalid_intent")
        self.assertEqual(parse(requested_at="2026-12-24T22:59:00+08:00")["fallback"], "elapsed_intent")
        self.assertEqual(clock.fallback({"kind": "default", "fallback": "invalid_or_elapsed_intent"},
                                        {}, now), "invalid_or_elapsed_intent")
        self.assertIsNone(clock.fallback({"kind": "default"}, {}, now))
        self.assertEqual(clock.fallback(parse(requested_at="PT1M"), {}, now+60000), "elapsed_intent")

    def test_event_revalidation(self):
        now = at(24, "14:01")
        event = dict(at=now+60000, wake=True, cancelled=False)
        state = dict(plans={"one": event}, config=clock.DEFAULTS, visits=[])
        intent = clock.intent(dict(next_intent=dict(kind="wait_event", event_ref="one")), state, now)
        self.assertEqual(intent, dict(kind="wait_event", event="one"))
        event.update(at=now+120000)
        self.assertEqual(clock.candidates(state, now), (event["at"], "event"))
        for delta in (dict(cancelled=True), dict(consumed="prior"), dict(wake=False)):
            state["plans"]["one"] = dict(event, **delta)
            self.assertEqual(clock.fallback(intent, state, now), "invalid_event")
            self.assertEqual(clock.candidates(state, now), (at(24, "20:00"), "base"))

    async def test_catalog_failure_resumes_original_without_charge(self):
        discover = self.installed()
        key = await self.enable(K, lab.MODEL)
        discover.side_effect = httpx.ReadTimeout("no tags")
        self.now = at(17, "09:00")
        for delay in (30, 60, 120, 240, 300, 300, 300):
            self.desk.touch()
            for _ in range(300):
                if self.db.job(key)["due"] > self.now:
                    break
                await asyncio.sleep(.01)
            self.assertEqual(life.state(self.db, K)["reason"], "model_connection_unavailable")
            self.assertEqual(self.db.job(key)["due"], self.now + delay * 1000)
            self.assertEqual(life.current(self.db, K)["id"], key)
            self.now += delay * 1000
        self.assertEqual(life.snapshot(self.db, K, self.now)["usage"]["recent"], [])
        discover.side_effect = None
        def factory(**kwargs):
            async def respond(messages, system):
                yield json.dumps(self.decisions[K])
            return NS(model=kwargs["model"], chat_completion=respond, last_usage=self.usage)
        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        self.assertEqual((await self.settle(key))["outcome"], "rest")
        self.assertEqual(life.snapshot(self.db, K, self.now)["usage"]["tokens"], 5)
        discover.assert_awaited_with(target=lab.MODEL)

    async def test_backoff_respects_window_and_earlier_base(self):
        self.installed()
        key = await self.enable(K, lab.MODEL)
        with self.db.write():
            s = life.state(self.db, K)
            s["probeFailures"] = 5
            for start, due in (("13:59", at(17, "14:00")), ("22:59", at(18, "08:00"))):
                self.now = at(17, start)
                life.defer(self.db, s, clock.base(s["config"], self.now), "model_catalog_unavailable")
                self.assertEqual(self.db.job(key)["due"], due)
            self.assertEqual(s["probeFailures"], 5)

    async def test_http_500_then_incompatible_thinking_never_sends(self):
        discover = self.installed()
        key = await self.enable(K, lab.MODEL, thinking="off")
        request = httpx.Request("GET", local_choices.ORIGIN + "/api/tags")
        discover.side_effect = httpx.HTTPStatusError(
            "private", request=request, response=httpx.Response(500, request=request))
        self.now = at(17, "09:00")
        self.desk.touch()
        await self.wait_for(key, "model_catalog_unavailable")
        self.assertEqual(self.db.job(key)["due"], self.now + 30000)
        discover.side_effect = None
        discover.return_value[0]["levels"] = []
        self.now += 30000
        self.desk.touch()
        await self.wait_for(key, "model_capability_unavailable")
        snap = life.snapshot(self.db, K, self.now)
        self.assertEqual(snap["locked"]["config"]["thinking"], "off")
        self.assertEqual(snap["usage"]["recent"], [])
        self.assertNotIn("private", str(snap["errors"]))
        self.assertEqual(self.calls, [])

    def test_extend_preserves_existing_decision_fields(self):
        variant = dict(type="object", properties={"draft": dict(type="boolean")}, required=["draft"])
        schema = dict(anyOf=[variant, dict(type="null")])
        clock.extend(schema)
        clock.extend(schema)
        self.assertEqual(variant["required"], ["draft", "next_intent"])
        fields, empty = variant["properties"]["next_intent"]["anyOf"]
        self.assertEqual(empty["type"], "null")
        self.assertEqual(set(fields["required"]),
                         {"kind", "requested_at", "planned_minutes", "event_ref", "reason"})

    async def test_only_exact_local_model_is_described(self):
        paths = []
        def route(req):
            paths.append(req.url.path)
            if req.url.path == "/api/tags":
                return httpx.Response(200, json=dict(models=[
                    dict(name=name, size=1, digest="a"*64) for name in (local_choices.PREFERRED, "other")
                ]))
            self.assertEqual(json.loads(req.content)["model"], local_choices.PREFERRED)
            return httpx.Response(200, json=dict(capabilities=["completion"]))
        client = httpx.AsyncClient(base_url=local_choices.ORIGIN, transport=httpx.MockTransport(route))
        with patch.object(httpx, "AsyncClient", return_value=client):
            self.assertEqual((await local_choices.discover(target=lab.MODEL))[0]["id"], lab.MODEL)
        self.assertEqual(paths, ["/api/tags", "/api/show"])

    def adapter(self, replies):
        from open_llm_vtuber.agent.stateless_llm import local_model
        self.installed()
        self.override(patch.object(local_model, "local_digest", AsyncMock(return_value="fixture")))
        post = AsyncMock(side_effect=replies)

        def factory(**kwargs):
            model = lab.FACTORY(**kwargs)
            model._loopback_client.post = post
            model.running_model = AsyncMock(return_value=dict(size=100, size_vram=100, context_length=16384))
            return model

        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        return post

    async def test_preconnect_failure_then_metered_recovery(self):
        post = self.adapter([httpx.ConnectError("private"), httpx.Response(200, json=dict(
            done=True, done_reason="stop", model=local_choices.PREFERRED,
            message=dict(role="assistant", content=json.dumps(self.decisions[K])),
            prompt_eval_count=3, eval_count=2, eval_duration=25000000, load_duration=42))])
        key = await self.enable(K, lab.MODEL, True)
        await self.wait_for(key, "model_connection_unavailable")
        snap = life.snapshot(self.db, K, self.now)
        self.assertNotIn("unknown", snap)
        self.assertEqual(snap["usage"]["recent"][0]["ollama_error"], "connection_before_dispatch")
        self.assertEqual(snap["usage"]["spent"], 0)
        self.now += 30000
        self.assertEqual((await self.settle(key))["outcome"], "rest")
        usage = life.snapshot(self.db, K, self.now)["usage"]
        self.assertEqual(usage["spent"], 5)
        self.assertEqual(usage["recent"][0]["tokensPerSecond"], 80)
        self.assertEqual(usage["recent"][0]["size_vram"], 100)
        self.assertEqual(post.await_count, 2)

    async def test_post_timeout_preserves_original_reservation_across_midnight(self):
        post = self.adapter([httpx.ReadTimeout("private")])
        key = await self.enable(K, lab.MODEL, True)
        await self.settle(key, "blocked")
        self.now = at(18, "14:00")
        with self.db.write():
            life.repair(self.db, self.now)
        await self.settle(key, "blocked")
        snap = life.snapshot(self.db, K, self.now)
        self.assertEqual(snap["pendingUsage"]["id"], snap["unknown"])
        self.assertEqual(snap["pendingUsage"]["ollama_error"], "delivery_unknown")
        self.assertEqual(snap["usage"]["recent"], [])
        self.assertIsNone(self.db.job(key)["nextJob"])
        post.assert_awaited_once()

    async def test_ambiguous_dispatch_is_never_rejected(self):
        for error, rejected in ((httpx.ConnectError, True), (httpx.ConnectTimeout, True),
                                (httpx.ReadTimeout, False), (httpx.WriteError, False)):
            post = AsyncMock(side_effect=error("private"))
            llm = NS(temperature=None, model="fixture", response_schema={}, client=NS(timeout=10),
                     _local_catalog="http://127.0.0.1:11434/api/tags", _loopback_client=NS(post=post))
            row = dict(mapped=False)
            result = await local_choices.OllamaLLM._ollama_work(llm, [], "", row)
            self.assertEqual(getattr(result, "model_rejected", False), rejected)
            self.assertNotIn("private", str(row))
            post.assert_awaited_once()
