"""Run with ProjectTestTemp and the VT interpreter. --compare runs ABBA against 2bc45e5."""
import asyncio
from collections import Counter
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

from loguru import logger
from kuro_launcher.memory_profiles import PROFILES
from open_llm_vtuber import character_memory_manager as manager, chat_history_manager as history
from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent
from open_llm_vtuber.agent.input_types import BatchInput, TextData, TextSource
from open_llm_vtuber.agent.output_types import SentenceOutput
from open_llm_vtuber.memory_semantics import LocalEncoder, local_encoder
from open_llm_vtuber.memory_rerank import LocalRelevance, local_reranker

QUERY = "lighthouse near the sea"
ACTORS = ("fixtureKuro", "fixtureYuki")
metrics = Counter()


def instrument(function, key):
    def measure(self, *args, **kwargs):
        start = perf_counter()
        result = function(self, *args, **kwargs)
        metrics[key + "_ms"] += 1000 * (perf_counter() - start)
        metrics[key] += 1
        metrics[key + "_items"] += len(result)
        return result
    return measure


class Meter(sqlite3.Connection):
    def execute(self, sql, *args):
        metrics["sql"] += 1
        start = perf_counter()
        result = super().execute(sql, *args)
        if "bm25(" in sql:
            metrics["fts_execute_ms"] += 1000 * (perf_counter() - start)
            metrics["fts"] += 1
        if "SELECT term,count(*)" in sql:
            metrics["vectors"] += 1
        return result


class MeasuredAgent(BasicMemoryAgent):
    async def _recall_for_turn(self, query):
        start = perf_counter()
        self.prompt = await super()._recall_for_turn(query)
        metrics["recall_ms"] = 1000 * (perf_counter() - start)
        return self.prompt


async def fixture_completion(*args, **kwargs):
    yield "OK."


def seed():
    _, shared, project = manager.memory_namespaces(ACTORS[0], "coast")
    for namespace, level, owner in [*((a, "character", a) for a in ACTORS),
                                   (shared, "global_user", "local-user"), (project, "project", "coast")]:
        store = manager._load_store(namespace)
        for i in range(12):
            store["entries"].append(dict(id=f"{owner}{i:02}", content=f"{QUERY} {owner} {i}",
                                         source="manual", status="active", enabled=True,
                                         scope_level=level, scope_id=owner, created_at="2026-01-01T00:00:00Z"))
        manager._save_store(namespace, store)
    for actor in ACTORS:
        path = Path(history._get_safe_history_path(actor, "past"))
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [dict(role="metadata", title="coast")]
        for i in range(6):
            turn = dict(turn_id=f"old{i}", timestamp="2026-01-01T00:00:00Z")
            rows.append(dict(role="human", content=f"{QUERY} {actor} shore {i}", completion="received", **turn))
            rows.append(dict(role="ai", content=f"visit {actor} shore {i}", completion="complete", **turn))
        path.write_text(json.dumps(rows), encoding="utf-8")


async def sample(index):
    metrics.clear()
    actor = ACTORS[index % 2]
    agent = MeasuredAgent(SimpleNamespace(chat_completion=fixture_completion), "fixture",
                          SimpleNamespace(extract_emotion=lambda _: []), segment_method="regex")
    agent._memory_conf_uid, agent._memory_history_uid = actor, "current"
    request = BatchInput([TextData(TextSource.INPUT, QUERY)],
                         metadata=dict(memory_project_id="coast", memory_turn_id=f"new{index}"))
    start = perf_counter()
    async for event in agent.chat(request):
        if isinstance(event, SentenceOutput) and event.display_text.text and "first_ms" not in metrics:
            metrics["first_ms"] = 1000 * (perf_counter() - start)
    assert metrics["first_ms"] and "shore" in agent.prompt and "id=" in agent.prompt
    assert ACTORS[1 - index % 2] not in agent.prompt
    return dict(metrics, actor=actor, digest=sha256(agent.prompt.encode()).hexdigest())


async def run():
    seed()
    with (patch.object(LocalEncoder, "encode", instrument(LocalEncoder.encode, "encode")),
          patch.object(LocalRelevance, "score", instrument(LocalRelevance.score, "rerank")),
          patch.object(type(manager._MEMORY_INDEX), "lookup", instrument(type(manager._MEMORY_INDEX).lookup, "lookup")),
          patch("sqlite3.connect", new=partial(sqlite3.connect, factory=Meter)),
          patch("open_llm_vtuber.personal_experience.context", return_value="")):
        rows = [await sample(i) for i in range(22)]
    warm = rows[2:]
    for actor in ACTORS:
        assert len({row["digest"] for row in rows if row["actor"] == actor}) == 1
    summary = {}
    for key in warm[0]:
        if isinstance(warm[0][key], str):
            continue
        values = sorted(r[key] for r in warm)
        summary[key] = [round(v, 3) for v in (statistics.median(values), values[18], values[-1])]
    report = dict(cpu=platform.processor(), python=platform.python_version(), os=platform.platform(),
                  environment_threads={k: os.getenv(k) for k in ("KURO_MEMORY_ENCODER_THREADS",
                                                                  "KURO_MEMORY_RERANKER_THREADS")},
                  encoder=local_encoder.status(), ranker=local_reranker.status(), rows=rows,
                  warm_p50_p95_max=summary)
    (Path(os.environ["PROJECT_TEST_TEMP"]) / "recall.json").write_text(json.dumps(report, indent=2))
    print(summary, [r["digest"] for r in rows[:2]])


def compare(out):
    """Import only the four old modules in a fresh process. Leave other WIP in place."""
    script = Path(__file__).resolve()
    base = out / "baseline"
    for name in ("character_memory_sql_index.py", "memory_semantics.py", "memory_rerank.py",
                 "agent/agents/basic_memory_agent.py"):
        target = base / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as file:
            file.write(subprocess.check_output(
                ["git", "show", "2bc45e5:Open-LLM-VTuber/src/open_llm_vtuber/" + name], cwd=script.parents[2]))
    bootstrap = """
import runpy, sys
import open_llm_vtuber as vt
import open_llm_vtuber.agent.agents as agents
if sys.argv[2]:
    vt.__path__.insert(0, sys.argv[2])
    agents.__path__.insert(0, sys.argv[2] + '/agent/agents')
runpy.run_path(sys.argv[1], run_name='__main__')
"""
    samples = {"before": [], "after": []}
    digests = None
    for name in ("before1", "after1", "after2", "before2"):
        group = name[:-1]
        subprocess.run([sys.executable, "-B", "-c", bootstrap, str(script),
                        str(base) if group == "before" else ""], check=True)
        target = out / (name + ".json")
        (out / "recall.json").rename(target)
        rows = json.loads(target.read_text())["rows"]
        observed = [(row["actor"], row["digest"]) for row in rows]
        if digests is not None and observed != digests:
            raise ValueError("prompt mismatch")
        digests = observed
        samples[group].extend(rows[2:])
    report = {}
    for group, rows in samples.items():
        report[group] = {}
        for key, value in rows[0].items():
            if isinstance(value, (float, int)):
                values = sorted(row[key] for row in rows)
                report[group][key] = dict(p50=statistics.median(values), p95=values[37], maximum=values[-1])
    (out / "comparison.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    logger.remove()
    out = Path(os.environ["PROJECT_TEST_TEMP"]).resolve(strict=True)
    if out.parent != Path(__file__).resolve().parents[2] / "temp":
        raise RuntimeError("ProjectTestTemp required")
    if "--compare" in sys.argv:
        compare(out)
        sys.exit(0)
    root = Path(tempfile.mkdtemp(dir=out))
    os.chdir(root)
    os.environ["KURO_MEMORY_ROOT"] = str(root / "memories")
    for key, value in PROFILES.items():
        os.environ[key] = str(Path(__file__).resolve().parents[1] / "models/retrieval" / value)
    asyncio.run(run())
