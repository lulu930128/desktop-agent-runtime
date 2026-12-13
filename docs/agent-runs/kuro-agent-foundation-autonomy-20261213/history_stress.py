"""Crash the disposable writer, never an existing Kuro process or transcript."""
import json
import os
from pathlib import Path
from statistics import quantiles
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "Open-LLM-VTuber/src"))
from loguru import logger
from open_llm_vtuber import chat_history_manager as history
from open_llm_vtuber import history_transcript as transcript

logger.remove()


def store(actor, uid, key):
    return history.store_message(actor, uid, "human", f"synthetic 🐾 {key}", turn_id=key,
                                 project_id="stress", completion="received")


def child(action, actor, uid, key, run):
    # Cannot be directed at actual histories by passing an arbitrary cwd.
    assert Path.cwd().parent == Path(tempfile.gettempdir()).resolve()
    assert Path.cwd().name.startswith("append-test-") and Path("run").read_text() == run
    if action in {"rename_begin","rename_commit","delete_begin","delete_commit"}:
        from open_llm_vtuber import history_lifecycle as lifecycle
        if action.endswith("_begin"):
            def stop_after_event(source, target):
                rename(source, target)
                os._exit(73)
            rename = os.rename
            os.rename = stop_after_event
        else:
            lifecycle._settle = lambda *_: os._exit(73)
        if action.startswith("delete"):
            history.delete_history(actor, uid)
        else:
            history.rename_history_file(actor, uid, key)
        raise AssertionError("paired operation never began")
    if action == "many":
        latencies = []
        while not Path("start").exists():
            time.sleep(.003)
        for i in range(40):
            before = time.perf_counter()
            store(actor, uid, key + str(i))
            latencies.append(time.perf_counter() - before)
        Path(key).write_text(json.dumps(latencies))
        return
    def exit_during_write(stream, header, offset, addition):
        if action == "intent":
            os._exit(72)
        stream.seek(offset)
        if action == "tail":
            # Stop in the middle of an actual multi-byte codepoint.
            stream.write(addition[:addition.index("🐾".encode())+1])
        else:
            stream.write(addition)
            stream.seek(0)
            stream.write(header[:227] if action == "header" else header)
        stream.flush()
        os.fsync(stream.fileno())
        os._exit(72)
    transcript._apply = exit_during_write
    store(actor, uid, key)
    raise AssertionError("failed to inject exit")


def run():
    from uuid import uuid4
    run_id = uuid4().hex
    Path("run").write_text(run_id)
    os.environ["KURO_MEMORY_ROOT"] = str(Path("memory").absolute())
    os.environ["KURO_MEMORY_ENCODER_DIR"] = ""

    def start(action, actor, uid, key):
        return subprocess.Popen([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()),
                                 action, actor, uid, key, run_id])

    uid = history.create_new_history("a")
    path = Path(history._get_safe_history_path("a", uid))
    store("a", uid, "first")
    expected = ["first"]
    for action in ["intent", "tail", "header", "synced"]:
        process = start(action, "a", uid, action)
        assert process.wait(30) == 72 and transcript.journal(path).exists()
        actual = history.get_history("a", uid, strict=True)
        receipt = store("a", uid, action)
        assert receipt["previous_turn_id"] == expected[-1]
        expected.append(action)
        assert expected == [r["turn_id"] for r in actual]
        assert json.loads(path.read_bytes())[1:] == actual
        assert not transcript.journal(path).exists()
    from open_llm_vtuber.chat_event_manager import read_history_events, store_history_event
    from open_llm_vtuber import history_lifecycle as lifecycle
    for action in ["rename_begin","rename_commit","delete_begin","delete_commit"]:
        src = history.create_new_history("c")
        store("c", src, "paired")
        file = Path(history._get_safe_history_path("c", src))
        assert store_history_event(conf_uid="c", history_uid=src, event_type="tool_call", title=action)
        assert start(action, "c", src, "target"+action).wait(30) == 73
        assert (file.parent / lifecycle.PENDING).exists()
        histories = history.get_history_list("c", strict=True)
        assert not (file.parent / lifecycle.PENDING).exists()
        assert not (file.parent / ".history-pair.staged").exists()
        if action == "delete_commit":
            assert not file.exists() and not read_history_events("c",src)
            continue
        destination = "target"+action if action=="rename_commit" else src
        assert destination in {h["uid"] for h in histories}
        event, = read_history_events("c", destination, strict=True)
        assert event["title"] == action
        assert history.get_history("c", destination, strict=True)[0]["turn_id"]=="paired"
    second = history.create_new_history("b")
    store("b", second, "first")
    jobs = [("a", uid, "left"), ("a", uid, "right"), ("a", uid, "peer"), ("b", second, "other")]
    workers = [start("many", *job) for job in jobs]
    t = time.perf_counter()
    Path("start").touch()
    views = 0
    previous = expected[:]
    while any(p.poll() is None for p in workers):
        assert time.perf_counter() - t < 120
        seq = [r["turn_id"] for r in history.get_history("a", uid, strict=True)]
        assert previous == seq[:len(previous)]
        previous = seq
        views += 1
        time.sleep(.005)
    assert all(p.wait() == 0 for p in workers)
    elapsed = round(time.perf_counter()-t, 3)
    for actor, thread, initial in [("a", uid, expected), ("b", second, ["first"])]:
        actual = history.get_history(actor, thread, strict=True)
        keys = [r["turn_id"] for r in actual]
        expected_set = set(initial)
        for name, _, key in jobs:
            if name == actor:
                expected_set.update(key + str(i) for i in range(40))
        assert len(keys) == len(set(keys)) == len(expected_set) and set(keys) == expected_set
        assert history.get_metadata(actor, thread)["message_count"] == len(keys)
    timing = {}
    for _, _, key in jobs:
        times = json.loads(Path(key).read_bytes())
        timing[key] = [round(1000 * x, 2) for x in (quantiles(times, n=20)[18], max(times))]
    print(json.dumps(dict(crashes=4, pairCrashes=4, writers=len(workers), writes=160, observed=views,
                          elapsed=elapsed, p95MaxMs=timing, ok=True)), flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        child(*sys.argv[1:])
    else:
        old = Path.cwd()
        with tempfile.TemporaryDirectory(prefix="append-test-") as temp:
            try:
                os.chdir(temp)
                run()
            finally:
                os.chdir(old)
