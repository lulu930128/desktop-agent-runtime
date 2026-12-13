"""Actual Qt transport History selection and responsiveness with synthetic transcripts."""
import asyncio
from pathlib import Path
import json
import sys
import time

from open_llm_vtuber import chat_history_manager as history
from history_bench import message


async def verify(clients, adapters, events, submit, report):
    actor, peer = "kuro_01", "yumi_01"
    size = 100000 if "--100k" in sys.argv else 10000
    uid = history.create_new_history(actor)
    path = Path(history._get_safe_history_path(actor, uid))
    rows = json.loads(path.read_bytes())
    rows.extend({**message(i), "timestamp":history._now_iso()} for i in range(size))
    rows[0].update(title="long history", message_count=size)
    history._write_history(path, rows)
    del rows
    earlier = clients[peer].current_history_uid
    ticks = []
    ready = asyncio.Event()
    async def tick():
        while True:
            ticks.append(time.perf_counter())
            ready.set()
            await asyncio.sleep(.005)
    timer = asyncio.create_task(tick())
    await ready.wait()
    try:
        t0 = time.perf_counter()
        await submit(actor, "selectHistory", historyUid=uid)
        selected = time.perf_counter() - t0
        data, = [value for _,value in events[actor] if value.get("type")=="history-data" and value.get("history_uid")==uid]
        visible = adapters[actor].history_rows
        assert len(visible)==120 and visible == data["timeline"]
        assert [r["content"] for r in visible] == [message(i)["content"] for i in range(size-120,size)]
        assert clients[peer].current_history_uid == earlier
        await asyncio.sleep(.02)
        t0 = time.perf_counter()
        await submit(actor, "getHistories", historyUid=uid)
        listing = time.perf_counter() - t0
        assert adapters[actor].history_rows == visible
        await asyncio.sleep(.02)
        assert visible == history.get_history_timeline(actor, uid, strict=True)
        report["long"] = dict(size=size, selected=round(selected,3), listing=round(listing,3),
            maxGap=round(max(b-a for a,b in zip(ticks,ticks[1:])),3), head=visible[0]["turn_id"],
            tail=visible[-1]["turn_id"], bytes=len(json.dumps(data, ensure_ascii=False).encode()),
            rawMessages=len(data.get("messages", [])), displayed=len(visible))
        assert data["projection"]=="timeline" and not data.get("messages")
        async def page(index, query="", revision=""):
            result = await submit(actor, "historyPage", page=index, query=query, revision=revision)
            return result["page"]
        initial = await page(0)
        digest = initial["revision"]
        assert [r["content"] for r in initial["rows"]] == [r["content"] for r in visible]
        first = await page(-1, revision=digest)
        assert first["rows"][0]["number"]==1 and first["start"]==1
        result = await page(0, "00000003", digest)
        match, = result["rows"]
        assert match["content"] == message(3)["content"]
        assert match["contextPage"]==first["page"]
        assert clients[actor].current_history_uid == uid and adapters[actor].history_rows == visible
        assert clients[peer].current_history_uid == earlier
        history.store_message(actor, uid, **message(size))
        assert (await page(-1, revision=digest))["changed"]
        assert (await page(0))["total"] == size+1
        report["long"].update(search=match["number"],first=first["page"],stale=True)
    finally:
        timer.cancel()
        await asyncio.gather(timer, return_exceptions=True)
