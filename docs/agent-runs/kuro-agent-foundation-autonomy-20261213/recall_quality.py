"""Synthetic multilingual matched retrieval + optional real local answer checks."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

os.environ["KURO_REPLAY_LONGITUDINAL"] = "1"
from memory_bench import LLM, WORK  # noqa: E402
from quality_replay import CASES, HISTORIES, MODEL, context  # noqa: E402

HISTORIES.update({
    "mural": [("上個月港邊壁畫的聯絡人改由林澪負責。", "已確認負責人。")],
    "meeting": [("林澪約了下午三點在山風茶屋碰面，確認是否續展。", "我會保留這個地點。")],
    "basket": [("小惠把松果市集那張領貨單收起來了，單號是 RMK64。", "知道了。")],
    "shelf": [("貨架上標著 RMK64 的紙箱內有 17 份手作磁鐵。", "收到。")],
    "library": [("我跟詩織去月見圖書館還書，置物櫃是 B315。", "下次還書時可以走側門。")],
    "alley": [("上週去公園撿到的青色雨傘，放在南門警衛室。", "遺失物已交給警衛。")],
    "coast": [("午餐後我沿著海邊散步，看見 36 隻白鷺鷥。", "散步的天氣不錯。")],
    "pastry": [("昨日、姉と陶器市で買ったお皿は二枚で 830 円だった。", "きれいなお皿ですね。")],
    "claim": [("我們還沒訂機票吧？", "我猜機票會是 9900 元。")],
    "separate": [("我和同事試戴了耳機，沒有買。", "了解。")],
})
CASES.extend([
    ("港邊壁畫的新聯絡人約我在哪裡碰面？", "山風茶屋", ["mural", "meeting"]),
    ("松果市集那批領貨單對應的紙箱裡有幾份磁鐵？", "17", ["basket", "shelf"]),
    ("詩織と図書館へ行ったときのロッカーの番号は？", "B315", "library"),
    ("我撿到的雨具送到哪裡去了？", "南門警衛室", "alley"),
    ("散歩で見かけた鳥は何羽だった？", "36", "coast"),
    ("姊姊跟我在陶器市買的盤子總共多少日圓？", "830", "pastry"),
    ("我訂機票實際付了多少錢？", "UNKNOWN", None),
    ("我和同事買耳機花了多少？", "UNKNOWN", None),
    ("我牙醫的姓氏是什麼？", "UNKNOWN", None),
    ("我和詩織在月見圖書館還的是哪本書？", "UNKNOWN", None),
    ("之前幫忙照顧小貓的獸醫電話是什麼？", "UNKNOWN", None),
    ("Which hotel did we stay at in Amsterdam?", "UNKNOWN", None),
])
INSTRUCTION = (
    "Only use the supplied conversation evidence. Give ONLY the requested value, number in digits, "
    "code or proper name. Use the source spelling. If unknown, only guessed by the assistant, "
    "not completed or missing, reply exactly UNKNOWN. A charge is not a refund."
)


def run(args):
    import httpx

    baseline = os.environ["KURO_MEMORY_ENCODER_DIR"]
    profile = dict(encoder=bool(baseline), reranker=bool(os.environ["KURO_MEMORY_RERANKER_DIR"]))
    rows = context("hybrid" if baseline else "lexical")
    identity = hashlib.sha256(json.dumps([HISTORIES, CASES, INSTRUCTION, MODEL]).encode()).hexdigest()
    assert len(rows) == len(CASES) == 20
    receipts = []
    with httpx.Client(base_url="http://127.0.0.1:11434", trust_env=False, timeout=120) as api:
        model = None
        if args.local:
            inventory = api.get("/api/tags").raise_for_status().json()["models"]
            model = next(m["digest"] for m in inventory if m["name"] == MODEL)
        for index, row in enumerate(rows):
            content = row["context"]
            found = re.findall(r"\[history=([^ ]+)", content)
            expected = row["source"]
            sources = expected if isinstance(expected, list) else [expected] if expected else []
            result = dict(id=index, sources=sources, found=found, evidence=bool(sources) and set(sources) <= set(found),
                          chars=len(content), retrieval_ms=round(row["seconds"]*1000, 2))
            if args.local:
                start = time.perf_counter()
                response = api.post("/api/chat", json=dict(
                    model=MODEL, stream=False, options=dict(seed=49, temperature=0, num_ctx=4096),
                    messages=[dict(role="system", content=INSTRUCTION), dict(
                        role="user", content=f"{content}\nQuestion: {row['query']}")],
                )).raise_for_status().json()
                answer = response["message"]["content"].strip()
                result.update(
                    answer=answer, expected=row["expected"], correct=answer == row["expected"],
                    prompt=response["prompt_eval_count"], output=response["eval_count"],
                    total_ms=round((time.perf_counter() - start)*1000, 2),
                )
            receipts.append(result)
    summary = dict(
        evidence=sum(r["evidence"] for r in receipts), positive=sum(bool(r["sources"]) for r in receipts),
        distractors=sum(bool(r["found"]) and not r["sources"] for r in receipts),
        snippets=sum(len(r["found"]) for r in receipts), chars=sum(r["chars"] for r in receipts),
        p95_ms=sorted(r["retrieval_ms"] for r in receipts)[-2],
    )
    if args.local:
        summary.update(correct=sum(r["correct"] for r in receipts), count=len(receipts),
                       false_claims=sum(not r["sources"] and not r["correct"] for r in receipts),
                       input=sum(r["prompt"] for r in receipts), output=sum(r["output"] for r in receipts))
    (WORK / f"recall-{args.label}.json").write_text(json.dumps(dict(
        profile=profile, model=model, identity=identity, summary=summary, rows=receipts
    ), ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("label")
    parser.add_argument("--local", action="store_true", help="Run real installed Ollama qwen2.5:7b.")
    parser.add_argument("--encoder", action="store_true")
    parser.add_argument("--rerank", action="store_true")
    args = parser.parse_args()
    if not args.label.isalnum():
        sys.exit("Alphanumeric receipt label required.")
    previous = Path.cwd()
    with tempfile.TemporaryDirectory() as sandbox:
        try:
            os.chdir(sandbox)
            os.environ.update(
                KURO_MEMORY_ROOT=str(Path(sandbox) / "memory"),
                KURO_MEMORY_ENCODER_DIR=str(LLM / "cache/companion-e8f8c211") if args.encoder else "",
                KURO_MEMORY_RERANKER_DIR=str(LLM / "cache/recall-1427fd65") if args.rerank else "",
            )
            from open_llm_vtuber.memory_semantics import local_encoder
            assert bool(local_encoder()) == args.encoder
            run(args)
        finally:
            os.chdir(previous)
