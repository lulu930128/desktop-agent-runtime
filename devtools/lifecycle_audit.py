"""Local read-only lifecycle report. No Journal construction, playback or delivery."""
from collections import Counter
from contextlib import closing
from pathlib import Path
import json
import os
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"Open-LLM-VTuber/src")]
from kuro_launcher.config import load_config,agent_spaces_root
from kuro_launcher.data_snapshot import readonly,inspect,STORES
from kuro_launcher.log_lifecycle import maintain
from open_llm_vtuber.agent_workspace import lab_manifest,lab_runner,receipts
from open_llm_vtuber import event_append


def publications(db):
    result=Counter()
    for raw, in db.execute("SELECT result FROM commands WHERE operation LIKE 'lab-run:%'"):
        ref=json.loads(raw)
        if not ref.get("manifestHash"):
            result["legacyOrUnconfirmed"]+=1
            continue
        try:
            with lab_runner.project_folder(ref["actor"],ref["project"]) as folder:
                state=lab_manifest.reconcile(folder,ref["run"],ref["actor"],ref["project"],ref["manifestHash"])
        except (ValueError,OSError,KeyError):
            state="unconfirmed"
        result[state]+=1
    return dict(result)


def histories(vt,actors):
    report={}
    with closing(readonly(vt/"memories/conversation_history.sqlite3")) as db:
        for actor in actors:
            folder=vt/"chat_history"/actor
            ids={p.stem for p in folder.glob("*.json")}
            known={r[0] for r in db.execute("SELECT history_uid FROM history_sources WHERE conf_uid=?",(actor,))}
            events=list(folder.glob("*.events.jsonl"))
            for p in events:
                event_append.validate(p)
            report[actor]=dict(files=len(ids),missing=len(ids-known),stale=len(known-ids),events=len(events),
                orphanEvents=sum(p.with_suffix("").stem not in ids for p in events),
                pending=sum(1 for pattern in ("*.pending",".formation-pending/*.json",
                    ".append-pending/*.json",".index-pending/*.json") for _ in folder.glob(pattern)))
    return report


def audit(root):
    cfg=load_config(root/"kuro_launcher.settings.yaml")
    os.environ["KURO_AGENT_SPACES_ROOT"]=str(agent_spaces_root(cfg.config_path,root,os.environ))
    actors=("kuro_01","yumi_01")
    report=dict(history=histories(cfg.open_llm_dir,actors),logs=maintain(cfg))
    refs=set()
    for key in STORES:
        with closing(readonly(root/"local_state"/key)) as db:
            db.execute("BEGIN")
            report[key]=inspect(db,key)
            if "requests" in report[key]["counts"]:
                continue
            if "jobs" in report[key]["counts"]:
                report["publications"]=publications(db)
            for line in db.iterdump():
                refs.update(re.findall("[a-f0-9-]{36}",line))
    with closing(readonly(cfg.agent_work_file.with_suffix(".workspace.sqlite3"))) as db:
        report["ack"]=receipts.observation_plan(db,actors,refs)["counts"]
        report["missingBindings"]=sum(not (cfg.open_llm_dir/"chat_history"/actor/(uid+".json")).is_file()
            for actor,uid in db.execute("SELECT actor,history FROM bindings"))
        report["pendingErasures"]=db.execute("SELECT count(*) FROM erasures").fetchone()[0]
    return report


def recheck(directory):
    """Read-only validation of the recovery receipt, never replay a mutation."""
    from hashlib import sha256
    directory=directory.resolve(strict=True)
    counts=Counter()
    operations=set()
    approved=json.loads((directory/"ack-plan.json").read_bytes())
    with closing(readonly(directory/"stopped/restore/workspace.workspace.sqlite3")) as db:
        original=receipts.observation_plan(db,("kuro_01","yumi_01"))["candidates"]
        if any(original.get(k)!=v for k,v in approved.items()):
            raise ValueError("approval mismatch")
    cfg=load_config(ROOT/"kuro_launcher.settings.yaml")
    with closing(readonly(cfg.agent_work_file.with_suffix(".workspace.sqlite3"))) as db:
        current={r[0] for r in db.execute("SELECT id FROM requests")}
    for line in (directory/"operations.jsonl").read_bytes().splitlines():
        row=json.loads(line)
        key=row.pop("id")
        if sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()!=key or key in operations:
            raise ValueError("operation identity mismatch")
        operations.add(key)
        if row["action"]=="retire":
            valid=row["operation"] in approved and row["operation"] not in current
        else:
            path=Path(row.get("destination",row["source"])).resolve(strict=True)
            if not (path.is_relative_to(directory) or path.is_relative_to(cfg.logs_dir)):
                raise ValueError("receipt outside recovery roots")
            valid=sha256(path.read_bytes()).hexdigest()==row["sha256"]
        counts[row["action"] if valid else "conflict"]+=1
    if counts["retire"]!=len(approved):
        raise ValueError("incomplete retirement proof")
    return dict(counts)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--recheck",type=Path)
    args=parser.parse_args()
    report=audit(ROOT)
    if args.recheck:
        report["recheck"]=recheck(args.recheck)
    print(json.dumps(report))
    if report.get("recheck",{}).get("conflict"):
        raise SystemExit(1)
