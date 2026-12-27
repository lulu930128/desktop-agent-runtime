"""PI P12. Mixed cloud+local and dual local inference in the real Workspace.

Run under ProjectTestTemp with unittest, or as a script with --cycles 24
and optionally --baseline to load the pre-change life_budget module.
No external provider, Ollama, desktop config or user data.
"""
import argparse
import asyncio
from collections import Counter
import hashlib
import json
from math import ceil
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, main
from unittest.mock import AsyncMock, patch

import httpx


BASELINE = False
CYCLES = 3
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--cycles", type=int, default=24)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = Path(os.environ["PROJECT_TEST_TEMP"]).resolve(strict=True)
    if output.parent != (root / "temp").resolve() or args.cycles < 1:
        parser.error("Run with ProjectTestTemp and positive --cycles")
    sys.path.insert(0, str(root))
    BASELINE, CYCLES = args.baseline, args.cycles
    if BASELINE:
        import launcher_qt  # noqa: F401
        from open_llm_vtuber import agent_workspace
        original = output / "original"
        original.mkdir()
        path = "56134237:Open-LLM-VTuber/src/open_llm_vtuber/agent_workspace/life_budget.py"
        (original / "life_budget.py").write_bytes(subprocess.check_output(["git", "show", path], cwd=root))
        agent_workspace.__path__.insert(0, str(original))

# Import after selecting the measured life_budget implementation.
import test_local_lab as lab  # noqa: E402
from open_llm_vtuber.agent_workspace import (  # noqa: E402
    author, exploration, life, life_budget, local_choices, turn_models,
)


CLOUD = "gpt-5.1"
LOCAL = local_choices.PREFERRED
ACTORS = lab.K, lab.Y


def latency(values):
    data = sorted(values)
    return {key: round(data[ceil(len(data)*quantile)-1], 3)
            for key, quantile in (("p50", .5), ("p95", .95), ("max", 1))}


class InferenceTests(IsolatedAsyncioTestCase):
    for method in ("override", "persona", "model", "paper", "start", "stop", "settle", "pick",
                   "create", "enable_personal", "cmd", "enable", "wait_for"):
        locals()[method] = getattr(lab.LocalLab, method)

    async def asyncSetUp(self):
        await lab.LocalLab.asyncSetUp(self)
        asyncio.get_running_loop().set_debug(False)
        self.requests = Counter()
        self.starts = {}
        self.active_local = False
        self.account = AsyncMock(return_value=({CLOUD}, False))
        self.override(patch.object(turn_models, "launcher", return_value=(None, [CLOUD], ())))
        self.override(patch.object(turn_models, "account_models", self.account))
        self.override(patch.object(exploration, "role_memories", return_value=[]))
        self.override(patch.object(author.LLMFactory, "create_llm", self.factory))
        for profile in self.configs.values():
            profile.character_config.agent_config.llm_configs.openai_llm.model_dump = lambda: dict(
                model="chat", base_url="https://api.openai.com/v1", llm_api_key="fixture")

        async def route(request):
            if request.url.path == "/api/tags":
                self.requests["tags"] += 1
                return httpx.Response(200, json=dict(models=[
                    dict(name=m, digest="a"*64, size=1000) for m in (LOCAL, "slow", "other")]))
            self.assertEqual(request.url.path, "/api/show")
            model = json.loads(request.content)["model"]
            self.requests[model] += 1
            await asyncio.sleep(.06 if model == "slow" else .002)
            return httpx.Response(200, json=dict(capabilities=["completion"]))

        def client(**kw):
            return httpx.AsyncClient(transport=httpx.MockTransport(route), **kw)

        self.override(patch.object(local_choices, "httpx", NS(AsyncClient=client, HTTPError=httpx.HTTPError)))

    def factory(self, llm_provider, **kw):
        async def respond(messages, system):
            actor = json.loads(messages[0]["content"])["author"]
            local = llm_provider == "ollama_llm"
            self.assertEqual(kw["model"], LOCAL if self.which[actor] == lab.MODEL else CLOUD)
            self.assertEqual(local, self.which[actor] == lab.MODEL)
            self.assertNotIn(actor, self.starts)
            self.starts[actor] = (perf_counter() - self.wake)*1000
            if local:
                self.assertFalse(self.active_local)
                self.active_local = True
            try:
                await asyncio.sleep(.005)
                yield json.dumps(self.decisions[actor])
            finally:
                if local:
                    self.active_local = False

        return NS(model=kw["model"], chat_completion=respond, last_usage=self.usage.copy())

    async def workload(self, models):
        self.which = dict(zip(ACTORS, models))
        jobs = {a: await self.enable(a, self.which[a]) for a in ACTORS}
        self.requests.clear()
        self.account.reset_mock()
        samples = []
        for n in range(CYCLES):
            self.now, = {self.db.job(key)["due"] for key in jobs.values()}
            self.starts.clear()
            self.wake = perf_counter()
            self.desk.touch()
            for actor, key in jobs.items():
                job = await self.settle(key)
                self.assertEqual((job["outcome"], job["actors"]), ("rest", [actor]))
                self.assertEqual(sum(e["kind"] == "started" for e in job["events"]), 1)
                usage = life.snapshot(self.db, actor, self.now)["usage"]
                self.assertEqual((usage["unknown"], usage["tokens"]), (0, (n % 3+1)*5))
                self.assertEqual(life.current(self.db, actor)["id"], job["nextJob"])
                jobs[actor] = job["nextJob"]
            self.assertEqual(set(self.starts), set(ACTORS))
            samples.append(dict(self.starts, completed=(perf_counter()-self.wake)*1000))
        print(json.dumps(dict(baseline=BASELINE, cycles=CYCLES, models=models,
                              sha256=hashlib.sha256(Path(life_budget.__file__).read_bytes()).hexdigest(),
                              waitingMs={k: latency([s[k] for s in samples]) for k in samples[0]},
                              requests=dict(self.requests), accounts=self.account.await_count)), flush=True)
        cloud = models.count(CLOUD)*CYCLES
        probes = 2*CYCLES if BASELINE else 2*CYCLES-cloud
        self.assertEqual(self.account.await_count, cloud)
        self.assertEqual(self.requests, Counter(tags=probes, slow=cloud if BASELINE else 0,
                                                other=cloud if BASELINE else 0, **{LOCAL: probes}))

    async def test_mixed_kuro_cloud(self):
        await self.workload((CLOUD, lab.MODEL))

    async def test_mixed_yuki_cloud(self):
        await self.workload((lab.MODEL, CLOUD))

    async def test_both_local(self):
        await self.workload((lab.MODEL, lab.MODEL))

    async def test_full_catalog_and_cloud_revocation(self):
        profile = self.configs[lab.K]
        items = await life_budget.catalog(profile)
        self.assertEqual({item["id"] for item in items},
                         {CLOUD, lab.MODEL, "ollama:slow", "ollama:other"})
        key = await self.enable(lab.K, CLOUD)
        self.account.return_value = (set(), False)
        self.now = self.db.job(key)["due"]
        self.desk.touch()
        await self.wait_for(key, "model_unavailable")
        self.assertFalse(self.starts)
        self.assertEqual(life.snapshot(self.db, lab.K, self.now)["usage"]["tokens"], 0)
        profile.local_only = True
        self.assertFalse(any(item["id"] == CLOUD for item in await life_budget.catalog(profile)))

    async def test_target_preserves_fixed_model_and_local_only(self):
        profile = self.configs[lab.K]
        self.override(patch.object(turn_models, "launcher", return_value=(
            NS(model="gpt-5", local_only=False), [CLOUD, "gpt-5"], ())))
        fixed = await life_budget.catalog(profile, target=CLOUD)
        self.assertEqual([row["id"] for row in fixed], ["gpt-5"] if BASELINE else [])
        self.assertFalse(any(item["selectable"] for item in fixed))
        self.assertEqual([row["id"] for row in await life_budget.catalog(profile)], ["gpt-5"])
        self.account.reset_mock()
        profile.local_only = True
        self.assertFalse(await life_budget.catalog(profile, target=CLOUD))
        self.account.assert_not_awaited()


if __name__ == "__main__":
    main(argv=[sys.argv[0]])
