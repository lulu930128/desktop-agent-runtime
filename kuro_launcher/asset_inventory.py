"""Read-only version and storage inventory. Unknown references stay protected."""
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
                                 first=None,last=None,changed=0,delta=None)
        pending=[root]
        while pending:
            path=pending.pop()
            try:
                info=path.lstat()
                if (getattr(info,"st_file_attributes",0)&stat.FILE_ATTRIBUTE_REPARSE_POINT
                        or path.is_symlink() or (path==root and path.resolve()!=root)):
                    gaps.append((str(path),"redirect"))
                    continue
                key=(info.st_dev,info.st_ino)
                if key in seen:
                    gaps.append((str(path),"duplicate"))
                    continue
                seen.add(key)
                if path.is_dir():
                    pending.extend(path.iterdir())
                    continue
                if not stat.S_ISREG(info.st_mode):
                    gaps.append((str(path),"special"))
                    continue
                size=allocated(path,info)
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
                group["bytes"]+=info.st_size
                group["allocated"]+=size or 0
                group["first"]=min(group["first"] or info.st_mtime,info.st_mtime)
                group["last"]=max(group["last"] or info.st_mtime,info.st_mtime)
                if previous and op not in previous["items"]:
                    group["changed"]+=1
            except OSError as exc:
                gaps.append((str(path),type(exc).__name__))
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
            roots.pop(owner)
        report = inventory(roots,previous=getattr(controller,"_capacity_report",None))
        controller._capacity_report = report
        groups = {k:dict(count=r["count"],bytes=r["bytes"],delta=r["delta"],drive=r["drive"])
                  for k,r in report["totals"].items()}
        controller.capacity_status = dict(state="partial" if report["gaps"] else "ready",
            next=controller._next_capacity,last=now,gaps=len(report["gaps"]),groups=groups)
    except Exception as exc:
        controller.capacity_status = dict(state="failed",reason=type(exc).__name__,next=controller._next_capacity)
