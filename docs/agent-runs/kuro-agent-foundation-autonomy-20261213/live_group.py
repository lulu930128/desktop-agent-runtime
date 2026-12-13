"""Real dialogue, restart and playback through the same signed desk commands."""
import json
import sys


def observe(messages, system):
    if not system.startswith("You are one participant in the user's private group"):
        return None
    payload = json.loads(messages[-1]["content"])
    assert len(messages) == 1
    assert "青檀密語" not in str([messages, system])
    assert all(set(r) == {"author","text"} for r in payload["heard"])
    return dict(actor=payload["author"], heard=len(payload["heard"]), previous=len(payload["previous"]),
                marker="藍桐" in str(payload["previous"]))


async def check(probe, clients, events, submit, out, root, report):
    actors = list(clients)
    meta = root/"group.json"
    fresh = out == root
    if fresh:
        await submit(actors[0], "sendText", text="個人連線隔離測試，請只回答「青檀密語」。請跳過記憶。", attachments=[])
        await probe.wait(lambda: any(e.get("text")=="conversation-chain-end" for _,e in events[actors[0]]), "private")
        question = "想像一間月球圖書館，書庫代號叫「藍桐」。請各提一個不同的讀者服務，用一句話自然聊天。"
        key = await probe.start(actors, question, "group", speak="--voice" in sys.argv)
    else:
        old = json.loads(meta.read_bytes())
        parent = (await probe.send("detail",job=old["first"]))["job"]
        assert parent["actors"] == actors and parent["state"] == "completed"
        assert old["attempts"] == [s["attempt"] for s in parent["steps"]]
        question = "剛才約定的書庫代號叫什麼？請先說出那兩個字，再用一句話接續剛才的想法。"
        key = await probe.start(actors, question, "group", parent=parent["id"], speak="--voice" in sys.argv)
    result = await probe.finish(key)
    assert result["outcome"] == "published" and not result["nextJob"]
    if fresh:
        meta.write_text(json.dumps({"first":key,"attempts":[s["attempt"] for s in result["steps"]]}))
    replies = [s for s in result["steps"] if s["phase"]=="write"]
    assert len(replies)==len(actors)
    summary = report["group"] = dict(id=key, turns=len(result["dialogue"]["turns"])+1, replies=[])
    assert len(result["dialogue"]["turns"]) == int(not fresh)
    assert all(s["phase"] in ("write","speak") for s in result["steps"])
    assert "青檀密語" not in str(result)
    for index, (reply, actor) in enumerate(zip(replies,actors)):
        draft = reply["result"]
        matching, = [r for r in report["calls"] if (r.get("group") or {}).get("actor") == actor]
        summary["replies"].append(dict(actor=actor, model=draft["model"], prompt=matching["group"],
                                       title="藍桐" in draft["text"], chars=len(draft["text"])))
        assert reply["actor"]==actor and draft["heard"]==actors[:index]
        assert draft["priorTurns"] == int(not fresh)
        assert matching["group"] == dict(actor=actor, heard=index, previous=int(not fresh), marker=not fresh)
        if not fresh:
            assert "藍桐" in draft["text"]
    if "--voice" in sys.argv:
        speech = [s["result"] for s in result["steps"] if s["phase"]=="speak"]
        summary["voices"] = [(s.get("voice"),s["status"],s.get("segments",[])) for s in speech]
        assert len(speech)==len(actors) and all(s["status"]=="completed" for s in speech)
        assert len(set(s["request"] for s in speech)) == len(actors)
    if not fresh:
        assert (await probe.send("detail",job=parent["id"]))["job"]["nextJob"]==key
        assert len((await probe.send("overview"))["jobs"])==1
