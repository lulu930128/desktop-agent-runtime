"""Read-only version and storage inventory. Unknown references stay protected."""
import json
import ctypes
import hashlib
import os
from pathlib import Path
import re
import stat
import time

from .qt_web_release import RELEASE_PIN


def classify_bundle(name, loaded, rollback):
    if name == RELEASE_PIN.fingerprint:
        return "pin"
    if name in loaded:
        return "loaded"
    if name in rollback:
        return "rollback"
    if not re.fullmatch("[a-f0-9]{64}",name):
        return "build"
    return "review"


def allocated(path,info):
    if os.name != "nt":
        return info.st_blocks*512
    high=ctypes.c_ulong()
    low=ctypes.windll.kernel32.GetCompressedFileSizeW(str(path),ctypes.byref(high)) & 0xffffffff
    return None if low==0xffffffff else (high.value<<32)+low


def inventory(scopes, *, previous=None, loaded=(), rollback=()):
    seen=set()
    items={}
    gaps=[]
    totals={}
    started=time.time()
    for owner,base in scopes.items():
        root=Path(base).absolute()
        group=totals[owner]=dict(root=str(root),drive=root.drive,count=0,bytes=0,allocated=0,
                                 first=None,last=None,changed=0,delta=None,pending=0,review=0)
        gap_start=len(gaps)
        pending=[root]
        while pending:
            path=pending.pop()
            try:
                native=path
                if os.name=="nt" and len(str(path))>=248 and len(path.drive)==2:
                    native=Path("\\\\?\\"+str(path))
                info=native.lstat()
                if (getattr(info,"st_file_attributes",0)&stat.FILE_ATTRIBUTE_REPARSE_POINT
                        or native.is_symlink() or (path==root and path.resolve()!=root)):
                    gaps.append((str(path),"redirect"))
                    continue
                key=(info.st_dev,info.st_ino)
                if key in seen:
                    gaps.append((str(path),"duplicate"))
                    continue
                seen.add(key)
                if stat.S_ISDIR(info.st_mode):
                    pending.extend(path / name for name in os.listdir(native))
                    continue
                if not stat.S_ISREG(info.st_mode):
                    gaps.append((str(path),"special"))
                    continue
                size=allocated(native,info)
                if size is None:
                    gaps.append((str(path),"allocation_unknown"))
                version=[*key,info.st_size,info.st_mtime_ns]
                reason="owner_retained"
                if owner=="qt":
                    reason=classify_bundle(path.relative_to(root).parts[0],loaded,rollback)
                elif path.suffix==".lock":
                    reason="lock_not_liveness"
                elif owner=="spaces":
                    reason="unconfirmed" if any(x.startswith(".pending-") for x in path.parts) else "author"
                elif owner in ("parser","temp"):
                    reason="external_owner"
                action="review" if reason in ("review","unconfirmed") else "keep"
                op=hashlib.sha256(repr((str(path),version,action)).encode()).hexdigest()
                items[op]=dict(owner=owner,source=str(path),version=version,action=action,reason=reason,
                               destination=None,recovery=str(path),impact=0)
                group["count"]+=1
                if action=="review":
                    group["review"]+=1
                queued = path.suffix == ".json" and any(
                    x in {".index-pending",".append-pending",".formation-pending"} for x in path.parts)
                if path.suffix != ".lock" and (path.name.endswith(".pending") or queued
                        or any(x.startswith(".pending-") for x in path.parts)):
                    group["pending"]+=1
                group["bytes"]+=info.st_size
                group["allocated"]+=size or 0
                group["first"]=min(group["first"] or info.st_mtime,info.st_mtime)
                group["last"]=max(group["last"] or info.st_mtime,info.st_mtime)
                if previous and op not in previous["items"]:
                    group["changed"]+=1
            except OSError as exc:
                gaps.append((str(path),type(exc).__name__))
        group["gaps"]=len(gaps)-gap_start
        old=previous and previous["totals"].get(owner)
        if old and old["root"]==str(root):
            group["delta"]=group["bytes"]-old["bytes"]
            group["changedPerHour"]=group["changed"]*3600/max(.001,started-previous["at"])
    return dict(at=started,items=items,gaps=gaps,totals=totals)


def scopes(root, spaces, logs):
    vt=root/"Open-LLM-VTuber"
    return dict(qt=root/"assets/qt-owner", history=vt/"chat_history", memory=vt/"memories",
                models=vt/"models", cache=vt/"cache", debug=vt/"logs", localLogs=root/"launcher_logs",
                logs=logs, work=root/"local_state/agent-work",core=root/"local_state/core",
                rollback=root/"local_state/rollback", spaces=spaces, assets=root/"暫存區",
                datasets=root/"datasets", live2d=vt/"live2d-models", voices=root/"voices",
                parser=Path("C:/GPT_MCPtool/media_parser/.state"),temp=root/"temp",
                verification=Path("C:/work/engineering/desktop-agent-runtime/verification"))


def owner_counts(cfg, groups):
    from contextlib import closing
    from .data_snapshot import readonly
    if "work" not in groups:
        return
    sources = {
        "work": (cfg.agent_work_file, "SELECT count(*) FROM jobs WHERE state='running'",
                 "SELECT count(*) FROM jobs WHERE state='blocked'"),
        "receipts": (cfg.agent_work_file.with_suffix(".workspace.sqlite3"),
                     "SELECT (SELECT count(*) FROM erasures)+count(*) FROM requests WHERE state='pending'",
                     "SELECT count(*) FROM requests WHERE state='unknown'"),
        "spaces": (cfg.agent_work_file, "SELECT count(*) FROM commands WHERE operation LIKE 'personal:%' AND json_extract(result,'$.reason')='personal_result_unknown'",
                   "SELECT count(*) FROM commands WHERE operation LIKE 'lab-run:%' AND json_extract(result,'$.manifestHash') IS NULL"),
        "core": (cfg.root/"local_state/core/work.sqlite3",
                 "SELECT count(*) FROM schedule_notification_deliveries WHERE state IN ('pending','leased')",
                 "SELECT count(*) FROM schedule_notification_deliveries WHERE state='unknown'"),
    }
    for owner,(path,pending,review) in sources.items():
        group=groups[owner]
        try:
            with closing(readonly(path)) as db:
                db.execute("BEGIN")
                group["pending"]+=db.execute(pending).fetchone()[0]
                group["review"]+=db.execute(review).fetchone()[0]
        except Exception:
            group["gaps"]+=1


def capacity(controller):
    """Run from the existing reconcile worker. Publish aggregates only."""
    from .config import agent_spaces_root
    cfg = controller.cfg
    now = int(time.time())
    if now < getattr(controller, "_next_capacity", 0):
        return
    controller._next_capacity = now + 3600
    try:
        roots = scopes(cfg.root,agent_spaces_root(cfg.config_path,cfg.root,os.environ),cfg.logs_dir)
        # Shared temp and engineering archives are inspected by explicit audit only.
        for owner in ("temp","verification","parser","assets","datasets","voices"):
            roots.pop(owner,None)
        state = cfg.root / "local_state/lifecycle"
        state.mkdir(parents=True,exist_ok=True)
        if state.resolve()!=state:
            raise ValueError("redirected lifecycle state")
        current = state/"inventory.json"
        old = json.loads(current.read_bytes()) if current.is_file() else None
        proof = state/"restores.json"
        verified = json.loads(proof.read_bytes()) if proof.is_file() else {}
        report = inventory(roots,previous=old,rollback=verified.get("qtRollback",()))
        from tempfile import NamedTemporaryFile
        with NamedTemporaryFile("w",dir=state,delete=False,encoding="utf8") as f:
            json.dump(report,f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name,current)
        groups = {k:dict(count=r["count"],bytes=r["bytes"],delta=r["delta"],drive=r["drive"],
                         pending=r["pending"],review=r["review"],gaps=r["gaps"],
                         restore=verified.get("owners",{}).get(k,"unverified"))
                  for k,r in report["totals"].items()}
        groups["receipts"]=dict(pending=0,review=0,gaps=0,restore=verified.get("owners",{}).get("receipts","unverified"))
        owner_counts(cfg,groups)
        gaps=sum(group["gaps"] for group in groups.values())
        controller.capacity_status = dict(state="partial" if gaps else "ready",
            recoveryAsOf=verified.get("at"),next=controller._next_capacity,last=now,gaps=gaps,groups=groups)
    except Exception as exc:
        controller.capacity_status = dict(state="failed",reason=type(exc).__name__,next=controller._next_capacity)
