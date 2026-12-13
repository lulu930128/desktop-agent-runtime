"""Matched local retrieval replay against the historical public benchmark.

LoCoMo, Maharana et al. (2024), CC BY-NC 4.0. Only the pinned public text is
downloaded on explicit request. Use PYTHONHASHSEED=0. No production data or LLM.
"""
import argparse
import hashlib
import json
import os
import statistics
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PREVIOUS = Path(__file__).resolve().parents[1] / "kuro-long-term-companion-20261125"
WORK = ROOT / ".tmp" / "kuro-autonomy"
LLM = ROOT / "Open-LLM-VTuber"
sys.path[:0] = [str(PREVIOUS), str(LLM / "src"), str(LLM), str(ROOT)]
from locomo_replay import REV, URL, evaluate  # noqa: E402


def describe(rows):
    scored = [q for q in rows if q["scored"]]
    times = sorted(q["seconds"] for q in scored)
    def group(records):
        if not records:
            return {}
        return dict(
            count=len(records),
            recall=round(100 * statistics.mean(q["recall"] for q in records), 3),
            precision=round(100 * statistics.mean(q["precision"] for q in records), 3),
            complete=sum(q["recall"] == 1 for q in records),
            missing=sum(q["recall"] == 0 for q in records),
        )
    return dict(
        all=group(scored),
        multi=group([q for q in scored if q["category"] == 1]),
        p95_ms=round(1000 * times[int(0.95 * len(times))], 2),
        p50_ms=round(1000 * statistics.median(times), 2),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("label")
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--rerank", action="store_true")
    parser.add_argument("--arm", choices=("lexical", "hybrid", "vector"), default="hybrid")
    parser.add_argument("--split", choices=("dev", "test", "all"), default="all")
    args = parser.parse_args()
    if not args.label.replace("-", "").isalnum() or os.environ.get("PYTHONHASHSEED") != "0":
        parser.error("Specify an alphanumeric label and PYTHONHASHSEED=0")
    previous = json.loads((PREVIOUS / "PublicFinal.json").read_bytes())
    cache = WORK / "locomo10.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    if cache.exists():
        data = cache.read_bytes()
    elif args.download:
        with urllib.request.urlopen(URL, timeout=60) as stream:
            data = stream.read()
    else:
        parser.error("Use --download to cache the pinned public benchmark first")
    if REV != previous["revision"] or hashlib.sha256(data).hexdigest() != previous["corpus_sha256"]:
        raise ValueError("Public corpus revision mismatch")
    if not cache.exists():
        cache.write_bytes(data)
    samples = json.loads(data)
    if args.split != "all":
        samples = samples[:3] if args.split == "dev" else samples[3:]
    output = WORK / f"bench-{args.label}.json"
    old_cwd = Path.cwd()
    with tempfile.TemporaryDirectory(dir=WORK) as directory:
        try:
            os.chdir(directory)
            os.environ.update(
                KURO_MEMORY_ROOT=str(Path(directory) / "memory"),
                KURO_MEMORY_ENCODER_DIR=str(LLM / "cache/companion-e8f8c211") if args.arm != "lexical" else "",
                KURO_MEMORY_ENCODER_THREADS="1",
                KURO_MEMORY_RERANKER_DIR=str(LLM / "cache/recall-1427fd65") if args.rerank else "",
            )
            from open_llm_vtuber.memory_semantics import local_encoder
            from open_llm_vtuber.conversation_history_index import ConversationHistoryIndex
            from open_llm_vtuber.memory_rerank import local_reranker
            ranker = local_reranker()
            if bool(ranker) != args.rerank:
                raise RuntimeError("Requested relevance profile unavailable")
            encoder = local_encoder()
            if (encoder is None) != (args.arm == "lexical"):
                raise RuntimeError("Requested retrieval profile unavailable")
            if args.arm == "vector":
                original = ConversationHistoryIndex.__init__
                def vector_init(self, *a, **kw):
                    original(self, *a, **kw)
                    self.retrieval_mode = "vector"
                ConversationHistoryIndex.__init__ = vector_init
            start = time.perf_counter()
            rows = []
            for sample in samples:
                rows.extend(evaluate([sample]))
                print("Evaluated", sample["sample_id"], len(rows), flush=True)
            summary = dict(
                revision=REV, corpus_sha256=previous["corpus_sha256"], license=previous["license"],
                arm=args.arm, encoder=encoder.revision if encoder else None, split=args.split,
                seconds=round(time.perf_counter() - start, 3), metrics=describe(rows),
                reranker=ranker.revision if ranker else None,
            )
            output.write_text(json.dumps({**summary, "rows": rows}, separators=(",", ":")), encoding="utf8")
            print(json.dumps(summary))
        finally:
            os.chdir(old_cwd)


if __name__ == "__main__":
    main()
