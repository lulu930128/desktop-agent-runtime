"""Private scan history. inventory.json is the sole commit point.

Archive the previous committed summary before replacing inventory. A crash can
leave that scan in both places, never a speculative scan in the archive.
"""
from collections import defaultdict
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import time
from uuid import uuid4


def _json(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode("ascii")


def _plain(path):
    if path.resolve() != path.absolute() or (path.exists() and path.stat().st_nlink != 1):
        raise ValueError("redirected lifecycle file")


def _publish(path, payload):
    # Interrupted temporary files are counted by the next scan, never replayed.
    with NamedTemporaryFile(dir=path.parent, prefix=".scan-", delete=False) as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def _day_file(state, stamp):
    day = datetime.fromtimestamp(stamp, timezone.utc).date()
    path = state / f"capacity-{day}.json.gz"
    _plain(path)
    return path


def _archive(state, previous):
    path = _day_file(state, previous["startedAt"])
    records = json.loads(gzip.decompress(path.read_bytes())) if path.exists() else {}
    key = previous["scanId"]
    if key in records:
        if records[key] != previous:
            raise ValueError("scan conflict")
        return
    records[key] = previous
    _publish(path, gzip.compress(_json(records), compresslevel=6))


def verify_history(state):
    """Follow the committed chain only. Hold one compressed day at a time."""
    current = state / "inventory.json"
    _plain(current)
    report = json.loads(current.read_bytes())
    scan = report.get("trend")
    if not scan:
        return dict(state="legacy", scans=0)
    files = _index(report)
    for name, totals in report["totals"].items():
        row = scan["owners"][name]
        if row["rootId"] != sha256(totals["root"].encode()).hexdigest():
            raise ValueError("capacity root mismatch")
        if row["unread"]:
            continue
        values = files[name].values()
        if (len(values) != row["count"] or sum(v[1] for v in values) != row["bytes"]
                or (all(v[3] is not None for v in values) and sum(v[3] for v in values) != row["allocated"])
                or any(row[field] != totals[field] for field in ("count", "bytes", "allocated"))):
            raise ValueError("capacity detail mismatch")
    result = dict(state="verified", latest=scan["scanId"], scans=0, partial=0, compared=0)
    loaded = None
    seen = set()
    days = set()
    while True:
        if scan["scanId"] in seen:
            raise ValueError("capacity cycle")
        seen.add(scan["scanId"])
        days.add(datetime.fromtimestamp(scan["startedAt"]).date())
        result["scans"] += 1
        result["partial"] += int(bool(scan["gaps"]))
        if not scan["previous"]:
            result["since"] = scan["startedAt"]
            result["localDays"] = len(days)
            return result
        path = _day_file(state, scan["previousAt"])
        if path != loaded:
            records = json.loads(gzip.decompress(path.read_bytes()))
            loaded = path
        previous = records[scan["previous"]]
        if previous["scanId"] != scan["previous"] or sha256(_json(previous)).hexdigest() != scan["previousHash"]:
            raise ValueError("capacity chain mismatch")
        for name, row in scan["owners"].items():
            diff = row.get("changes")
            if not diff:
                continue
            prior = previous["owners"][name]
            if (prior["rootId"] != row["rootId"] or previous["scopeVersion"] != scan["scopeVersion"]
                    or prior["count"] + diff["added"] - diff["removed"] != row["count"]
                    or prior["bytes"] + diff["addedBytes"] - diff["removedBytes"] + diff["rewriteDelta"] != row["bytes"]
                    or prior["allocated"] + diff["allocatedDelta"] != row["allocated"]
                    or ("addedAllocated" in diff and diff["addedAllocated"] - diff["removedAllocated"]
                        + diff["retainedAllocatedDelta"] != diff["allocatedDelta"])
                    or prior["bytes"] + diff["bytesDelta"] != row["bytes"]
                    or prior["count"] + diff["countDelta"] != row["count"]):
                raise ValueError("capacity totals mismatch")
            result["compared"] += 1
        scan = previous


def _index(report):
    owners = defaultdict(dict)
    for item in report["items"].values():
        device, inode, size, modified = item["version"][:4]
        # Detection is metadata-based. Never infer a move from size alone.
        key = (device, inode) if inode else item["source"]
        files = owners[item["owner"]]
        if key in files:
            raise ValueError("ambiguous file identity")
        files[key] = (item["source"], size, modified, item.get("allocated"))
    return owners


def _changes(before, after, old, current):
    added, removed = after.keys() - before.keys(), before.keys() - after.keys()
    renamed = rewritten = rewrite_bytes = allocation_delta = 0
    known = all(v[3] is not None for files in (before, after) for v in files.values())
    for key in before.keys() & after.keys():
        a, b = before[key], after[key]
        renamed += a[0] != b[0]
        rewritten += a[1:3] != b[1:3]
        rewrite_bytes += b[1] - a[1]
        if known:
            allocation_delta += b[3] - a[3]
    increase = sum(after[k][1] for k in added)
    decrease = sum(before[k][1] for k in removed)
    delta = increase - decrease + rewrite_bytes
    allocated = current["allocated"] - old["allocated"]
    changes = dict(added=len(added), removed=len(removed), renamed=renamed, rewritten=rewritten,
                   addedBytes=increase, removedBytes=decrease, rewriteDelta=rewrite_bytes,
                   countDelta=len(added)-len(removed), bytesDelta=delta, allocatedDelta=allocated)
    if known:
        plus = sum(after[k][3] for k in added)
        minus = sum(before[k][3] for k in removed)
        changes.update(addedAllocated=plus, removedAllocated=minus, retainedAllocatedDelta=allocation_delta)
        if allocated != plus - minus + allocation_delta:
            raise ValueError("allocation mismatch")
    if old["count"] + changes["countDelta"] != current["count"] or old["bytes"] + delta != current["bytes"]:
        raise ValueError("inventory mismatch")
    return changes


def _lifecycle(state):
    # Reuse the inventory walk (including long-path and reparse protections).
    # Only scalar totals survive. No snapshot contents or report paths recurse.
    from .asset_inventory import inventory
    sample = inventory({"lifecycle": state})
    row = sample["totals"]["lifecycle"]
    buckets = {}
    for item in sample["items"].values():
        path = Path(item["source"])
        kind = ("interrupted" if path.name.startswith(".scan-") else
                "reports" if path.name == "inventory.json" or path.name.startswith("capacity-") else
                "snapshots" if path.suffix in {".sqlite3", ".zip", ".bak"} else
                "receipts" if path.suffix in {".json", ".jsonl"} else "other")
        bucket = buckets.setdefault(kind, dict(count=0, bytes=0))
        bucket["count"] += 1
        bucket["bytes"] += item["version"][2]
    return dict(beforePublish=True, observed=buckets, gaps=row["gaps"],
                allocated=None if row["gaps"] else row["allocated"])


def _backfill(state, previous):
    """Consume only complete verified owner receipts. Do not infer cross-drive moves."""
    from .log_lifecycle import receipt_row
    path = state / "logs.jsonl"
    cursor = previous.get("cursor")
    result = dict(cursor=cursor, verified=0, bytes=0, gaps=0, baseline=not previous)
    try:
        _plain(path)
        if not path.exists():
            result["gaps"] = int(cursor is not None)
            return result
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            identity = [info.st_dev, info.st_ino]
            if cursor:
                if cursor[:2] != identity or cursor[2] > info.st_size:
                    result["gaps"] += 1
                    result["baseline"] = True
                else:
                    stream.seek(cursor[2])
            result["cursor"] = [*identity, stream.tell()]
            while stream.tell() < info.st_size:
                line = stream.readline(info.st_size - stream.tell())
                if not line.endswith(b"\n"):
                    result["gaps"] += 1
                    break
                result["cursor"][2] = stream.tell()
                try:
                    row = receipt_row(line, metrics_only=True)
                    if row["reason"] == "backfill" and row["state"] == "verified":
                        result["bytes"] += row["size"]
                        if "id" in row:
                            result["verified"] += 1
                        else:
                            result["gaps"] += 1
                except (ValueError, KeyError, TypeError):
                    result["gaps"] += 1
    except (OSError, ValueError):
        result["gaps"] += 1
    return result


def _summarize(state, report, groups, old, previous):
    before, after = _index(old), _index(report)
    totals = report["totals"]
    scope = report.get("scopeVersion", 1)
    same_scope = scope == previous.get("scopeVersion") and totals.keys() == old["totals"].keys()
    # A signing or reference gap affects verification, not measured disk usage.
    qt_checks = sum(reason.startswith("bundle_") or reason in ("disk_pin_unknown", "loaded_pin_unknown")
                    for _, reason in report.get("gaps", ()))
    owners = {}
    for name, group in groups.items():
        row = totals.get(name, {})
        file_gaps = row.get("gaps", 0)
        db_gaps = group["gaps"] - file_gaps
        unread = file_gaps - (qt_checks if name == "qt" else 0)
        pending, review = row.get("pending", 0), row.get("review", 0)
        summary = owners[name] = dict(filePending=pending, fileReview=review, fileGaps=file_gaps, unread=unread,
            gapReasons=row.get("gapReasons", {}),
            dbPending=None if db_gaps else group.get("dbPending", group["pending"] - pending),
            dbReview=None if db_gaps else group.get("dbReview", group["review"] - review), dbGaps=db_gaps,
            workload=group.get("workload"), workloadUnit=group.get("workloadUnit"),
            restore=group.get("restore"))
        if not row:
            continue
        prior = old["totals"].get(name)
        prior_summary = previous.get("owners", {}).get(name, {})
        reason = ("unread" if unread else "scope" if not same_scope else
                  "root" if prior["root"] != row["root"] else "previous_unread" if prior_summary.get("unread") else None)
        changes = None if reason else _changes(before[name], after[name], prior, row)
        summary.update(rootId=sha256(row["root"].encode()).hexdigest(), drive=row["drive"],
                       baselineReason=reason, changes=changes,
                       **{field: None if unread else row[field] for field in ("count","bytes","allocated")})
        if unread:
            group.update(count=None, bytes=None)
        group["delta"] = row["delta"] = changes["bytesDelta"] if changes else None
        row["changed"] = sum(changes[k] for k in ("added","removed","rewritten")) if changes else None
        row.pop("changedPerHour", None)
        if changes and report["at"] > old["at"]:
            row["changedPerHour"] = row["changed"] * 3600 / (report["at"] - old["at"])
    lifecycle = _lifecycle(state)
    backfill = _backfill(state, previous.get("backfill", {}))
    for name, direction in (("localLogs", "out"), ("logs", "in")):
        if name in owners:
            owners[name]["backfill"] = dict(direction=direction, verified=backfill["verified"],
                                              bytes=backfill["bytes"], gaps=backfill["gaps"],
                                              baseline=backfill["baseline"])
    gaps = sum(g["gaps"] for g in groups.values()) + lifecycle["gaps"] + backfill["gaps"]
    finished = time.time()
    return dict(scanId=uuid4().hex, previous=previous.get("scanId"), boot=report.get("boot"),
                previousAt=previous.get("startedAt"), previousHash=sha256(_json(previous)).hexdigest() if previous else None,
                scopeVersion=scope, startedAt=report["at"], finishedAt=finished, owners=owners,
                state="partial" if gaps else "ready", gaps=gaps, lifecycle=lifecycle, backfill=backfill,
                recoveryAsOf=report.get("recoveryAsOf"), lastSuccess=previous.get("lastSuccess") if gaps else finished)


def publish(state, report, groups):
    current = state / "inventory.json"
    previous = {}
    try:
        _plain(current)
        if "_previous" in report:
            old = report.pop("_previous")
        else:
            old = json.loads(current.read_bytes()) if current.exists() else None
        old = old or dict(items={}, totals={})
        previous = old.get("trend", {})
        summary = _summarize(state, report, groups, old, previous)
        if previous:
            _archive(state, previous)
        _publish(current, _json(dict(report, trend=summary)))
        return summary
    except (ValueError, TypeError, KeyError, OSError, EOFError) as exc:
        return dict(state="failed", reason=type(exc).__name__, failedAt=time.time(),
                    previous=previous.get("scanId"), lastSuccess=previous.get("lastSuccess"))
