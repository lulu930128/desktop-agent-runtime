"""Real Memory Core in a disposable root. No official token, port, ledger or cloud."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, timedelta
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from uuid import UUID, uuid4

from live_memory import K, Y, desktop_owner

ROOT = Path(__file__).resolve().parents[3]
LLM = ROOT / "Open-LLM-VTuber"
sys.path[:0] = [str(ROOT), str(LLM), str(LLM / "src")]
PROJECT = "casual-chat"
QUESTION = "我上次參加杉野木工營是哪天？最早跟誰說的？"
FIRST = "2026年3月4日我參加杉野木工營，學會做收納盒。"
CORRECTED = "2026年3月6日我參加杉野木工營，學會做收納盒。"


def distractions(count):
    for i in range(count):
        day = date(2026, 5, 1) + timedelta(days=i)
        yield f"{day.year}年{day.month}月{day.day}日我完成了水彩課第{i+1}張練習畫。"


def submit_all(texts, project=PROJECT):
    from open_llm_vtuber import personal_experience as xp
    from open_llm_vtuber import chat_history_manager as history
    name = history.create_new_history(K)
    turns = []
    for text in texts:
        turn = uuid4().hex
        turns.append(turn)
        history.store_message(K, name, "human", text, turn_id=turn, completion="received",
                              project_id=project, capture_live_source=True)
    results = xp.resume(K)
    if Counter(results) != {"committed": len(turns)}:
        raise AssertionError(dict(Counter(results)))
    folder = xp.pending_dir(K).parent.parent / ".formation-receipts"
    return [json.loads((folder / f"{UUID(t)}.json").read_bytes()) for t in turns]


def run(owner, options):
    from open_llm_vtuber import personal_experience as xp

    def check(key, question, expected=None, references=None):
        start = time.perf_counter()
        context = xp.context(Y, PROJECT, question, references=references)
        elapsed = round((time.perf_counter() - start) * 1000, 3)
        timeline = json.loads(context.split("\n", 1)[1])["timeline"] if context else {"items": []}
        rows = timeline["items"]
        hits = [r for r in rows if r["record_id"] == record]
        when = hits[0]["event_local_date"] if hits else None
        assert all(r.get("applicable") is True for r in rows)
        if hits:
            assert hits[0]["sources"][0]["received_by_agent"] == K
        info = dict(case=key, milliseconds=elapsed, chars=len(context), prompt_rows=len(rows),
                    total=timeline.get("total"), omitted=timeline.get("omitted_from_prompt"),
                    matches=len(hits), date=when, version=hits[0]["version"] if hits else None)
        print(json.dumps(info), flush=True)
        if not options.baseline and expected is not None:
            assert when == expected
        return info

    then = time.perf_counter()
    original, = submit_all([FIRST])
    record = original["outputs"][0]["record_id"]
    others = submit_all(distractions(options.count))
    print(json.dumps(dict(committed=len(others)+1, seconds=round(time.perf_counter()-then, 2))), flush=True)
    for key, text in [
        ("joint", "你們上次共同研究多語長期對話記憶時，哪些論文只有你引用？"),
        ("authored", "回顧上次你寫的研究彙整。"),
        ("cited", "你之前提過的那篇論文有哪些適用限制？"),
        ("team_ja", "前回の共同研究で二人が引用した論文は？"),
        ("team_en", "Which papers did your team cite last time?"),
    ]:
        result = check(key, text)
        if not options.baseline:
            assert result["chars"] == 0
    check("natural", QUESTION, "2026-03-04")
    check("mixed", "對照你們的共同研究，我上次參加杉野木工營是哪天？", "2026-03-04")
    check("explicit", "我上次關於「杉野木工營」的經歷是什麼？", "2026-03-04")
    broad = check("overview", "回顧我今年的成長和進展。", "2026-03-04")
    assert broad["total"] == options.count + 1 and broad["omitted"] == broad["total"] - broad["prompt_rows"]
    check("follow_up", "剛才那筆是哪一天？", "2026-03-04", [record])
    if not options.baseline:
        assert not check("work_pointer", "回顧剛才你們上次的共同研究。", references=[record])["chars"]
        assert not check("future_reference", "截至2026年3月3日，剛才那筆呢？", references=[record])["matches"]
        assert not check("invalid_date", "截至2026年2月29日，回顧我之前的經歷。")["chars"]
        result = check("through", "截至2026年4月11日，回顧我之前的經歷。", "2026-03-04")
        assert result["total"] == 1
    edited, = submit_all([f"更正 record:{record}@1：{CORRECTED}"])
    check("corrected", QUESTION, "2026-03-06")
    check("follow_up_corrected", "上一則記錄改了嗎？", "2026-03-06", [record])
    for receipt in (edited, original):
        assert owner.delete("experiences/sources/" + receipt["source_event_id"]).status_code == 204
    assert not check("excluded", QUESTION)["matches"]
    assert not check("follow_up_excluded", "剛才的記錄還在嗎？", references=[record])["matches"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=103)
    parser.add_argument("--baseline", action="store_true")
    options = parser.parse_args()
    from loguru import logger
    logger.remove()
    previous = Path.cwd()
    with tempfile.TemporaryDirectory() as scratch:
        try:
            os.chdir(scratch)
            for key in list(os.environ):
                if key.startswith("KURO_"):
                    os.environ.pop(key)
            os.environ["KURO_MEMORY_ROOT"] = str(Path.cwd() / "memory")
            with desktop_owner(Path.cwd(), PROJECT) as (_, admin):
                run(admin, options)
        finally:
            os.chdir(previous)
