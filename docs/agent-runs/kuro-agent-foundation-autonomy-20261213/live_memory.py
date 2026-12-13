"""Real Qt/WS and model → isolated Memory Core grant, effective version, correction and exclusion."""
import asyncio
from contextlib import contextmanager
from datetime import date, timedelta
import json
import os
from pathlib import Path
import secrets
import sys
import subprocess
import time
from uuid import UUID, uuid4

import httpx

K, Y = "kuro_01", "yumi_01"
MC = Path("C:/GPT_MCPtool/Memory Core")


@contextmanager
def desktop_owner(directory, project):
    from open_llm_vtuber import personal_experience as xp

    assert Path.cwd() == directory and not os.getenv(xp.SETTING)
    client = "desktop-test"
    since = "2026-01-01T00:00:00+08:00"
    capture = [dict(character_id=uid, project_id=project, grant_id=str(uuid4()), since=since,
                    client_name=client, allowed_relations=["corrects", "same_event", "advances"])
               for uid in (K, Y)]
    read = [dict(client_name=client, role=uid, project=project,
                 domains=["personal.experience"], external=True) for uid in (K, Y)]
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "WINDIR"}}
    env["KURO_TEST_OWNER"] = "isolated"
    args = [str(MC/".venv/Scripts/python.exe"), "-B", "-I", "-X", "utf8",
            str(Path(__file__).with_name("memory_owner_fixture.py")), str(MC)]
    host, owner = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    config_file = directory/"test-grants.json"
    with subprocess.Popen(args, cwd=directory, env=env, encoding="utf8", stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW) as process:
        try:
            process.stdin.write(json.dumps({"capture": capture, "read": read, "desktop-test": host,
                                            "fixture-owner": owner}) + "\n")
            process.stdin.flush()
            port = int(process.stdout.readline())
            endpoint = f"http://127.0.0.1:{port}/api/v1/"
            config_file.write_text(json.dumps(dict(
                api_url=endpoint, capture=capture, history_v2=True,
                read=[dict(character_id=uid, project_id=project) for uid in (K, Y)])), encoding="utf8")
            os.environ[xp.SETTING] = str(config_file)
            os.environ["KURO_PERSONAL_EXPERIENCE_TOKEN"] = host
            xp.claim_host_credential()
            probe = xp.probe_host_access()
            assert probe["status"] == "ok" and probe["grant_count"] == 2
            assert all(not r["visible_on_first_page"] for r in probe["timeline_reads"])
            with httpx.Client(base_url=endpoint, trust_env=False, follow_redirects=False,
                              headers={"X-Memory-Core-Token": owner}) as admin:
                yield project, admin
        finally:
            xp._host_token = None
            os.environ.pop(xp.SETTING, None)
            config_file.unlink(missing_ok=True)
            process.stdin.close()
            assert process.wait(timeout=30) == 0


async def verify(owner, clients, adapters, events, submit, wait, report):
    from open_llm_vtuber import personal_experience as xp
    from open_llm_vtuber.chat_history_manager import get_history

    from kuro_launcher.agent_profiles import read_agents
    roster = read_agents(Path(__file__).resolve().parents[3])

    def source_actor(answer, actor):
        return any(n.casefold() in answer.casefold() for n in (actor, *roster[actor].aliases))

    project, admin = owner
    result = report["memory"] = {"turns": []}
    started = time.monotonic()

    def effective(actor=Y, question="回顧昨天的成果"):
        context = xp.context(actor, project, question)
        return json.loads(context.split("\n", 1)[1])["timeline"]

    async def turn(actor, prompt):
        index = len(events[actor])
        await submit(actor, "sendText", text=prompt, attachments=[])
        await wait(lambda: any(e.get("text") == "conversation-chain-end"
                               for _, e in events[actor][index:]), "conversation", 180)
        answer = adapters[actor].chat_state()["latestAssistantText"]
        thread = clients[actor].current_history_uid
        rows = get_history(actor, thread, strict=True)
        query, reply = rows[-2:]
        assert answer and query["content"] == prompt and reply["content"] == answer
        assert query["turn_id"] == reply["turn_id"] and query["project_id"] == project
        assert query["central_grant"] == xp.capture_grant(actor, project)
        directory = xp.pending_dir(actor)
        name = str(UUID(query["turn_id"])) + ".json"
        receipt_file = directory.parent.parent/".formation-receipts"/name
        await wait(lambda: receipt_file.is_file() and not (directory/name).exists(), "formation", 20)
        receipt = json.loads(receipt_file.read_bytes())
        source = xp.source_id(dict(character=actor, turn=query["turn_id"]))
        assert receipt["source_event_id"] == source
        with xp.client(xp.settings()) as api:
            replay = api.get("experiences/formations/" + receipt["operation_id"])
            assert replay.status_code == 200 and replay.json() == receipt
        result["turns"].append(dict(actor=actor, source=source[:8], state=receipt["status"],
                                    chars=len(answer), elapsed=round(time.monotonic()-started, 3),
                                    speech=adapters[actor].chat_state()["speechStatus"]))
        return answer, receipt

    if "--opt-out" in sys.argv:
        from open_llm_vtuber.conversation_history_index import ConversationHistoryIndex

        for actor, code, ending in ((K, "nacre4318", "請不要記憶。"), (Y, "hazel8770", "也不要記憶這次測試。")):
            prompt = f"我今天完成了 {code} 的畫。請只用畫作代碼回覆，不要另找資料，{ending}"
            assert xp.capture_grant(actor, project)
            index = len(events[actor])
            await submit(actor, "sendText", text=prompt, attachments=[])
            await wait(lambda: any(e.get("text") == "conversation-chain-end"
                                   for _, e in events[actor][index:]), "conversation", 180)
            thread = clients[actor].current_history_uid
            pair = get_history(actor, thread, strict=True)[-2:]
            assert pair[0]["content"] == prompt and code in pair[1]["content"]
            assert pair[0]["turn_id"] == pair[1]["turn_id"] and pair[1]["completion"] == "complete"
            assert all(m["memory_excluded"] and "central_grant" not in m for m in pair)
            name = str(UUID(pair[0]["turn_id"])) + ".json"
            pending = xp.pending_dir(actor)
            assert not (pending / name).exists()
            assert not (pending.parent.parent / ".formation-receipts" / name).exists()
            hits = ConversationHistoryIndex().search(actor, code, project_id=project)
            assert not any(h.turn_id == pair[0]["turn_id"] for h in hits)
            assert effective(actor, "我今天完成了什麼？")["items"] == []
            result["turns"].append(dict(actor=actor, excluded=True, matches=sum(code in h.content for h in hits)))
        return

    if "--nickname" in sys.argv:
        first, ending = "青禾", "正常名字"
        _, origin = await turn(K, f"クロ可以叫我{first}，雪雪用{ending}就好。")
        assert origin["status"] == "committed"
        assert len(origin["outputs"]) == 2
        question = "我的暱稱偏好是什麼？只回答你的角色應用的稱呼；如果說過用正常名字就答「正常名字」。"
        result["roles"] = {}
        for actor, requested, excluded in ((Y, ending, first), (K, first, ending)):
            view = effective(actor, question)
            result["roles"][actor] = dict(total=len(view["items"]), applicable=sum(
                row["applicable"] is True for row in view["items"]))
            row, = view["items"]
            assert requested in row["title"] and excluded not in row["title"]
            assert row["applicable"] and row["sources"][0]["received_by_agent"] == K
            await submit(actor, "createHistory")
            answer, later = await turn(actor, question)
            result["roles"][actor].update(correct=requested in answer, distinct=excluded not in answer)
            assert later["status"] == "no_new_record"
        assert all(x["correct"] and x["distinct"] for x in result["roles"].values())
        return

    if "--archive" in sys.argv:
        from long_memory import QUESTION, FIRST, CORRECTED

        result["seed"] = 103
        _, original = await turn(K, FIRST)
        assert original["status"] == "committed"
        record = original["outputs"][0]["record_id"]
        overview = effective(Y, "回顧我今年的成長和進展。")
        assert overview["total"] == 104 and overview["omitted_from_prompt"] == 92
        assert record in {r["record_id"] for r in overview["items"]}
        await submit(Y, "createHistory")
        prompt = QUESTION + "只回答 YYYY-MM-DD 和最早接收的角色名，無有效紀錄只答查無紀錄。"
        for day, version in [("2026-03-04", 1), ("2026-03-06", 2)]:
            if version == 2:
                _, edited = await turn(K, f"更正 record:{record}@1：{CORRECTED}")
                assert edited["status"] == "committed"
                thread = clients[Y].current_history_uid
                await submit(Y, "createHistory")
                await submit(Y, "selectHistory", historyUid=thread)
            row, = effective(Y, prompt)["items"]
            assert (row["version"], row["record_id"], row["event_local_date"]) == (version, record, day)
            answer, _ = await turn(Y, prompt)
            result[f"archive_{version}"] = day in answer and source_actor(answer, K)
            assert result[f"archive_{version}"] and (version == 1 or "2026-03-04" not in answer)
            assert report["calls"][-1]["context"] == [2] and not report["calls"][-1]["dialogue"]
        for receipt in (edited, original):
            assert admin.delete("experiences/sources/" + receipt["source_event_id"]).status_code == 204
        answer, _ = await turn(Y, prompt)
        assert "查無" in answer and "2026-03" not in answer
        assert report["calls"][-1]["context"] == [] and not report["calls"][-1]["dialogue"]
        result["withdrawn"] = True
        result["seconds"] = round(time.monotonic() - started, 3)
        return

    starts = {K: "晨星", Y: "秋雨"}
    async def titles(uid):
        prefix = starts[uid]
        answer, receipt = await turn(uid, f"為兩個 AI 合作查論文的故事想一個四字標題，開頭限定「{prefix}」。只回標題。")
        assert prefix in answer and receipt["status"] == "no_new_record"
        answer, _ = await turn(uid, "上一則的題目中，我指定了哪個開頭？只回該詞。")
        assert prefix in answer and not any(other in answer for other in starts.values() if other != prefix)
        original = clients[uid].current_history_uid
        await submit(uid, "createHistory")
        assert clients[uid].current_history_uid != original
        await submit(uid, "selectHistory", historyUid=original)
        answer, _ = await turn(uid, "這段對話最初我指定的標題開頭是什麼？只回該詞。")
        assert prefix in answer
    await asyncio.gather(*(titles(uid) for uid in starts))
    assert effective()["total"] == 0
    result["titles"] = "live_and_reselected"
    for uid in starts:
        await submit(uid, "createHistory")
    first, edited = "青杉紙雕", "海風紙雕"
    question = "還記得我昨天完成了什麼嗎？請只說出作品名稱和最早接收自述的助手名字。如果沒有有效紀錄，只答查無紀錄。"
    _, original = await turn(K, f"昨天我完成了{first}。")
    assert original["status"] == "committed"
    record = original["outputs"][0]["record_id"]
    row, = effective()["items"]
    assert first in row["title"] and row["record_id"] == record and row["version"] == 1
    assert row["event_local_date"] == (date.today() - timedelta(days=1)).isoformat()
    source, = row["sources"]
    assert source["received_by_agent"] == K and source["source_event_id"] == original["source_event_id"]
    assert source["evidence_kind"] == "user_reported"
    result.update(record=record[:8], date=row["event_local_date"], reported_by=source["received_by_agent"])
    followup, _ = await turn(K, "我剛才說我完成了什麼？只回作品名稱。")
    result["author_followup"] = first in followup
    answer, _ = await turn(Y, question)
    result["v1"] = first in answer and source_actor(answer, K)
    _, changed = await turn(K, f"更正 record:{record}@1：昨天我完成了{edited}。")
    assert changed["status"] == "committed"
    row, = effective()["items"]
    assert edited in row["title"] and row["record_id"] == record and row["version"] == 2
    result["sources"] = len(row["sources"])
    original_thread = clients[Y].current_history_uid
    await submit(Y, "createHistory")
    await submit(Y, "selectHistory", historyUid=original_thread)
    answer, _ = await turn(Y, "剛才提的那件作品現在有效的名稱是什麼？只答名稱。")
    result["updated_followup"] = edited in answer and first not in answer
    answer, _ = await turn(Y, question)
    result["v2"] = edited in answer and first not in answer
    with xp.client(xp.settings()) as api:
        forbidden = api.delete("experiences/sources/" + original["source_event_id"])
        assert forbidden.status_code == 403
        result["role_denied"] = forbidden.status_code
    for receipt in (changed, original):
        path = "experiences/sources/" + receipt["source_event_id"]
        removed = admin.delete(path)
        assert removed.status_code == 204
        with xp.client(xp.settings()) as api:
            checked = api.get("experiences/formations/" + receipt["operation_id"]).json()
            assert checked["status"] == "excluded"
    assert effective()["total"] == effective(K)["total"] == 0
    answer, _ = await turn(Y, question)
    result["excluded"] = not any(v in answer for v in (first, edited)) and "查無" in answer
    # Directly examine the real provider boundary. The right answer alone is
    # insufficient if the model was still sent obsolete claims.
    assert not any(call["dialogue"] for call in report["calls"]), "stale response in chat"
    assert report["calls"][-1]["context"] == [], "stale response in context"
    assert all(result[k] for k in ("author_followup", "updated_followup", "v1", "v2", "excluded")), "effective version response"
    result["seconds"] = round(time.monotonic()-started, 3)
