"""Opt-in K01 read-only comparisons. Print counts, schema fingerprints and timings only."""
import asyncio
import hashlib
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VT = ROOT / "Open-LLM-VTuber"
sys.path[:0] = [str(ROOT), str(VT / "src"), str(VT), str(VT / "tests")]
from loguru import logger
from open_llm_vtuber.mcpp.server_registry import ServerRegistry
from open_llm_vtuber.mcpp.mcp_client import MCPClient
from open_llm_vtuber.mcpp.tool_manager import ToolSelection
from open_llm_vtuber.mcpp.tool_identity import canonical_id
from open_llm_vtuber.mcpp.tool_schema import schema_digest
from open_llm_vtuber.service_context import ServiceContext

OMI = "omi-search"
SHARED = {"english-study":"english_get_summary","japanese-study":"study_get_diagnosis_catalog",
          "listening-audio":"listening_health","personal-asset-os":"get_asset_system_status",
          "project-workspace":"workspace_info"}
OWNERS = [OMI,*SHARED]
ROSTER = "omi_read_fixed_research_roster"
LIST = "omi_list_research_proposals"
DETAIL = "omi_read_research_proposal"
ASK = "omi_ask"


def emit(**row):
    print(json.dumps(row,ensure_ascii=False),flush=True)


def digest(obj):
    return schema_digest(obj)[:20]


def data(result):
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(result.text_blocks[0])


async def inspect():
    async with MCPClient(ServerRegistry(VT/"mcp_servers.json")) as client:
        for owner in OWNERS:
            result = await client.discover_tools(owner)
            emit(owner=owner,count=len(result.tools),reason=result.reason)
            for tool in result.tools:
                if tool.name in [ROSTER,LIST,DETAIL,ASK,SHARED.get(owner)]:
                    props=tool.inputSchema.get("properties",{})
                    emit(tool=tool.name,required=tool.inputSchema.get("required"),keys=list(props))
                    if tool.name==ASK:
                        for k in ("target","capabilities","refresh_policy","mode"):
                            print(k,str(props.get(k))[:650])



CACHE = {"question":"只讀取台股 2330 資料新鮮度，僅用快取。","target":{"type":"tw_stock","id":"2330","market":"TW"},"selection":{"include":["data.freshness"]},"mode":"data_only","realtime_policy":"cache_only","refresh_if_missing":False,"refresh_policy":{"mode":"off","before_answer":False}}
PAGE = {"market":"TW","origin":"PROGRAM_NOMINATION","limit":3,"offset":0,"view":"summary"}


def compare_fields(wire, value):
    if wire == ROSTER:
        return dict(version=value["revision"],rows=[[s["stock_id"],s["enabled"]] for s in value["stocks"]])
    if wire == LIST:
        return dict(rows=[[r[k] for k in ("creation_id","revision_id","workflow_origin","recorded_at","evidence_hash")]
                          for r in value["items"]],more=value["has_more"],offset=value["offset"],projection=value["projection"])
    if wire == DETAIL:
        return {k:value[k] for k in ("proposal","workflow_origin","valid_from_date","valid_until_date","eligibility")}
    if wire == ASK:
        return {k:value[k] for k in ("contract_version","status","target","limitations","evidence")}
    return value


async def compare():
    from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy
    from kuro_launcher.config import load_config
    from open_llm_vtuber.config_manager import Config, read_yaml
    cfg=load_config(ROOT/"kuro_launcher.settings.yaml")
    basic=Config.model_validate(read_yaml(str(cfg.runtime_conf_path))).character_config.agent_config.agent_settings.basic_memory_agent
    assert basic.use_mcpp and set(OWNERS)<=set(basic.mcp_enabled_servers)
    os.chdir(VT)
    ctx=ServiceContext()
    start=time.monotonic()
    await ctx._init_mcp_components(True,OWNERS)
    manager,executor=ctx.tool_manager,ctx.tool_executor
    inv=executor.inventory()
    formal=None
    if "--formal" in sys.argv:
        from urllib.request import Request,urlopen
        request=Request(f"http://{cfg.llm_host}:{cfg.llm_port}/launcher/tool-inventory",
                        data=b"{}",headers={"Content-Type":"application/json"})
        with urlopen(request,timeout=45) as response:
            formal=json.load(response)
        assert formal["ok"] and formal["policy_digest"]==inv["policy_digest"]
        emit(formal_total=len(formal["tools"]),services={k:v["count"] for k,v in formal["services"].items()},
             confirmation=formal["confirmation_available"])
    emit(at=datetime.now().astimezone().isoformat(),cold_ms=round(1000*(time.monotonic()-start)),policy=inv["policy_digest"])
    async with MCPClient(ServerRegistry()) as direct, executor.turn_session():
        for owner in OWNERS:
            remote=await direct.discover_tools(owner)
            cached=manager.adapter.discovery_results[owner]
            assert remote.complete and cached.complete
            rows=[r for r in inv["tools"] if r["service"]==owner]
            assert len(rows)==len(remote.tools)
            assert remote.schema_digest==cached.schema_digest
            assert all(r["allowed"]==(r["model_exposed"] and ToolPolicy.load_default().check(r["name"],{}).allowed) for r in rows)
            if formal:
                by_name=lambda items:{r["name"]:r for r in items if r["service"]==owner}
                peer=formal["services"][owner]
                assert peer["connected"] and peer["schema_digest"]==remote.schema_digest
                assert by_name(rows)==by_name(formal["tools"])
                if "--gpt" in sys.argv:
                    declarations=json.loads(Path(sys.argv[sys.argv.index("--gpt")+1]).read_text(encoding="utf8"))
                    names={r["name"] for r in rows if r["model_exposed"]}
                    seen={k for k in declarations if k.startswith(owner+"::")}
                    unknown,changed=[],[]
                    for tool in remote.tools:
                        name=canonical_id(owner,tool.name)
                        if name not in seen:
                            continue
                        required=tool.inputSchema.get("required",[])
                        fields={k:k in required for k in tool.inputSchema.get("properties",{})}
                        if declarations[name] is None:
                            unknown.append(name)
                        elif fields!=declarations[name]:
                            changed.append(name)
                    emit(chatgpt=owner,matched=len(names&seen),only_host=sorted(names-seen),
                         only_connector=sorted(seen-names),top_fields_unknown=unknown,top_fields_differ=changed)
                emit(formal=owner,peer=peer["peer_name"],version=peer["peer_version"],
                     rows_digest=digest(by_name(rows)),hidden=[r["name"] for r in rows if not r["model_exposed"]])
            emit(owner=owner,total=len(rows),visible=sum(r["model_exposed"] for r in rows),
                 allowed=sum(r["allowed"] for r in rows),schema=remote.schema_digest,identical=True)
        async def pair(owner,wire,args):
            key=canonical_id(owner,wire)
            turn=ToolSelection(manager,"OpenAI")
            found=await turn.discover(dict(service=owner,load=[key]),executor._tool_policy)
            assert found["loaded"]==[key]
            alias=turn.descriptors()[-1]["function"]["name"]
            raw=await direct.call_tool(owner,wire,args)
            assert raw.result_received and not raw.is_error
            events=[e async for e in executor.execute_tools([dict(name=alias,id="sample",input=args)],"OpenAI",turn)]
            returned=ctx.mcp_client.last_call_result
            assert returned.canonical_tool_id==key and returned.result_received and not returned.is_error
            text=events[-1]["results"][0]["content"]
            obj=data(returned)
            fields=compare_fields(wire,obj)
            if owner=="project-workspace":
                other=data(raw)
                changed=[k for k in set(obj)|set(other) if obj.get(k)!=other.get(k)]
                stable=[k for k in obj if k not in changed]
                emit(changed=sorted(changed),stable=sorted(stable),projection=digest({k:obj[k] for k in stable}))
            emit(tool=key,args=digest(args),at=returned.completed_at,ms=round(returned.duration_seconds*1000),
                 direct_ms=round(raw.duration_seconds*1000),bytes=len(text.encode()),truncated="evidence incomplete" in text,
                 same=compare_fields(wire,data(raw))==fields,fields=digest(fields),count=len(fields.get("rows",[])),
                 more=fields.get("more"),contract=obj.get("contract_version"),status=obj.get("status") if wire==ASK else None)
            return obj
        await pair(OMI,ROSTER,{})
        page=await pair(OMI,LIST,PAGE)
        await pair(OMI,LIST,dict(PAGE,origin="OMI_SCREEN"))
        await pair(OMI,DETAIL,dict(id=page["items"][0]["creation_id"]))
        await pair(OMI,ASK,CACHE)
        for owner,wire in SHARED.items():
            try:
                await pair(owner,wire,{})
            except Exception as exc:
                emit(owner=owner,unverified=type(exc).__name__)


if __name__=="__main__":
    logger.remove()
    asyncio.run({"inspect":inspect,"compare":compare}[sys.argv[1]]())
