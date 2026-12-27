"""Local read-only lifecycle report. No Journal construction, playback or delivery."""
from collections import Counter
from contextlib import ExitStack, closing
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"Open-LLM-VTuber/src")]
from kuro_launcher.config import load_config,agent_spaces_root
from kuro_launcher.agent_work_contract import SPACE_ACTORS
from kuro_launcher.asset_inventory import inventory
from kuro_launcher.data_snapshot import readonly,inspect,STORES
from kuro_launcher.log_lifecycle import maintain
from open_llm_vtuber.agent_workspace import lab_manifest,lab_runner,receipts,space_files
from open_llm_vtuber.agent_workspace.records import WorkError
from open_llm_vtuber import event_append


def _proof(folder, ref, row, receipt):
    actor, project, run = ref["actor"], ref["project"], ref["run"]
    digest = ref["manifestHash"]
    state = lab_manifest.reconcile(folder, run, actor, project, digest)
    row.update(state=state, run=run, manifestHash=digest)
    if state != "published":
        row["issues"].append(state)
        return
    # Re-pin and authenticate provenance against the same original checkpoint.
    with ExitStack() as stack:
        runs = space_files._walk(stack, folder, ("Runs",))
        path = stack.enter_context(space_files._pin(runs / (".manifest-" + run + ".json")))
        space_files._regular(path)
        raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise WorkError("manifest_changed")
    data = json.loads(raw)
    outputs = {item["path"]: item["sha256"] for item in data["outputs"]}
    row.update(artifactCount=len(outputs), previous=data["previous"])
    if (data["version"] != 1 or data["operation"] != row["operation"]
            or data["job"] != ref["job"] or len(outputs) != len(data["outputs"])
            or not outputs or len(outputs) != ref["artifactCount"]):
        row["issues"].append("checkpoint_conflict")
    if (receipt.get("ok") is not True or receipt.get("manifestHash") != digest
            or receipt.get("artifactCount") != len(outputs)
            or receipt.get("outputs") != f"Projects/{project}/Runs/{run}"):
        row["issues"].append("publication_receipt_mismatch")
    previous_inputs = {k.removeprefix("previous/"): v for k,v in data["inputs"].items()
                       if k.startswith("previous/")}
    return outputs, previous_inputs


def publication_evidence(db):
    """Read the same pair as Journal.reconcile_lab without startup or finish_personal."""
    rows = []
    versions = {}
    links = []
    for key, digest, raw, personal_digest, result in db.execute("""
            SELECT l.operation,l.digest,l.result,p.digest,p.result FROM commands l
            LEFT JOIN commands p ON p.operation='personal:' || substr(l.operation,9)
            WHERE l.operation LIKE 'lab-run:%' ORDER BY l.operation"""):
        suffix = key.partition(":")[2]
        issues = []
        row = dict(index=key, operation="personal:"+suffix, state="unconfirmed",
                   issues=issues, decision="review", previous="unknown", artifactCount=None)
        rows.append(row)
        try:
            ref = json.loads(raw)
            receipt = json.loads(result) if result is not None else {}
            if not isinstance(ref, dict) or not isinstance(receipt, dict):
                raise WorkError("invalid_receipt")
            if result is None:
                issues.append("missing_receipt")
            if digest != suffix or personal_digest != suffix or not re.fullmatch("[0-9a-f]{64}", suffix):
                issues.append("operation_conflict")
            reason = receipt.get("reason")
            if reason in ("lab_unavailable_or_invalid_project", "personal_result_unknown"):
                row["reason"] = reason
            row["receiptOk"] = receipt.get("ok") is True
            actor, project = ref["actor"], ref["project"]
            if actor not in SPACE_ACTORS or not isinstance(project, str) or not isinstance(ref["job"],str):
                raise WorkError("invalid_reference")
            row.update(actor=actor, projectHash=sha256(project.encode()).hexdigest(),
                       job=ref["job"], seq=ref["seq"])
            if type(ref["seq"]) is not int or not db.execute("""
                    SELECT 1 FROM steps JOIN jobs ON steps.job=jobs.id
                    WHERE job=? AND seq=? AND actor=?""", (ref["job"],ref["seq"],actor)).fetchone():
                issues.append("job_step_conflict")
            if not ref.get("manifestHash"):
                row["state"] = "legacyOrUnconfirmed"
                # A terminal failure is recoverable as a receipt only. Neither an
                # absent project nor a missing checkpoint proves that outcome.
                if (not issues and set(ref) == {"job", "seq", "actor", "project"}
                        and receipt.get("ok") is False and set(receipt) == {"ok", "reason"}
                        and reason == "lab_unavailable_or_invalid_project"):
                    row["confirmedFailure"] = True
                issues.append("missing_checkpoint")
            with lab_runner.project_folder(actor, project) as folder:
                row["projectVerified"] = True
                if not ref.get("manifestHash"):
                    continue
                proof = _proof(folder,ref,row,receipt)
                if proof:
                    outputs, inputs = proof
                    identity = (actor,project,ref["run"])
                    if identity in versions:
                        versions[identity][0]["issues"].append("duplicate_run")
                        issues.append("duplicate_run")
                    versions[identity] = row, outputs
                    links.append((row,(actor,project,row["previous"]),inputs))
        except WorkError as exc:
            issues.append(str(exc))
        except (ValueError,OSError,KeyError,TypeError,AttributeError) as exc:
            issues.append(type(exc).__name__)
    for row, previous, inputs in sorted(links,key=lambda link: link[0]["run"]):
        name = previous[-1]
        if name is None:
            if inputs:
                row["issues"].append("unexpected_previous")
        elif (not isinstance(name,str) or name >= row["run"] or previous not in versions
              or versions[previous][1] != inputs or versions[previous][0]["issues"]):
            row["issues"].append("previous_unconfirmed")
        if not row["issues"]:
            row["decision"] = "keep"
    return rows


def publications(db):
    return dict(Counter(item["state"] for item in publication_evidence(db)))


def temp_exclusions(root):
    """Inspect the inventory owner's exclusions. Never stat or resolve a link target."""
    base = root.absolute() / "temp"
    report = inventory({"temp": base})
    exclusions = []
    for source, reason in report["gaps"]:
        path = Path(source)
        rel = path.relative_to(base)
        row = dict(path=str(rel), reason=reason, decision="retain", owner="ProjectTestTemp",
                   run=rel.parts[0] if rel.parts else None, countedViaLink=False)
        exclusions.append(row)
        if reason != "redirect" or path == base:
            continue
        try:
            with ExitStack() as stack:
                for parent in reversed(path.parents):
                    stack.enter_context(space_files._pin(parent))
                raw = os.readlink(path)
            target = Path(os.path.normpath(path.parent / raw.removeprefix("\\\\?\\")))
            if not target.is_relative_to(base):
                row["boundary"] = "outside_or_unknown"
                continue
            row.update(target=str(target.relative_to(base)), boundary="other_run")
            if target.is_relative_to(base / row["run"]):
                row["boundary"] = "same_run"
                actors = set(SPACE_ACTORS.values())
                if (path.name == "other" and path.parent.parent == target.parent
                        and {path.parent.name,target.name} == actors):
                    row["pattern"] = "test_personal_tool_contract.test_paired_stdio"
        except (OSError,ValueError) as exc:
            row.update(boundary="unknown", error=type(exc).__name__)
    return dict(at=report["at"], totals=report["totals"]["temp"], exclusions=exclusions)


def retention_audit(root):
    cfg = load_config(root / "kuro_launcher.settings.yaml")
    os.environ["KURO_AGENT_SPACES_ROOT"] = str(agent_spaces_root(cfg.config_path,root,os.environ))
    started = time.time()
    with closing(readonly(cfg.agent_work_file)) as db:
        db.execute("BEGIN")
        evidence = publication_evidence(db)
    temp = temp_exclusions(root)
    return dict(started=started, finished=time.time(), publicationEvidence=evidence, temp=temp)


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
                evidence = publication_evidence(db)
                report["publicationEvidence"] = evidence
                report["publications"] = dict(Counter(item["state"] for item in evidence))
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


def _read_consumers(root):
    """CLI process only. Rebuild disposable indexes away from the inert restore."""
    from datetime import date, timedelta
    from kuro_core.schedule_store import ScheduleStore
    from open_llm_vtuber import chat_history_manager as history
    from open_llm_vtuber.character_memory_repository import CharacterMemoryRepository, SharedNamespace
    vt = root / "Open-LLM-VTuber"
    previous = Path.cwd()
    memory_root = vt / "memories"
    os.environ["KURO_MEMORY_ROOT"] = str(memory_root)
    repo = CharacterMemoryRepository(root=memory_root)
    actors = {}
    try:
        os.chdir(vt)
        for actor in SPACE_ACTORS:
            present = repo.store_path(actor).is_file()
            sample = actors[actor] = dict(histories=0, pages=0, rows=0, events=0,
                                          memoryEntries=len(repo.load(actor)["entries"]) if present else None)
            for path in (vt / "chat_history" / actor).glob("*.json"):
                rows = [row for row in history.get_history_timeline(actor, path.stem, limit=None, strict=True)
                        if row["role"] != "episode"]
                sample["histories"] += 1
                sample["rows"] += len(rows)
                sample["events"] += sum(r["role"] == "event" for r in rows)
                page = history.get_history_page(actor, path.stem, page=0, revision="", query="")
                end = len(rows)
                for index in range(page["last"] + 1):
                    if index:
                        page = history.get_history_page(actor, path.stem, page=index,
                                                        revision=page["revision"], query="")
                    if page.get("changed") or page["total"] != len(rows) or page["end"] != end:
                        raise ValueError("unstable history page")
                    end -= len(page["rows"])
                    for n, displayed in enumerate(page["rows"], end):
                        if (displayed["number"] != n + 1 or displayed["role"] != rows[n]["role"]
                                or displayed["content"] != rows[n].get("content", "")
                                or displayed["timestamp"] != rows[n].get("timestamp")):
                            raise ValueError("restored timeline mismatch")
                    sample["pages"] += 1
                if end:
                    raise ValueError("incomplete restored timeline")
        shared = 0
        for path in (memory_root / "shared").rglob("long_term.json"):
            repo.load(SharedNamespace(path.parent.relative_to(memory_root).as_posix()))
            shared += 1
    finally:
        os.chdir(previous)
    core = root / "local_state/core/work.sqlite3"
    with closing(readonly(core)) as db:
        day = db.execute("""SELECT min(original_date) FROM schedule_occurrences
                            WHERE cancelled=0 AND reason IS NULL""").fetchone()[0]
    start = date.fromisoformat(day) if day else date.today()
    view = ScheduleStore(core).view(start.isoformat(), (start + timedelta(days=1)).isoformat(), "Asia/Taipei")
    return dict(actors=actors, sharedStores=shared, scheduleSample=len(view["items"]), coverage=view["coverage"])


def _asset_reader(root, characters, spaces):
    """Bind this offline CLI process to an explicit asset tree, including on readback."""
    from types import SimpleNamespace
    from kuro_launcher.qt_controller import QtLauncherController
    from kuro_launcher.recovery_set import OwnerAssets
    os.environ["KURO_AGENT_SPACES_ROOT"] = str(spaces.absolute())
    reader = SimpleNamespace(cfg=SimpleNamespace(characters_dir=characters.absolute()), log=lambda message: None)
    records = QtLauncherController._load_character_records(reader)
    actors = tuple(c for c in records.values() if c.conf_uid in SPACE_ACTORS)
    return OwnerAssets(root.absolute(), actors, publication_evidence)


def recovery(args, parser):
    """Explicit offline command. Do not fall through to the live audit."""
    from kuro_launcher import recovery_set
    if not args.set_dir:
        parser.error("--set-dir required")
    if args.recovery == "check":
        if args.into or args.from_root or not os.environ.get("PROJECT_TEST_TEMP"):
            parser.error("check runs in ProjectTestTemp without --into or --from-root")
    elif args.recovery in ("restore", "assets"):
        if not args.into or args.from_root:
            parser.error("restore requires --into NEW_DIRECTORY only")
    elif not args.from_root or args.into:
        parser.error("specify --from-root explicitly")
    assets = None
    if any((args.assets_root, args.characters, args.spaces)) or args.recovery == "assets":
        if not all((args.assets_root, args.characters, args.spaces)):
            parser.error("use --assets-root, --characters and --spaces together")
        assets = _asset_reader(args.assets_root, args.characters, args.spaces)
    if args.recovery == "delta":
        report = recovery_set.post_backup_delta(args.set_dir, args.from_root, assets=assets)
        if args.delta_proof:
            if args.delta_proof.resolve() != args.delta_proof.absolute():
                parser.error("redirected proof path")
            recovery_set._write(args.delta_proof, report)
        for store in report["stores"].values():
            for name, changes in store["operations"].items():
                store["operations"][name] = {kind:len(rows) for kind,rows in changes.items()}
        return report

    if args.recovery == "assets":
        result = recovery_set.restore_separate_assets(args.set_dir, args.into, assets=assets)
        folder, record, _ = recovery_set._selected(args.set_dir)
        work = folder / "stores" / Path(recovery_set.WORK).name
        staged = _asset_reader(args.into, args.into / "characters", args.into / "AgentSpaces")
        if recovery_set._evidence(staged, work, expected=record["assets"]) != record["assets"]:
            raise ValueError("restored owner evidence mismatch")
        result["assetReadback"] = staged.evidence(work)["publications"]
        return result
    if args.recovery == "restore":
        return recovery_set.restore_recovery_set(args.set_dir, args.into, assets=assets)
    if args.recovery == "check":
        import tempfile
        with tempfile.TemporaryDirectory(dir=os.environ["PROJECT_TEST_TEMP"]) as tmp:
            scratch = Path(tmp) / "readback"
            result = recovery_set.restore_recovery_set(args.set_dir, scratch, assets=assets)
            if result["restoredAssets"]:
                staged = _asset_reader(scratch, scratch / "characters", scratch / "AgentSpaces")
                work = scratch / "local_state" / recovery_set.WORK
                _, record, _ = recovery_set._selected(args.set_dir)
                if recovery_set._evidence(staged, work, expected=record["assets"]) != record["assets"]:
                    result["issues"].append("asset-readback-mismatch")
            result["consumers"] = checks = _read_consumers(scratch)
            for actor, sample in checks["actors"].items():
                if not sample["histories"] or sample["memoryEntries"] is None:
                    result["issues"].append("missing-consumer-input/" + actor)
            return result
    receipt = recovery_set.create_recovery_set(args.from_root, args.set_dir, assets=assets,
                                               resume=args.recovery == "resume")
    return {k: receipt.get(k) for k in ("status", "selected", "resume", "dispatch")}


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--recheck",type=Path)
    mode.add_argument("--retention-only",action="store_true")
    mode.add_argument("--verify-capacity", type=Path, metavar="LIFECYCLE_DIRECTORY")
    mode.add_argument("--recovery", choices=("create", "resume", "restore", "check", "delta", "assets"),
                      help="offline only, use an isolated or quiesced source (History may recover intents)")
    parser.add_argument("--set-dir", type=Path)
    parser.add_argument("--from-root", type=Path)
    parser.add_argument("--into", type=Path)
    parser.add_argument("--assets-root", type=Path)
    parser.add_argument("--characters", type=Path)
    parser.add_argument("--spaces", type=Path)
    parser.add_argument("--delta-proof", type=Path, help="new private receipt with operation IDs")
    args=parser.parse_args()
    if args.delta_proof and args.recovery != "delta":
        parser.error("--delta-proof is for --recovery delta")
    if args.recovery:
        report = recovery(args, parser)
        print(json.dumps(report))
        raise SystemExit(2 if report.get("resume") else 3 if args.recovery == "check" and report["issues"] else 0)
    if any((args.set_dir, args.from_root, args.into, args.assets_root, args.characters, args.spaces)):
        parser.error("missing --recovery")
    if args.verify_capacity:
        from kuro_launcher.capacity_trend import verify_history
        print(json.dumps(verify_history(args.verify_capacity)))
        raise SystemExit(0)
    report=retention_audit(ROOT) if args.retention_only else audit(ROOT)
    if args.recheck:
        report["recheck"]=recheck(args.recheck)
    print(json.dumps(report))
    if report.get("recheck",{}).get("conflict"):
        raise SystemExit(1)
