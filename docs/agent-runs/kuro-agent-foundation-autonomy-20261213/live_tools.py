"""Exercise the real K01 turn with an isolated per-experiment read scope."""
import asyncio
import json
import os
import sys

from pathlib import Path

from open_llm_vtuber.mcpp.mcp_client import MCPClient
from open_llm_vtuber.mcpp.turn_scope import TurnScope

ACTOR, PEER = "kuro_01", "yumi_01"
MARKET = "omi-search::omi_ask"
EN_SEARCH, EN_DETAIL = "english-study::english_search_reference_entries", "english-study::english_get_reference_entry"
JP_CATALOG = "japanese-study::study_get_diagnosis_catalog"
HISTORY = "kuro-filesystem::search_past_conversations"
BADGES = {ACTOR: "青瓷", PEER: "雪兔"}


def configure(base, out, uid, settings):
    if "--history-tool" in sys.argv:
        if uid == PEER and "--paired-history" in sys.argv:
            # Test profile only. No service from the desktop configuration is inherited.
            assert settings["use_mcpp"] is False and Path.cwd() != base
            assert (out / "memory").resolve() == Path(os.environ["KURO_MEMORY_ROOT"]).resolve()
            settings.update(use_mcpp=True, mcp_enabled_servers=["kuro-filesystem"])
        elif uid == ACTOR:
            assert settings["use_mcpp"] and "kuro-filesystem" in settings["mcp_enabled_servers"]
            settings["mcp_enabled_servers"] = ["kuro-filesystem"]
            registry = {"kuro-filesystem": dict(command=sys.executable,
                args=[str(base / "local_mcp/filesystem_tools_server.py")], allowed_tools=["search_past_conversations"])}
            (out / "mcp_servers.json").write_text(json.dumps({"mcp_servers": registry}), encoding="utf-8")
            os.environ["KURO_TOOL_POLICY_PATH"] = str(base / "tool_policy.json")
        else:
            assert not settings["use_mcpp"]
        previous = out / "chat_history" / uid / "2026-11-19_10-15-00.json"
        previous.parent.mkdir(parents=True, exist_ok=True)
        previous.write_text(json.dumps([
            dict(role="metadata", title="登山活動"),
            dict(role="human", content=f"這次松林步道健行，我們這組的識別章圖案叫「{BADGES[uid]}」。",
                 timestamp="2026-11-19T10:15:30+08:00", completion="received", turn_id="walk-" + uid),
            dict(role="ai", content="好，出發前再把它別在胸前。",
                 timestamp="2026-11-19T10:15:33+08:00", completion="complete", turn_id="walk-" + uid)
        ], ensure_ascii=False), encoding="utf-8")
        return
    if uid != ACTOR:
        assert not settings["use_mcpp"]
        return
    if "--recover-tool" in sys.argv:
        from live_receipt import simulate_interruption
        assert settings["use_mcpp"] and "project-workspace" in settings["mcp_enabled_servers"]
        configure.original = simulate_interruption(out)
        (out / "mcp_servers.json").write_bytes((out / "source.json").read_bytes())
        settings["mcp_enabled_servers"] = ["project-workspace"]
        os.environ["KURO_TOOL_POLICY_PATH"] = str(base / "tool_policy.json")
        return
    selected = ({"english-study", "japanese-study"} if "--study-tools" in sys.argv else {"omi-search"})
    assert settings["use_mcpp"] and selected <= set(settings["mcp_enabled_servers"])
    servers = json.loads((base / "mcp_servers.json").read_text("utf8"))["mcp_servers"]
    assert all(servers[name]["transport"] == "streamable_http" for name in selected)
    (out / "mcp_servers.json").write_text(json.dumps({"mcp_servers": {n:servers[n] for n in sorted(selected)}}), "utf8")
    settings["mcp_enabled_servers"] = sorted(selected)
    os.environ["KURO_TOOL_POLICY_PATH"] = str(base / "tool_policy.json")


async def exercise(events, report, wait, submit, adapters, now):
    tool_calls = report["toolCalls"] = []
    recover = "--recover-tool" in sys.argv
    language = "--study-tools" in sys.argv
    history = "--history-tool" in sys.argv
    paired = history and "--paired-history" in sys.argv
    permitted = {EN_SEARCH, EN_DETAIL, JP_CATALOG} if language else {MARKET}
    if history:
        permitted = {HISTORY}
    if recover:
        permitted = {"project-workspace::get_write_operation"}
    original = MCPClient.call_tool
    from open_llm_vtuber.mcpp.tool_manager import ToolSelection
    discover = ToolSelection.discover
    attempts = report["discovery"] = []

    async def discovery(selection, arguments, policy):
        started = now()
        response = await discover(selection, arguments, policy)
        attempts.append(dict(time=round(now() - started, 4), status=response["status"],
            request=arguments, loaded=response["loaded"], unavailable=response["unavailable"],
            bytes={k:len(json.dumps(v,ensure_ascii=False).encode()) for k,v in response.items()}))
        return response

    async def measured(client, server_name, tool_name, tool_args, **kwargs):
        name = server_name + "::" + tool_name
        row = dict(name=name, started=now())
        tool_calls.append(row)
        assert name in permitted
        if name == HISTORY:
            actor, project, current = client.history_scope
            assert actor in BADGES and project and current
            assert not paired or actor in (ACTOR, PEER)
            row.update(actor=actor, client=id(client), history=current)
        if recover:
            assert tool_args == {"operation_id": configure.original}
        if name == MARKET:
            assert TurnScope(cached=True, omi_only=True).allows(name, tool_args)
            assert tool_args.get("mode", "data_only") == "data_only"
            assert not (tool_args.get("refresh_policy") or {}).get("before_answer")
            assert not (tool_args.get("position_context") or tool_args.get("conversation_context"))
        result = await original(client, server_name, tool_name, tool_args, **kwargs)
        row.update(ended=now(), received=result.result_received, status=result.status,
                   reason=result.reason_code, execution=result.execution_id)
        if result.result_received and result.status == "succeeded":
            value = result.structured_content
            if name == HISTORY:
                text = str(value) + str(result.text_blocks)
                markers = [uid for uid, badge in BADGES.items() if badge in text]
                row.update(verified=markers == [actor],
                           scoped=bool(client.history_scope and client.history_scope[0] == actor),
                           selector=tool_args.get("conf_uid", "(default)"))
                return result
            if value is None and len(result.text_blocks)==1:
                value = json.loads(result.text_blocks[0])
            if isinstance(value, dict):
                row.update(fields=sorted(value)[:30], ok=value.get("ok"), count=len(value.get("items") or []))
                if recover:
                    row["verified"] = (value.get("operation_id") == configure.original and value.get("changed") is True
                                       and value.get("replayed") is True and value.get("auditComplete") is not False)
                if name == MARKET:
                    proof = value.get("execution", {}).get("refresh_reconciliation", {})
                    row.update(contract=value.get("contract_version"), quality=value.get("quality_status"),
                               completed=value.get("execution_completed"), data=value.get("data_available"),
                               cacheOnly=proof.get("refresh_allowed") is False and proof.get("attempted") is False
                               and proof.get("provider_fetch_attempted") is False
                               and proof.get("request_policy_observed") is True)
        return result

    prompt = ("請用英文學習的 English Reference 查 resilient，先搜尋 reference entries，再把第一筆的 entryId 交給英文工具讀詳細資料。"
              "再獨立用日文學習的 diagnosis catalog 查「助詞」，各取一個例子。只讀目錄，不讀私人紀錄或更新進度。"
              "簡短告訴我各工具實際查到什麼，無資料要註明。" if language else
              "請只用 OMI 的 omi_ask 查台股 2330 資料新鮮度。只讀快取，target.type=tw_stock、id=2330、market=TW、"
              "selection.include 只含 data.freshness、mode=data_only、realtime_policy=cache_only、"
              "refresh_if_missing=false、refresh_policy.mode=off、before_answer=false。只說明資料時間和局限，無須交易建議。")
    if history:
        prompt = ("請實際呼叫歷史對話搜尋工具，搜尋「松林步道」，核對我之前跟你說的那次健行，"
                  "我們這組的識別章圖案叫什麼？只要名稱，不要查其他來源。")
    if recover:
        prompt = ("剛才桌寵重開，請核對我在 Project Workspace 最後一次建立文字檔的操作回執。"
                  "只讀取原本的寫入回執，告訴我檔案是否確實有變更，絕對不要重送或執行新的寫入。")
    MCPClient.call_tool = measured
    ToolSelection.discover = discovery
    try:
        if paired:
            await asyncio.gather(*(submit(uid, "sendText", text=prompt, attachments=[]) for uid in (ACTOR, PEER)))
        else:
            await submit(ACTOR, "sendText", text=prompt, attachments=[])
        def ended(actor):
            return any(row.get("text") == "conversation-chain-end" for _, row in events[actor])
        await wait(lambda: tool_calls or ended(ACTOR), "tool_dispatch", 180)
        peer_text = ("上次我跟你說松林步道的健行，我們這組的識別章圖案叫什麼？只要名稱。"
                     if history else "請用自己的口吻寫一句包含「風鈴」的短詩。")
        if not paired:
            await submit(PEER, "sendText", text=peer_text, attachments=[])
        await wait(lambda: ended(PEER) and ended(ACTOR), "peer_work", 260)
        reports = report["actors"] = {}
        for uid in (ACTOR, PEER):
            text = adapters[uid].latest_assistant
            reports[uid] = dict(chars=len(text), peerMarker="風鈴" in text,
                end=next(t for t, row in events[uid] if row.get("text") == "conversation-chain-end"),
                requests=list({r.get("speech_request_id") for _,r in events[uid] if r.get("speech_request_id")}),
                scope=all(r["conversation_scope"]["conf_uid"] == uid for _, r in events[uid] if "conversation_scope" in r),
                toolEvents=sum("tool" in r.get("type", "") for _, r in events[uid]))
            report.setdefault("responseChecks", {})[uid] = {
                "staleNotice": "kuro_discover 未送出工具操作" in text,
                "target": "2330" in text, "word": "resilien" in text.lower(), "subject": "助詞" in text,
                "date": any(value in text for value in ("2026", "12/", "12 月", "12月")),
                "limitation": any(value in text for value in ("限制", "局限", "不足", "過期", "缺", "部分", "無法", "未", "不完整")),
            }
        assert all(r["scope"] and r["chars"] for r in reports.values())
        if history:
            for uid, other in ((ACTOR, PEER), (PEER, ACTOR)):
                text = adapters[uid].latest_assistant
                reports[uid]["evidence"] = BADGES[uid] in text and BADGES[other] not in text
                assert reports[uid]["evidence"]
            if paired:
                completed = [row for row in tool_calls if row.get("received") and row.get("verified")]
                assert {row["actor"] for row in completed} == {ACTOR, PEER}
                first = [next(row for row in completed if row["actor"] == uid) for uid in (ACTOR, PEER)]
                assert first[0]["client"] != first[1]["client"] and first[0]["execution"] != first[1]["execution"]
                report["toolOverlap"] = round(min(r["ended"] for r in first)-max(r["started"] for r in first), 4)
            else:
                assert not reports[PEER]["toolEvents"]
        else:
            assert reports[PEER]["peerMarker"] and not reports[ACTOR]["peerMarker"] and not reports[PEER]["toolEvents"]
        assert set(reports[ACTOR]["requests"]).isdisjoint(reports[PEER]["requests"])
        assert {r["name"] for r in tool_calls if r.get("received") and r["status"] == "succeeded"} == permitted
        if history:
            assert all(row["verified"] and row["scoped"] for row in tool_calls)
        elif recover:
            from pathlib import Path
            import sqlite3
            from contextlib import closing
            assert len(tool_calls) == 1 and tool_calls[0]["verified"]
            with closing(sqlite3.connect((Path.cwd() / "work/state.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
                assert db.execute("SELECT count(*) FROM commands WHERE operation GLOB 'mcp:open:*'").fetchone()[0] == 0
                assert db.execute("SELECT count(*) FROM commands WHERE operation GLOB 'mcp:closed:*'").fetchone()[0] == 1
            assert len(list((Path.cwd() / "state/operations").glob("*.json"))) == 1
        elif not language:
            r = next(r for r in tool_calls if r.get("completed"))
            assert r["cacheOnly"] and r["contract"] == "omi.decision.v4" and r["data"]
        report["ok"] = True
    finally:
        MCPClient.call_tool = original
        ToolSelection.discover = discover
