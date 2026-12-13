"""Exercise real History writers and timeline reads with isolated synthetic text."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "Open-LLM-VTuber/src")]


def message(i):
    return dict(role=("human" if not i % 2 else "ai"), turn_id=f"turn{i // 2:08}",
                completion="complete", project_id="probe",
                content=f"{i:08} 我在檢查長對話的保存與來源。這是一段示範用內容，與私人紀錄無關。")


def run(path, full):
    os.environ["KURO_MEMORY_ROOT"] = str(path / "memory")
    os.chdir(path)
    from loguru import logger
    logger.remove()
    from open_llm_vtuber import chat_history_manager as h
    from open_llm_vtuber.conversation_history_index import _CONVERSATION_HISTORY_INDEX
    assert _CONVERSATION_HISTORY_INDEX.db_path().resolve().is_relative_to(path)
    actor = "bench"
    from open_llm_vtuber import history_transcript as transcript
    apply = transcript._apply
    def measure(stream, header, offset, addition):
        apply(stream, header, offset, addition)
        logical.append((len(header)+len(addition),transcript.journal(Path(stream.name)).stat().st_size))
    transcript._apply = measure
    for size in ((100000,) if "--100k" in sys.argv else (100, 1000, 10000)):
        logical = []
        uid = h.create_new_history(actor)
        target = Path(h._get_safe_history_path(actor,uid))
        # Also time a matched tail to avoid 10k quadratic rewrites on the pre-change owner.
        seed = 0 if full or size <= 1000 else size - 100
        if seed:
            rows = json.loads(target.read_bytes())
            rows.extend({**message(i), "timestamp":h._now_iso()} for i in range(seed))
            rows[0]["message_count"] = seed
            h._write_history(target, rows)
        times, output = [], []
        begin = time.perf_counter()
        for i in range(seed, size):
            t = time.perf_counter()
            h.store_message(actor, uid, **message(i))
            times.append((time.perf_counter() - t)*1000)
            output.append(target.stat().st_size)
        duration = time.perf_counter()-begin
        tail = sorted(times[-100:])
        reads = []
        for _ in range(20):
            t = time.perf_counter()
            timeline = h.get_history_timeline(actor,uid,strict=True)
            reads.append((time.perf_counter() - t)*1000)
        rows = h.get_history(actor,uid,strict=True)
        assert [r["content"] for r in rows if r["role"] in {"human","ai"}] == [message(i)["content"] for i in range(size)]
        assert timeline[-1]["content"] == message(size-1)["content"]
        transcript.forget(target)
        t = time.perf_counter()
        assert timeline == h.get_history_timeline(actor,uid,strict=True)
        cold = (time.perf_counter()-t)*1000
        assert len(rows) == h.get_metadata(actor,uid)["message_count"] == size
        print(json.dumps(dict(n=size, seeded=seed, seconds=round(duration,3),
            appends=len(logical), tail100TranscriptBytes=sum(row[0] for row in logical[-100:]),
            tail100IntentBytes=sum(row[1] for row in logical[-100:]), coldMs=round(cold,3),
            tail100MedianMs=round(median(tail),3), tail100P95Ms=round(tail[94],3),
            timelineP95Ms=round(sorted(reads)[18],3),
            jsonSize=output[-1], sumObservedJsonSizes=sum(output))), flush=True)


if __name__ == "__main__":
    old = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="kuro-history-") as temp:
        try:
            run(Path(temp), "--all" in sys.argv)
        finally:
            os.chdir(old)
