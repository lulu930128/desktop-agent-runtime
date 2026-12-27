"""RF2 r1 Windows scheduler soak, run under ProjectTestTemp with kuro-llm310 and psutil.

Run tests/rf2_stress.py --cycles 30 twice, adding --baseline for the original
four scheduler modules on the same WIP. Each cycle advances one synthetic
slot. Timings use the real monotonic clock. No UI, network or real model.
foregroundMs is an authorized life read under load, not chat TTFT.
releaseClaimMs excludes any simulatedDeferralMs skipped on the original path.
SQL includes observer queries. Method costs are inclusive and overlap.
"""
import argparse
import asyncio
from collections import Counter
from contextlib import closing
import hashlib
import json
from math import ceil
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
import psutil


def summary(samples):
    values = sorted(samples)
    return dict(n=len(values), **{
        name: round(values[ceil(p * len(values)) - 1], 3)
        for name, p in (("p50", .5), ("p95", .95), ("max", 1)) if values
    })


def resources(root):
    p = psutil.Process()
    io = p.io_counters()
    db = root / "journal.sqlite3"
    wal = db.with_name(db.name + "-wal")
    return dict(cpuMs=round(time.process_time() * 1000, 2), rss=p.memory_info().rss,
                handles=p.num_handles(), threads=p.num_threads(), read=io.read_bytes,
                written=io.write_bytes, db=db.stat().st_size, wal=wal.stat().st_size if wal.exists() else 0)


def checkpoint_read(root):
    uri = (root / "journal.sqlite3").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        return db.execute("PRAGMA quick_check").fetchall()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycles", type=int, default=30)
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    out = Path(os.environ["PROJECT_TEST_TEMP"]).resolve(strict=True)
    if (out.parent != (root / "temp").resolve() or Path(tempfile.gettempdir()).resolve() != out
            or args.cycles < 1):
        parser.error("Requires ProjectTestTemp and a positive number of cycles")
    sys.path.insert(0, str(root))
    import launcher_qt  # noqa: F401 - load the same runtime checkout as test_local_lab
    from open_llm_vtuber import agent_workspace
    if args.baseline:
        original = out / "original"
        original.mkdir()
        for name in ("runtime.py", "store.py", "life_budget.py", "life.py"):
            source = "2bc45e5:Open-LLM-VTuber/src/open_llm_vtuber/agent_workspace/" + name
            (original / name).write_bytes(subprocess.check_output(["git", "show", source], cwd=root))
        agent_workspace.__path__.insert(0, str(original))
    import test_local_lab as lab
    from open_llm_vtuber.agent_workspace import author, life, life_budget, local_choices, runtime, store

    os.chdir(out)
    os.environ.pop("KURO_VERIFY_RETRIEVAL", None)
    actors = (lab.K, lab.Y)
    modules = {m.__name__: hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()
               for m in (runtime, store, life_budget, life)}
    name = "baseline" if args.baseline else "candidate"

    class Soak(lab.LocalLab):
        async def exercise(self):
            loop = asyncio.get_running_loop()
            loop.set_debug(False)
            self.host.current_conversation_tasks = {}
            self.desktop.channels["fixture"] = {a: a for a in actors}
            self.offline = self.inference = False
            self.statuses = 0
            self.tokens = 0

            async def catalog(**kwargs):
                if self.offline:
                    raise httpx.ReadTimeout("synthetic outage")
                return [dict(id=lab.MODEL, provider="ollama", name=local_choices.PREFERRED,
                             levels=["off"], selectable=True)]

            async def status(payload):
                self.assertEqual(json.loads(payload)["type"], "agent-work-status")
                self.statuses += 1

            def model(**kwargs):
                self.assertTrue(kwargs["local_only"])

                async def respond(messages, system):
                    request = json.loads(messages[0]["content"])
                    actor = request["author"]
                    self.assertFalse(self.inference)
                    self.assertFalse(life_budget.foreground_busy(self.desktop, actor))
                    self.inference = True
                    try:
                        await asyncio.sleep(.005)
                        self.calls.append(actor)
                        if "decision" in request:
                            yield json.dumps(dict(findings=[dict(source="S1.1", point=actor)], takeaway="摘要"))
                        else:
                            yield json.dumps(self.decisions[actor])
                    finally:
                        self.inference = False
                return SimpleNamespace(model=kwargs["model"], chat_completion=respond, last_usage=self.usage.copy())

            self.override(patch.object(local_choices, "discover", catalog))
            self.override(patch.object(author.LLMFactory, "create_llm", model))
            for actor in actors:
                self.pick(actor, "new", title="潮汐", query="ocean circulation")
            jobs = {a: await self.enable(a, lab.MODEL) for a in actors}
            self.cost = Counter()
            self.track(runtime.Workspace, "_dispatch")
            for method in ("ready", "claim", "finish", "complete", "wait_seconds"):
                self.track(store.Journal, method)
            self.track(life_budget, "totals")
            self.db.db.set_trace_callback(self.count_sql)
            start = loop.time()
            initial = resources(self.root)
            self.assertTrue(self.root.is_relative_to(out))
            await asyncio.sleep(.2)
            idle = resources(self.root)
            with (out / (name + ".jsonl")).open("x", encoding="utf8") as stream:
                for n in range(args.cycles):
                    if n % 6 == 5:
                        await self.stop()
                        await self.start()
                        self.db.db.set_trace_callback(self.count_sql)
                    if n % 3:
                        self.host.client_connections["fixture"] = SimpleNamespace(send_text=status)
                    else:
                        self.host.client_connections.clear()
                    self.calls.clear()
                    self.public.clear()
                    record = await asyncio.wait_for(self.slot(n, jobs), 15)
                    self.assertEqual(bool(self.statuses), bool(n % 3))
                    record.update(slot=n, restarted=n % 6 == 5, uiConnected=bool(n % 3),
                                  elapsedMs=(loop.time()-start)*1000, resource=resources(self.root),
                                  cost=dict(self.cost), notifications=self.statuses)
                    print(json.dumps(record), file=stream, flush=True)
                    self.cost.clear()
                    self.statuses = 0
            self.assertEqual(sum(1 for _ in self.space.rglob("*.md")), args.cycles * 2)
            final = resources(self.root)
            report = dict(kind=name, simulatedSlots=args.cycles, modelFixture=lab.MODEL, modules=modules,
                          python=platform.python_version(), platform=platform.platform(), cpu=platform.processor(),
                          logicalCores=os.cpu_count(), utc=time.time(), initial=initial, idle=idle, final=final,
                          completed=args.cycles*2, meteredTokens=self.tokens,
                          delta={k: final[k]-initial[k] for k in final})
            # Read measurements only after capturing process resources.
            samples = {key: [] for key in ("releaseClaimMs", "simulatedDeferralMs", "slotMs", "foregroundMs",
                                           "lastClaimMs", "oldestPendingMs", "maintenanceMs")}
            costs = Counter()
            with open(stream.name, encoding="utf8") as data:
                for line in data:
                    row = json.loads(line)
                    costs.update(row["cost"])
                    for key in samples.keys() & row.keys():
                        samples[key].append(row[key])
            report.update({key: summary(v) for key, v in samples.items()}, cost=dict(costs))
            print(json.dumps(report))
            (out / (name + ".json")).write_text(json.dumps(report, indent=2), encoding="utf8")

        def count_sql(self, statement):
            self.cost["sql"] += 1

        def track(self, owner, name):
            original = getattr(owner, name)

            def timed(*args, **kwargs):
                t = time.perf_counter()
                try:
                    result = original(*args, **kwargs)
                    if name == "claim":
                        self.times.append(dict(job=result["job"], actor=result["actor"], phase=result["phase"],
                                               attempt=result["attempt"], atMs=self.ms()))
                    return result
                finally:
                    self.cost[name] += 1
                    self.cost[name + "Ms"] += (time.perf_counter()-t) * 1000
            self.override(patch.object(owner, name, timed))

        def ms(self):
            return (time.perf_counter() - self.t0) * 1000

        async def slot(self, n, jobs):
            # In-memory MockTransport, no real API cooldown or external effects.
            self.desk.papers.spacing.update(dict.fromkeys(self.desk.papers.spacing, 0))
            due, = {self.db.job(key)["due"] for key in jobs.values()}
            self.now = due
            self.times = []
            self.t0 = time.perf_counter()
            result = dict(due=due, claims=self.times, outcomes={})
            chat = actors[n % 2] if n % 3 != 2 else None
            if chat:
                turn = asyncio.get_running_loop().create_future()
                self.host.current_conversation_tasks[chat] = turn
            playing = dict(job=jobs[chat], seq=0) if chat else None
            if playing:
                self.desk.playback_changed(playing, True)
            self.offline = n % 6 == 2
            self.desk.touch()
            start = self.ms()
            check = asyncio.create_task(asyncio.to_thread(checkpoint_read, self.root))
            await asyncio.sleep(0)
            await self.cmd("life", chat or actors[0])
            result["foregroundMs"] = self.ms() - start
            self.assertEqual(await check, [("ok",)])
            result["maintenanceMs"] = self.ms() - start
            if self.offline:
                while any(life.state(self.db, a)["reason"] != "model_connection_unavailable" for a in actors):
                    await asyncio.sleep(.005)
                self.assertFalse(self.calls)
                self.offline = False
                self.now = max(self.db.job(key)["due"] for key in jobs.values())
                result["recoveryAfterMs"] = self.now-due
                self.desk.touch()
            if chat:
                peer = actors[1-n % 2]
                await self.settle(jobs[peer])
                self.assertNotIn(chat, self.calls)
                self.assertIn("chat", (life.state(self.db, chat)["reason"], self.db.step(jobs[chat], 0)["error"]))
                self.desk.playback_changed(playing, False)
                await asyncio.sleep(.01)
                self.now += 100
                release = self.ms()
                turn.set_result(None)
                retry = self.db.job(jobs[chat])["due"]
                if retry > self.now:
                    self.now = retry
                    self.desk.touch()
                result.update(chat=chat, simulatedDeferralMs=self.now-due-100)
                self.assertEqual(result["simulatedDeferralMs"], 2900 if args.baseline else 0)
            result["oldestPendingMs"] = self.now - due
            for actor, key in jobs.items():
                while self.db.job(key)["state"] in ("queued", "running"):
                    await asyncio.sleep(.005)
                job = self.db.detail(key)
                self.assertEqual((job["actors"], job["outcome"]), ([actor], "saved"))
                self.assertEqual(sum(e["kind"] == "accepted" for e in job["events"]), 1)
                self.assertEqual([s["actor"] for s in job["steps"]], [actor]*4)
                self.assertEqual(life.current(self.db, actor)["id"], job["nextJob"])
                usage = life.snapshot(self.db, actor, self.now)["usage"]
                self.assertEqual(usage["tokens"], 10 * (n % 3 + 1))
                self.assertEqual(usage["unknown"], 0)
                self.tokens += usage["tokens"] - 10 * (n % 3)
                jobs[actor] = job["nextJob"]
                self.assertGreater(self.db.job(jobs[actor])["due"], self.now)
                result["outcomes"][actor] = dict(job=key, nextJob=jobs[actor], tokens=usage["tokens"],
                                                 events=job["events"])
            self.assertCountEqual(self.calls, actors*2)
            self.assertEqual(len({c["attempt"] for c in self.times}), len(self.times))
            self.assertEqual(len(self.times), 10 if "recoveryAfterMs" in result else 8)
            result["lastClaimMs"] = self.times[-1]["atMs"]
            if chat:
                result["releaseClaimMs"] = next(c["atMs"] for c in self.times if c["actor"] == chat) - release
            result["slotMs"] = self.ms()
            return result

    if not unittest.TextTestRunner().run(Soak("exercise")).wasSuccessful():
        sys.exit(1)


if __name__ == "__main__":
    main()
