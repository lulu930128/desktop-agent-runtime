"""Windows, via ProjectTestTemp. Real baseline source, no private history or actor memory."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time
from types import ModuleType
from unittest.mock import patch

from open_llm_vtuber import chat_history_manager as history
from open_llm_vtuber import conversation_history_index as index


def baseline(name):
    path = "Open-LLM-VTuber/src/open_llm_vtuber/" + name + ".py"
    module = ModuleType("open_llm_vtuber." + name)
    module.__package__ = "open_llm_vtuber"
    exec(compile(subprocess.check_output(["git", "show", "2bc45e5:" + path]), path, "exec"), module.__dict__)
    return module


def read_bytes():
    data = (ctypes.c_ulonglong * 6)()
    assert ctypes.windll.kernel32.GetProcessIoCounters(ctypes.c_void_p(-1), ctypes.byref(data))
    return data[3]


def fixture(n):
    directory = Path("chat_history/synthetic")
    directory.mkdir(parents=True)
    path = directory / "test.json"
    rows = [{"role": "metadata"}]
    events = []
    for i in range(n):
        token = (" Straße＋日文 🪷\u2028" if i % 13 == 0 else " 非空內容") + " %_\n" + str(i)
        stamp = {} if i % 11 == 0 else dict(timestamp=f"2026-12-{1+i%27:02d}T00:00:00Z")
        if i % 5 == 0:
            events.append(json.dumps(dict(type="tool_call", summary=token, detail="hidden", **stamp),
                                     ensure_ascii=False))
        else:
            rows.append(dict(role="human" if i % 2 == 0 else "ai", content=token, **stamp))
    path.write_bytes(json.dumps(rows, ensure_ascii=False).encode())
    events_path = path.with_suffix(".events.jsonl")
    events_path.write_bytes(("\n".join(events) + "\n").encode())
    return path.stat().st_size + events_path.stat().st_size


def sample(module, page, query):
    loads = json.loads
    decoded = 0
    def count(raw, *args, **kwargs):
        nonlocal decoded
        result = loads(raw, *args, **kwargs)
        decoded += len(result) if isinstance(result, list) and result and isinstance(result[0], dict) else 1
        return result

    with patch.object(json, "loads", count):
        before = read_bytes()
        start = time.perf_counter()
        result = module.get_history_page("synthetic", "test", page=page, revision="", query=query)
        latency = round((time.perf_counter()-start)*1000, 3)
        amount = read_bytes() - before
    return result, dict(ms=latency, readBytes=amount, jsonRows=decoded)


def benchmark(old, old_events, n):
    base = Path(os.environ["PROJECT_TEST_TEMP"]) / str(n)
    base.mkdir()
    os.chdir(base)
    source_bytes = fixture(n)
    db = base / "memories" / "index.sqlite3"
    projection = index.ConversationHistoryIndex(db)
    samples = []
    ordered = hashlib.sha256()
    cases = [("cold", 0, ""), ("first", 0, ""), ("oldest", -1, ""), ("middle", n//240, ""),
             ("substring", 1, "  STRASSE＋日 "), ("short", 0, "內"), ("literal", -1, "%_"),
             ("missing", 0, "中"),
             ("first", 0, " "), ("middle", n//240, ""), ("oldest", -1, "")]
    with patch.object(index, "_CONVERSATION_HISTORY_INDEX", projection):
        for i, (case, page, query) in enumerate(cases):
            sample_pair = {"case": case}
            results = []
            for tag in (("baseline", "candidate") if i % 2 == 0 else ("candidate", "baseline")):
                if tag == "baseline":
                    with patch.dict(sys.modules, {"open_llm_vtuber.chat_event_manager":old_events}):
                        result, stats = sample(old, page, query)
                else:
                    result, stats = sample(history, page, query)
                results.append(result)
                sample_pair[tag] = stats
            assert results[0] == results[1], (case, n)
            ordered.update(json.dumps({k:v for k,v in result.items() if k != "revision"},
                                      sort_keys=True).encode())
            samples.append(sample_pair)
    warm = [r for r in samples if r["case"] in {"first", "middle", "oldest"}]
    assert all(r["candidate"]["jsonRows"] <= 120 for r in samples[1:])
    assert all(r["baseline"]["jsonRows"] == n + 1 for r in samples)
    summary = {tag: {field: statistics.median(r[tag][field] for r in warm)
                     for field in ("ms", "readBytes", "jsonRows")} for tag in ("baseline", "candidate")}
    output = dict(rows=n, sourceBytes=source_bytes, indexBytes=db.stat().st_size, cases=samples,
                  warmMedian=summary, digest=ordered.hexdigest(), python=sys.version, cpu=platform.processor())
    (base / "pages.json").write_text(json.dumps(output, indent=2), encoding="utf8")
    print(n, source_bytes, db.stat().st_size, samples[0], summary, samples[4], ordered.hexdigest(), flush=True)


def paired_reader(actor, barrier, report):
    """One Windows process per actor. Each pair shares one previously absent file."""
    from contextlib import closing
    import sqlite3
    import traceback

    old = baseline("conversation_history_index")
    root = Path(os.environ["PROJECT_TEST_TEMP"])
    os.chdir(root)
    os.environ["KURO_MEMORY_ROOT"] = str(root / "memories")
    for i in range(30):
        for tag, module in ([("2bc45e5", old), ("candidate", index)][::1 if i % 2 else -1]):
            path = root / tag / str(i) / "conversation_history.sqlite3"
            owner = module.ConversationHistoryIndex(db_path=path)
            assert not path.exists()
            barrier.wait(timeout=60)
            try:
                with closing(owner._connect()) as db:
                    owner._ensure_schema(db)
                    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
                rows = owner.search(actor, "skylark", project_id=actor)
                assert [r.content for r in rows] == ["skylark " + actor]
                if tag == "candidate":
                    page = owner.read_page(actor, "past", 0, "", "")
                    assert page["total"] == 1 and page["rows"][0]["content"] == "skylark " + actor
                    assert owner.read_page(actor, "past", 0, page["revision"], "") == page
                state = "ok"
            except (sqlite3.OperationalError, OSError, AssertionError) as exc:
                frame = traceback.extract_tb(exc.__traceback__)[-1]
                state = frame.name + (".locked" if "locked" in str(exc) else ".error")
            report.put((tag, i, actor, state))


def wal_race():
    from collections import Counter
    import multiprocessing
    root = Path(os.environ["PROJECT_TEST_TEMP"])
    ctx = multiprocessing.get_context("spawn")
    barrier, report = ctx.Barrier(2), ctx.Queue()
    workers = []
    for actor in ("kuro", "yuki"):
        path = root / "chat_history" / actor / "past.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps([dict(role="human", content="skylark " + actor, project_id=actor)]),
                        encoding="utf8")
        workers.append(ctx.Process(target=paired_reader, args=(actor, barrier, report)))
    for worker in workers:
        worker.start()
    results = [report.get(timeout=60) for _ in range(120)]
    for worker in workers:
        worker.join(timeout=120)
        assert worker.exitcode == 0
    for tag in ("2bc45e5", "candidate"):
        sample = [(i, actor, state) for version, i, actor, state in results if version == tag]
        assert len({(i, actor) for i, actor, _ in sample}) == 60
        counts = Counter(state for _, _, state in sample)
        print(json.dumps(dict(label=tag, pairs=30, counts=counts, rows=sorted(sample))), flush=True)
        if tag == "candidate":
            assert counts["ok"] == 60


if __name__ == "__main__" and "--wal-race" in sys.argv:
    wal_race()
elif __name__ == "__main__":
    original = baseline("chat_history_manager")
    events = baseline("chat_event_manager")
    for size in (1000, 10000, 100000):
        benchmark(original, events, size)
