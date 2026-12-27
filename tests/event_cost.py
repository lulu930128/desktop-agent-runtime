"""Identical synthetic payloads. Run only via ProjectTestTemp."""
import ctypes, os, sys, time, json, hashlib, tracemalloc, subprocess
from pathlib import Path
from contextlib import contextmanager
from types import ModuleType
from unittest.mock import patch
from uuid import UUID
from open_llm_vtuber import chat_event_manager as new, chat_history_manager as histories

import argparse
import platform
from collections import defaultdict
from contextlib import ExitStack
from loguru import logger

ROOT = "Open-LLM-VTuber/src/open_llm_vtuber/"
CLOCK = time.perf_counter


def frozen(revision, name):
    source = subprocess.check_output(["git", "show", f"{revision}:{ROOT}{name}.py"])
    module = ModuleType("open_llm_vtuber." + name + "_" + revision)
    module.__package__ = "open_llm_vtuber"
    exec(compile(source, f"{revision}:{name}", "exec"), module.__dict__)
    return module


def disk(key):
    # Includes all other activity on this drive. Never attribute this to a process.
    if not key:
        return None
    return int(subprocess.check_output(["py", "-3.12", "-B", "-c",
        "import sys,psutil;print(psutil.disk_io_counters(perdisk=True)[sys.argv[1]].write_bytes)", key]))


def distribution(values):
    samples = sorted(v * 1000 for v in values)
    return dict(n=len(samples), **{f"p{p}": round(samples[(len(samples)*p-1)//100], 4)
                                  for p in (50, 95, 99)}, max=round(max(samples), 4))


def report(**values):
    print(json.dumps(values, sort_keys=True), flush=True)


def written():
    data=(ctypes.c_ulonglong*6)()
    assert ctypes.windll.kernel32.GetProcessIoCounters(ctypes.c_void_p(-1),ctypes.byref(data))
    return data[4]


def measure(label, module, drive, repeat, count=1000, seed=None):
    uid = histories.create_new_history("actor")
    path = Path(module._event_path("actor", uid))
    if seed:
        import shutil
        shutil.copyfile(seed, path)
    start_id = 0 if not seed else int(seed.stem)
    timer = defaultdict(list)
    owner = module if hasattr(module, "store_lock") else module.lifecycle
    original = owner.store_lock

    @contextmanager
    def timed(*args, **kwargs):
        start = CLOCK()
        with original(*args, **kwargs):
            timer["wait"].append(CLOCK() - start)
            yield

    def observe(stack, target, attr, stage):
        call = getattr(target, attr)
        def wrapper(*args, **kwargs):
            start = CLOCK()
            result = call(*args, **kwargs)
            name = stage(*args) if callable(stage) else stage
            if name:
                timer[name].append(CLOCK() - start)
            return result
        stack.enter_context(patch.object(target, attr, wrapper))

    disk_before = disk(drive)
    with ExitStack() as stack:
        stack.enter_context(patch.object(module, "_now_iso", lambda: "2026-01-01T00:00:00+00:00"))
        stack.enter_context(patch.object(module.uuid, "uuid4", side_effect=[
            UUID(int=i+1) for i in range(start_id, start_id+count)]))
        stack.enter_context(patch.object(owner, "store_lock", timed))
        sync = iter((["intentSync", "eventSync"] if hasattr(module, "event_append") else ["rewriteSync"]) * count)
        observe(stack, os, "fsync", lambda fd: next(sync))
        observe(stack, os, "replace", "replace")
        observe(stack, Path, "unlink", lambda p: "unlink" if p.suffix == ".pending" else None)
        observe(stack, Path, "open", lambda p, *args: "open" if p.suffix in (".pending", ".jsonl") else None)
        observe(stack, os, "open", lambda p, flags, *args: "appendOpen"
                if flags & os.O_APPEND and str(p).endswith(".events.jsonl") else None)
        observe(stack, json, "dumps", lambda obj: "serializeIntent" if isinstance(obj, dict) and "offset" in obj else None)
        if hasattr(module, "event_append"):
            observe(stack, module.event_append, "lines", "readTail")
        tracemalloc.start()
        before = written()
        for i in range(start_id, start_id+count):
            start = CLOCK()
            assert module.store_history_event(conf_uid="actor", history_uid=uid, event_type="tool_call",
                                             detail=str(i)+"x"*1024)
            timer["write"].append(CLOCK()-start)
        total = written()-before
        peak = tracemalloc.get_traced_memory()[1]
        observe(stack, json, "loads", "decode")
        for _ in range(21):
            start = CLOCK()
            tail = module.read_history_events("actor", uid, limit=80, strict=True)
            timer["last80"].append(CLOCK()-start)
            assert [r["id"] for r in tail] == [UUID(int=i+1).hex for i in range(start_id+count-80,start_id+count)]
        tracemalloc.stop()
        physical = disk(drive)
    digest = hashlib.sha256()
    digest.update(b"[")
    with path.open("rb") as stream:
        for i, raw in enumerate(stream):
            row = json.loads(raw)
            assert row["id"] == UUID(int=i+1).hex
            if i:
                digest.update(b", ")
            digest.update(json.dumps(row).encode())
    assert i+1 == start_id+count
    digest.update(b"]")
    report(label=label, repeat=repeat, seeded=start_id, writes=count, processBytes=total,
           diskBytes=None if physical is None else physical-disk_before, peak=peak,
           digest=digest.hexdigest(), firstTailMs=timer["last80"][0]*1000,
           firstWriteMs=timer["write"][0]*1000, warmWriteMs=distribution(timer["write"][1:]),
           ms={name: distribution(values) for name,values in timer.items()})
    return digest.digest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--drive", help="psutil PhysicalDrive key of the test root")
    parser.add_argument("--large", action="store_true", help="also append to seeded 10k and 100k histories")
    options = parser.parse_args()
    old = frozen("1463073", "chat_event_manager")
    base = frozen("2bc45e5", "chat_event_manager")
    base.event_append = frozen("2bc45e5", "event_append")
    versions = [("1463073", old), ("2bc45e5", base), ("candidate", new)]
    os.chdir(os.environ["PROJECT_TEST_TEMP"])
    os.environ["KURO_MEMORY_ROOT"] = str(Path.cwd()/"memory")
    logger.disable("open_llm_vtuber")
    report(python=sys.version, cpu=platform.processor(), platform=platform.platform(), drive=options.drive,
           priorReceiptMs=dict(p95=[19.1468,31.0184], last80=[7.8138,9.4194]))
    for repeat in range(options.rounds):
        assert len({measure(label, module, options.drive, repeat) for label,module in versions}) == 1
        versions = versions[1:] + versions[:1]
    if options.large:
        for n in (10000, 100000):
            seed = Path(f"{n}.jsonl")
            with seed.open("wb") as out:
                for i in range(n):
                    out.write((json.dumps(dict(id=UUID(int=i+1).hex, type="tool_call", detail="x"*1024))+"\n").encode())
            assert len({measure(label, module, options.drive, 0, 20, seed) for label,module in versions}) == 1


if __name__ == "__main__":
    main()
