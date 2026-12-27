"""Read-only version and storage inventory. Unknown references stay protected."""
import json
import ctypes
import hashlib
import os
from pathlib import Path
import re
import stat
import sqlite3
import time
from collections import Counter

from .qt_web_release import RELEASE_PIN, OwnerBundlePin, VerifiedOwnerBundle, disk_pin, loaded_pin


def _reasons(name, loaded, rollback, candidate, references):
    reasons = []
    if candidate and name == candidate.fingerprint:
        reasons.append("pin")
    if name in loaded:
        reasons.append("loaded")
    if name in rollback:
        reasons.append("rollback")
    if name in references:
        reasons.append("reference")
    if not re.fullmatch("[a-f0-9]{64}",name):
        reasons.append("build")
    return reasons or ["review"]


def classify_bundle(name, loaded, rollback):
    return _reasons(name, loaded, rollback, RELEASE_PIN, ())[0]


def _legacy_payload(directory, entry, reason):
    """Check the historical payload without conferring release trust."""
    from .qt_web_host import AssetBundle
    entry["reviewEvidence"] = "invalid_payload"
    manifest = (directory / "candidate-manifest.json").read_bytes()
    bundle = AssetBundle(directory, manifest_bytes=manifest)
    expected = len(bundle.assets) + 1 + int(reason == "unsigned")
    if entry["count"] == expected:
        entry.update(manifestSha256=hashlib.sha256(manifest).hexdigest(),
                     reviewEvidence="payload_only_" + reason)


def _verify_version(directory, candidate, entry, loaded_bundle):
    """A historical self-signature proves consistency only, never adoption."""
    try:
        try:
            build = (directory / "owner-build.json").read_bytes()
        except FileNotFoundError:
            _legacy_payload(directory, entry, "missing_build")
            return "incomplete"
        record = json.loads(build)
        if "publicKey" not in record or "signature" not in record:
            _legacy_payload(directory, entry, "unsigned")
            return "invalid"
        pin = OwnerBundlePin(record["fingerprint"], record["manifestSha256"],
                             record["publicKey"], record["signature"])
        if pin.fingerprint != directory.name or record["lineage"]["contract"] != "kuro.qt.owner-build.v1":
            return "invalid"
        if candidate and pin.fingerprint == candidate.fingerprint and candidate != pin:
            return "pin_mismatch"
        verified = VerifiedOwnerBundle.load(directory, pin)
        if verified.build_sha256 != hashlib.sha256(build).hexdigest():
            return "build_changed"
        entry["manifestSha256"] = pin.manifest_sha256
        if loaded_bundle and loaded_bundle.fingerprint == directory.name and loaded_bundle != pin:
            return "loaded_pin_mismatch"
        return "source_verified" if pin == candidate else "self_signed"
    except FileNotFoundError:
        return "incomplete"
    except OSError:
        return "unreadable"
    except Exception:
        # A malformed or unverifiable historical build must not abort other owners.
        return "invalid"


def allocated(path,info):
    if os.name != "nt":
        return info.st_blocks*512
    high=ctypes.c_ulong()
    low=ctypes.windll.kernel32.GetCompressedFileSizeW(str(path),ctypes.byref(high)) & 0xffffffff
    return None if low==0xffffffff else (high.value<<32)+low


def inventory(scopes, *, previous=None, loaded=(), rollback=(), candidate=RELEASE_PIN, references=(),
              loaded_bundle=None):
    if loaded_bundle:
        loaded = (*loaded, loaded_bundle.fingerprint)
    seen=set()
    items={}
    gaps=[]
    totals={}
    versions={}
    started=time.time()
    for owner,base in scopes.items():
        root=Path(base).absolute()
        group=totals[owner]=dict(root=str(root),drive=root.drive,count=0,bytes=0,allocated=0,
                                 first=None,last=None,changed=0,delta=None,pending=0,review=0)
        gap_start=len(gaps)
        if owner == "qt":
            def version_record(name):
                if name not in versions:
                    versions[name] = dict(count=0, bytes=0, verification="missing",
                        reasons=_reasons(name, loaded, rollback, candidate, references))
                return versions[name]

            for name in (*loaded, *rollback, *references, *((candidate.fingerprint,) if candidate else ())):
                if re.fullmatch("[a-f0-9]{64}", name):
                    version_record(name)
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
                    if owner == "qt" and path.parent == root:
                        version_record(path.name)["verification"] = "pending"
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
                    name = path.relative_to(root).parts[0]
                    entry = version_record(name)
                    entry["count"] += 1
                    entry["bytes"] += info.st_size
                    reason = entry["reasons"][0]
                elif path.suffix==".lock":
                    reason="lock_not_liveness"
                elif owner=="spaces":
                    reason="unconfirmed" if any(x.startswith(".pending-") for x in path.parts) else "author"
                elif owner in ("parser","temp"):
                    reason="external_owner"
                action="review" if reason in ("review","unconfirmed") else "keep"
                op=hashlib.sha256(repr((str(path),version,action)).encode()).hexdigest()
                items[op]=dict(owner=owner,source=str(path),version=version,allocated=size,action=action,reason=reason,
                               destination=None,recovery=str(path),impact=0)
                if owner == "qt":
                    items[op].update(bundle=name, reasons=entry["reasons"])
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
        if owner == "qt":
            blocked = {Path(p).relative_to(root).parts[0] for p, _ in gaps[gap_start:] if Path(p) != root}
            for name, entry in versions.items():
                if "build" in entry["reasons"]:
                    entry["verification"] = "build"
                elif name in blocked:
                    entry["verification"] = "unreadable"
                elif entry["verification"] == "pending":
                    entry["verification"] = _verify_version(root / name, candidate, entry, loaded_bundle)
                if entry["reasons"] == ["review"]:
                    entry.setdefault("reviewEvidence", entry["verification"])
                # Historical verification defects are not unread file sizes.
                # Keep their review evidence without disabling capacity deltas.
                if (entry["verification"] not in ("build", "self_signed", "source_verified")
                        and entry["reasons"] != ["review"]):
                    gaps.append((str(root / name), "bundle_" + entry["verification"]))
            # Matching payloads can have different lineage and rollback obligations.
            # Keep every owner identity and count its physical files exactly once.
            matches = Counter(v["manifestSha256"] for v in versions.values() if "manifestSha256" in v)
            for entry in versions.values():
                if "manifestSha256" in entry:
                    entry["matchingPayloads"] = matches[entry["manifestSha256"]]
        group["gaps"]=len(gaps)-gap_start
        group["gapReasons"] = dict(Counter(reason for _, reason in gaps[gap_start:]))
        old=previous and previous["totals"].get(owner)
        if old and old["root"]==str(root):
            group["delta"]=group["bytes"]-old["bytes"]
            group["changedPerHour"]=group["changed"]*3600/max(.001,started-previous["at"])
    return dict(at=started,items=items,gaps=gaps,totals=totals,versions=versions)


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
    """Total persisted rows across states, not rates. Units by owner:
    work = jobs, receipts = requests (excluding erasures), spaces = lab-run
    commands, core = schedule notification deliveries.
    """
    from contextlib import closing
    from .data_snapshot import readonly
    if "work" not in groups:
        return
    work = cfg.agent_work_file
    sources = (
        (work, (
            ("work", "jobs", """SELECT count(CASE WHEN state='running' THEN 1 END),
                count(CASE WHEN state='blocked' THEN 1 END), count(*) FROM jobs"""),
            ("spaces", "lab-run", """SELECT
                count(CASE WHEN operation LIKE 'personal:%'
                    AND json_extract(result,'$.reason')='personal_result_unknown' THEN 1 END),
                count(CASE WHEN operation LIKE 'lab-run:%'
                    AND json_extract(result,'$.manifestHash') IS NULL THEN 1 END),
                count(CASE WHEN operation LIKE 'lab-run:%' THEN 1 END) FROM commands"""),
        )),
        (work.with_suffix(".workspace.sqlite3"), (
            ("receipts", "requests", """SELECT (SELECT count(*) FROM erasures)
                + count(CASE WHEN state='pending' THEN 1 END),
                count(CASE WHEN state='unknown' THEN 1 END), count(*) FROM requests"""),
        )),
        (cfg.root / "local_state/core/work.sqlite3", (
            ("core", "deliveries", """SELECT count(CASE WHEN state IN ('pending','leased') THEN 1 END),
                count(CASE WHEN state='unknown' THEN 1 END), count(*) FROM schedule_notification_deliveries"""),
        )),
    )
    for path, queries in sources:
        counts = {}
        try:
            with closing(readonly(path)) as db:
                db.execute("BEGIN")
                for owner, _, query in queries:
                    try:
                        counts[owner] = db.execute(query).fetchone()
                    except sqlite3.Error:
                        continue  # Preserve other owners if one table is unreadable.
        except (OSError, ValueError, sqlite3.Error):
            counts.clear()
        for owner, unit, _ in queries:
            group = groups[owner]
            group["workloadUnit"] = unit
            if not counts.get(owner):
                group.update(dbPending=None, dbReview=None, workload=None)
                group["gaps"] += 1
                continue
            pending, review, total = counts[owner]
            group.update(dbPending=pending, dbReview=review, workload=total)
            group["pending"] += pending
            group["review"] += review


def capacity(controller):
    """Run from the existing reconcile worker. Publish aggregates only."""
    from .config import agent_spaces_root
    cfg = controller.cfg
    life = getattr(controller, "lifecycle", None)
    boot = getattr(life, "boot_id", None)

    def stale():
        return (getattr(controller, "lifecycle", None) is not life
                or getattr(life, "boot_id", None) != boot or getattr(life, "closing", False) is True)

    now = int(time.time())
    if stale() or (getattr(controller, "_capacity_boot", boot) == boot
                   and now < getattr(controller, "_next_capacity", 0)):
        return
    controller._capacity_boot = boot
    controller._next_capacity = now + 3600
    previous = getattr(controller, "capacity_status", {})
    if previous.get("boot") != boot:
        previous = {}
    last_success = previous.get("lastSuccess")
    last_error = previous.get("lastError")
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
        proof = state/"restores.json"
        for path in (current, proof):
            if path.resolve() != path or (path.exists() and path.stat().st_nlink != 1):
                raise ValueError("redirected lifecycle file")
        old = json.loads(current.read_bytes()) if current.is_file() else None
        verified = json.loads(proof.read_bytes()) if proof.is_file() else {}
        if old:
            last_success = old.get("trend", {}).get("lastSuccess", last_success)
            last_error = last_error or old.get("lastError")
        pin = loaded_pin(controller)
        candidate = None
        source = cfg.root / "kuro_launcher/qt_web_release.py"
        if "qt" in roots:
            try:
                candidate = disk_pin(source.read_bytes())
            except (OSError, ValueError):
                pass
        report = inventory(roots, previous=old, loaded_bundle=pin,
                           candidate=candidate, rollback=verified.get("qtRollback", ()),
                           references=verified.get("qtReferences", ()))
        report.update(_previous=old, boot=boot,
                      recoveryAsOf=verified.get("at"), lastError=last_error)
        if "qt" in roots:
            for unknown, reason in ((not candidate, "disk_pin_unknown"), (not pin, "loaded_pin_unknown")):
                if unknown:
                    report["gaps"].append((str(roots["qt"]), reason))
                    report["totals"]["qt"]["gaps"] += 1
                    report["totals"]["qt"]["gapReasons"][reason] = 1
        groups = {k:dict(count=r["count"],bytes=r["bytes"],delta=r["delta"],drive=r["drive"],
                         filePending=r["pending"],fileReview=r["review"],
                         pending=r["pending"],review=r["review"],gaps=r["gaps"],
                         restore=verified.get("owners",{}).get(k,"unverified"))
                  for k,r in report["totals"].items()}
        if "qt" in groups:
            versions = report["versions"].values()
            evidence = Counter()
            for entry in versions:
                if "reviewEvidence" in entry and entry["reasons"] == ["review"]:
                    evidence[entry["reviewEvidence"]] += entry["count"]
            groups["qt"].update(
                reviewFilesByEvidence=dict(evidence),
                disk=candidate.fingerprint if candidate else None, loaded=pin.fingerprint if pin else None,
                diskManifest=candidate.manifest_sha256 if candidate else None,
                loadedManifest=pin.manifest_sha256 if pin else None, loadedBoot=report["boot"] if pin else None,
                verification=dict(Counter(v["verification"] for v in versions)),
                reasons=dict(Counter(reason for v in versions for reason in v["reasons"])))
        groups["receipts"]=dict(pending=0,review=0,gaps=0,restore=verified.get("owners",{}).get("receipts","unverified"))
        owner_counts(cfg,groups)
        gaps=sum(group["gaps"] for group in groups.values())
        report.update(groups=groups)
        from .data_snapshot import record_capacity
        if stale():
            return
        trend = record_capacity(state, report, groups)
        if stale():
            return
        if trend.get("state") == "failed":
            error = dict(at=trend.get("failedAt", now), reason=trend.get("reason", "unknown"))
            controller.capacity_status = dict(previous, boot=boot, state="failed", reason=error["reason"],
                next=controller._next_capacity, lastSuccess=last_success, lastError=error, trend=trend)
            return
        gaps = trend.get("gaps", gaps)
        controller.capacity_status = dict(state="partial" if gaps else "ready",
            recoveryAsOf=verified.get("at"),next=controller._next_capacity,last=now,gaps=gaps,groups=groups,
            scanId=trend.get("scanId"),boot=report["boot"],lastSuccess=trend.get("lastSuccess"),
            lastError=last_error,trend=trend)
    except Exception as exc:
        if stale():
            return
        error = dict(at=now, reason=type(exc).__name__)
        controller.capacity_status = dict(previous, boot=boot, state="failed", reason=error["reason"],
            next=controller._next_capacity, lastSuccess=last_success, lastError=error)
