"""Recompute exact-match results and verify observed wire selections."""
import argparse
import json
from pathlib import Path
import statistics

root = Path(__file__).parent


def load(name):
    return json.loads((root/name).read_text(encoding="utf8"))


def metrics(rows):
    requests = [r for item in rows for r in item["requests"]]
    durations = [r["eval_ns"] for r in requests if r.get("eval_ns")]
    tokens = [r["output_tokens"] for r in requests if r["output_tokens"] is not None]
    complete_counts = len(durations) == len(tokens) == len(requests)
    return dict(n=len(rows), requests=len(requests), correct=sum(x["correct"] for x in rows),
                complete=sum(x["status"]=="completed" for x in rows),
                output_tokens=sum(tokens) if complete_counts else None,
                elapsed_s=round(sum(r["elapsed_ms"] for r in rows)/1000,3),
                median_s=round(statistics.median(r["elapsed_ms"] for r in rows)/1000,3),
                peak_mib=max(r["gpu_used_mib"] for r in rows) if all(r.get("gpu_used_mib") is not None for r in rows) else None,
                eval_tps=round(sum(tokens)*1e9/sum(durations),2) if complete_counts else None)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--matrix", type=Path, default=root/"final.json")
    parser.add_argument("--modes", type=Path, default=root/"modes.json", help="single complete off/on run")
    args = parser.parse_args()
    run = load(args.matrix.resolve())
    assert run["cancel"]["status"] == "cancelled"
    cases = {"daily","zh","ja","knowledge","memory","tool","analysis","engineering"}
    for level in ("low","medium","auto"):
        rows = [row for row in run["results"] if row["level"] == level]
        assert len(rows)==len(cases) and {row["case"] for row in rows}==cases
        for row in rows:
            assert len(row["wire"]) == len(row["requests"]) > 0
            for wire, request in zip(row["wire"],row["requests"]):
                assert wire["model"] == run["model"] == request["model"]
                assert wire["think"] == request["sent"] == request["mapped"]
                assert request["requested"] == level
                assert wire["http_status"] == 200
                expected = ("medium" if row["case"] == "analysis" else "low") if level == "auto" else level
                assert wire["think"] == expected
                assert request["effective"] is None
            if row["case"]=="tool":
                assert row["tools"] == ["synthetic_read_completed"]
                assert [r["status"] for r in row["requests"]] == ["tool_requested","completed"]
        print(level, metrics(rows))
    original = load(args.modes.resolve())
    assert original["corpus"] == run["corpus"]
    for level in ("off","on"):
        rows = original["results"]
        arm = [row for row in rows if row["level"]==level]
        assert len(arm) == 4 and {r["case"] for r in arm} == {"daily","tool","analysis","engineering"}
        for row in arm:
            assert len(row["wire"]) == len(row["requests"]) > 0
            for wire, request in zip(row["wire"],row["requests"]):
                assert wire["model"] == original["model"] == request["model"]
                assert wire["think"] is (level == "on") and wire["think"] is request["sent"]
                assert wire["http_status"] == 200 and request["requested"] == level
        print(level, metrics(arm))


if __name__ == "__main__":
    main()
