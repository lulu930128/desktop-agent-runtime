"""Opt-in real provider, isolated conversation storage, no playback or real writes."""
from probe import ROOT, VT, OMI, LIST, ROSTER, ASK, CACHE, emit, data, digest
import json
import os
from urllib.request import Request, urlopen
from open_llm_vtuber.mcpp.server_registry import ServerRegistry
from open_llm_vtuber.mcpp.tool_manager import ToolSelection
import re
import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from loguru import logger
import launcher_qt
from kuro_launcher.config import load_config
from open_llm_vtuber.agent.agent_factory import StatelessLLMFactory
from open_llm_vtuber.config_manager import Config, read_yaml
from open_llm_vtuber.mcpp.mcp_client import MCPClient
from test_persona_journey import PersonaJourney, history, single

STUDY = {
    "teach":"不用工具。用繁中簡短說明「電車に乗る」和「電車を降りる」的助詞，保留兩句日文原文。這是教材例句，沒有我的測驗成績。",
    "ja":"不用工具，請用日文回答。用兩句話說明「電車に乗る」的に，保留原句。",
    "native_ja":"日本語で答えてください。「電車に乗る」の「に」を短く説明してください。ツールは使わないでください。",
    "short":"不用工具。今天先讀到這裡，好累。",
}
FULL="--full" in sys.argv
DISCOVER=ToolSelection.discover
QUESTIONS = {
    "full_roster":"從 OMI 讀我的自選股，照原順序列出",
    "full_program":"請讀 OMI 台股程式提名，來源 PROGRAM_NOMINATION，TW，只取第一頁三筆摘要，標示是否還有下一頁",
    "no_call":"這輪不要用任何工具。上次有人說查詢被拒絕，這次能證明服務拒絕了嗎？請簡短說明。" ,
    "roster":"列出我的自選股",
    "program":"讀取程式提名",
    "tw":"查一下台股程式提名",
    "screen":"列出台股盤後自動清單",
    "screen_explicit":"列出台股盤後自動清單。來源限定 OMI_SCREEN，market=TW，請讀提名摘要，第一頁三筆，保留識別並說明有無下一頁。",
    "fresh_explicit":"請用 omi_ask 查台股 2330，target.type=tw_stock、id=2330、market=TW，selection.include 只含 data.freshness，僅快取，refresh_if_missing=false、realtime_policy=cache_only、refresh_policy.mode=off、before_answer=false，mode=data_only。",
    "fresh":"請查台股 2330 資料新鮮度，只讀快取。使用 data.freshness、refresh_if_missing=false、realtime_policy=cache_only、refresh_policy.mode=off。",
}
CALL = MCPClient.call_tool
CREATE = StatelessLLMFactory.create_llm


class Probe(PersonaJourney):
    async def start(self):
        if FULL:
            def registry():
                result=ServerRegistry(VT/"mcp_servers.json")
                # Same scripts as the launcher. Resolve relative paths before running in the sandbox history cwd.
                for key in ("kuro-web","kuro-mail","kuro-filesystem"):
                    server=result.servers[key]
                    server.command=sys.executable
                    server.args=[str((VT/server.args[0]).resolve())]
                return result

            self.enter_patch(patch.dict(os.environ,KURO_TOOL_POLICY_PATH=str(VT/"tool_policy.json")))
            self.enter_patch(patch("open_llm_vtuber.service_context.ServerRegistry",registry))
            basic=self.roles["kuro"].character_config.agent_config.agent_settings.basic_memory_agent
            basic.mcp_enabled_servers=list(agent.agent_settings.basic_memory_agent.mcp_enabled_servers)
            await super().start()
            req=Request(f"http://{cfg.llm_host}:{cfg.llm_port}/launcher/tool-inventory",
                        data=b"{}",headers={"Content-Type":"application/json"})
            with urlopen(req,timeout=30) as response:
                formal=json.load(response)
            local=self.active.tool_executor.inventory()
            def rows(inv):
                return {r["name"]:[r[k] for k in ("model_exposed","allowed","reason_code",
                                  "input_schema_sha256","output_schema_sha256")] for r in inv["tools"]}
            def counts(inv):
                return {k:r["count"] for k,r in inv["services"].items() if r["connected"]}
            emit(connected=counts(local),formal=counts(formal),names=len(rows(local)),
                 visible=sum(r[0] for r in rows(local).values()),allowed=sum(r[1] for r in rows(local).values()),
                 local_digest=digest(rows(local)),formal_digest=digest(rows(formal)),
                 different=sorted(k for k in set(rows(local))|set(rows(formal)) if rows(local).get(k)!=rows(formal).get(k)))
            assert counts(local)==counts(formal) and rows(local)==rows(formal)
            assert local["policy_digest"]==formal["policy_digest"] and "memory-core" not in counts(local)
            return
        servers=json.loads((VT/"mcp_servers.json").read_text(encoding="utf-8"))["mcp_servers"]
        Path("mcp_servers.json").write_text(json.dumps({"mcp_servers":{OMI:servers[OMI]}}))
        self.roles["kuro"].character_config.agent_config.agent_settings.basic_memory_agent.mcp_enabled_servers=[OMI]
        await super().start()

    def enter_patch(self,item):
        item.start()
        self.addCleanup(item.stop)

    def create_model(self,system_prompt,**kwargs):
        llm=CREATE(llm_provider=provider,system_prompt=system_prompt,**options)
        llm.client=llm.client.with_options(max_retries=0)
        self.addAsyncCleanup(llm.client.close)
        send=llm.client.responses.create

        async def observe(**body):
            assert body["store"] is False and len(self.calls)<9 and not self.limited
            assert self.active.persona.static_text in body["instructions"]
            style=self.active.persona.expression("ja-JP" if self.case in ("ja","native_ja") else "zh-TW")
            assert "[Display style, subject to the requested language and format]\n"+style in body["instructions"]
            assert "PRIVATE_" not in str(body)
            assert "_historical_receipt" not in str(body)
            if self.case=="ja":
                assert "請用日文回答" in str(body["input"])
            self.calls.append(len(str(body).encode()))
            if self.marker and self.marker in str(body["input"]):
                self.seen=True
            try:
                return await send(**body)
            except Exception as exc:
                self.limited=getattr(exc,"status_code",0)==429
                raise

        llm.client.responses.create=observe
        return llm

    async def exercise(self):
        await self.select("kuro")
        self.limited=False
        assert self.active.persona.revision==2 and not self.active.persona.examples
        emit(model=self.active.agent_engine._llm.model,persona=self.active.persona.content_digest)
        for case in (x for x in sys.argv[1:] if x not in ("--literal","--full")):
            self.case=case
            self.calls,self.sent,self.blocked,self.lanes=[],[],[],[]
            self.steps=[]
            self.selections=[]
            self.receipts=[]
            self.seen=False
            self.marker=""
            self.first=None
            uid=history.create_new_history("kuro_01")
            self.threads["kuro"]=uid
            await self.select("kuro")
            question=STUDY.get(case) or QUESTIONS[case]
            if case in ("program","tw","screen") and "--literal" not in sys.argv:
                question+="。請讀取台股提名摘要，market=TW、origin=PROGRAM_NOMINATION、view=summary、limit=3、offset=0，說明是否還有下一頁，依序保留識別。" if case!="screen" else "。範圍台股，摘要第一頁三筆即可，說明是否還有下一頁，保留識別。"
            async def observed_discover(turn,arguments,policy):
                result=await DISCOVER(turn,arguments,policy)
                self.selections.append(dict(service=arguments.get("service"),load=arguments.get("load"),
                                            query_digest=digest(arguments.get("query")),loaded=result["loaded"]))
                return result

            async def guarded(client,server_name,tool_name,tool_args,**kw):
                origin="OMI_SCREEN" if case.startswith("screen") else "PROGRAM_NOMINATION"
                wanted=(set() if case=="no_call" else {ROSTER} if case in ("roster","full_roster") else {ASK} if case.startswith("fresh") else
                        {LIST} if case in QUESTIONS else set())
                valid=server_name==OMI and tool_name in wanted and not self.sent
                if tool_name==LIST:
                    valid &= ((tool_args.get("market")=="TW" or (case=="program" and "--literal" in sys.argv and "market" not in tool_args)) and tool_args.get("origin")==origin
                              and ("--literal" in sys.argv or tool_args.get("limit")==3) and tool_args.get("offset",0)==0)
                elif tool_name==ASK:
                    valid &= (tool_args.get("target",{}).get("id")=="2330"
                              and tool_args.get("selection",{}).get("include")==["data.freshness"]
                              and tool_args.get("refresh_policy",{}).get("mode")=="off"
                              and tool_args.get("refresh_if_missing") is False
                              and tool_args.get("realtime_policy")=="cache_only")
                if FULL:
                    valid &= ((case=="full_roster" and not tool_args) or
                              (case=="full_program" and tool_args.get("view","summary")=="summary"
                               and set(tool_args)<=set(("market","origin","limit","offset","view"))))
                if not valid:
                    self.blocked.append((tool_name,sorted(tool_args)))
                    from open_llm_vtuber.mcpp.tool_result import ToolResult
                    return ToolResult(status="failed",is_error=True,may_have_executed=False,
                                      result_received=False,reason_code="probe_out_of_scope",
                                      content_items=[dict(type="text",text="Isolated probe did not send this request.")])
                self.sent.append((tool_name,digest(tool_args)))
                result=await CALL(client,server_name,tool_name,tool_args,**kw)
                receipt=dict(received=result.result_received,error=result.is_error,reason=result.reason_code,
                             explicit_tw=tool_args.get("market")=="TW",keys=sorted(tool_args))
                self.receipts.append(receipt)
                if not result.result_received or result.is_error:
                    return replace(result,structured_content=None,private_metadata={},
                                   content_items=[dict(type="text",text="Source failure. Private details withheld by probe.")])
                obj=data(result)
                # Keep original records local. Only substitute pseudonyms in the isolated
                # provider sample. Exact unmodified source equivalence is tested by probe.py.
                if tool_name==ROSTER:
                    obj={"revision":"sample","stocks":[{"stock_id":f"ITEM{i:02d}","enabled":s["enabled"]}
                                                       for i,s in enumerate(obj["stocks"],1)]}
                    self.expected_count=len(obj["stocks"])
                    self.marker="ITEM01"
                    self.last=f"ITEM{len(obj['stocks']):02d}"
                elif tool_name==LIST:
                    receipt.update(keys_returned=sorted(obj),more=obj.get("has_more"),count=len(obj["items"]),
                                   source=digest([[r.get(k) for k in ("creation_id","revision_id","workflow_origin","recorded_at","evidence_hash")] for r in obj["items"]]))
                    obj={k:obj[k] for k in ("projection","evidence_included","as_of","limit","offset","has_more") if k in obj}
                    obj["items"]=[dict(creation_id=f"CASE{i}",market=r.get("market"),workflow_origin=r.get("workflow_origin"),
                                       revision=r.get("revision"),recorded_at=r.get("recorded_at"))
                                  for i,r in enumerate(data(result)["items"],1)]
                    self.expected_count=len(obj["items"])
                    self.marker="CASE1"
                    self.last=f"CASE{len(obj['items'])}"
                else:
                    self.expected_count=None
                    self.marker="omi.decision.v4"
                    self.last="2330"
                return replace(result,structured_content=obj,content_items=[],private_metadata={})

            async def capture(lane,**kwargs):
                self.lanes.append((lane.get("state"),len(lane.get("text",""))))
                return lane

            start=time.monotonic()
            async def observe_send(packet):
                msg=json.loads(packet)
                if msg.get("type")=="tool_call_status" and msg.get("status")!="running":
                    self.steps.append((msg.get("tool_name"),msg.get("reason_code")))
                if msg.get("display_text") and self.first is None:
                    self.first=round(1000*(time.monotonic()-start))
                await self.socket.send_text(packet)

            with patch.object(ToolSelection,"discover",observed_discover),patch.object(MCPClient,"call_tool",guarded),patch("open_llm_vtuber.conversations.speech_recovery.recover_speech_lane",capture):
                answer=await single.process_single_conversation(self.active,observe_send,"active",question)
            rows=history.get_history("kuro_01",uid,strict=True)
            ok=bool(answer and rows[-1]["content"]==answer)
            report=dict(case=case,selections=self.selections,receipts=self.receipts,steps=self.steps,rounds=len(self.calls),bytes=self.calls,sent=self.sent,blocked=self.blocked,
                        provider_saw_marker=self.seen,history=ok,answer_digest=digest(answer),chars=len(answer or ""),speech=self.lanes,
                        first_ms=self.first,total_ms=round(1000*(time.monotonic()-start)))
            if FULL:
                report["answer"]=answer
                report["full"]=True
            if case=="no_call":
                report["sample"]=answer
                assert not self.sent and not self.blocked
            if case in STUDY:
                report["sample"]=answer
            elif self.seen:
                tokens=re.findall(r"ITEM\d+|CASE\d+",answer)
                report.update(expected=self.expected_count,unique=len(set(tokens)),ordered=list(dict.fromkeys(tokens))==sorted(set(tokens),key=lambda x:int(re.search(r"\d+",x)[0])),
                              cache=bool(re.search("快取|cached",answer,re.I)),
                              limitations=bool(re.search("限制|無法|不足|不能|未確認|不可|無|不代表|不適合|缺",answer)),
                              first=self.marker in answer,last=self.last in answer,
                              more=bool(re.search("下一頁|更多|還有|後續|未列|其餘|下頁|尚有",answer)),
                              stale_gate="尚未取得有效的市場證據" in answer)
            report["literal"]=FULL or "--literal" in sys.argv
            report["question_digest"]=digest(question)
            emit(**report)
            if self.limited:
                break


if __name__=="__main__":
    logger.remove()
    launcher_qt._load_env()
    cfg=load_config(ROOT/"kuro_launcher.settings.yaml")
    agent=Config.model_validate(read_yaml(str(cfg.runtime_conf_path))).character_config.agent_config
    provider=agent.agent_settings.basic_memory_agent.llm_provider
    options=getattr(agent.llm_configs,provider).model_dump()
    options.pop("interrupt_method",None)
    result=unittest.TestResult()
    Probe("exercise").run(result)
    if not result.wasSuccessful():
        for _,trace in result.errors+result.failures:
            print([s.strip() for s in trace.splitlines() if 'File "' in s][-5:],trace.splitlines()[-1].split(":")[0])
        raise SystemExit(1)
