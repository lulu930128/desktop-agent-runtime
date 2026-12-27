"""Read-only, overlapping SQLite transactions. No owner startup or recovery."""
from contextlib import ExitStack, closing
from pathlib import Path
from hashlib import sha256
import json
import os
import shutil
import sqlite3
from tempfile import NamedTemporaryFile, TemporaryDirectory
import time


def record_capacity(state, report, groups):
    """Publish only after the reconcile worker has finished owner_counts."""
    from .capacity_trend import publish
    return publish(state, report, groups)

STORES = {
    "agent-work/workspace.sqlite3": (1, {"jobs","steps","events","commands","growth","pauses","evidence"}),
    "agent-work/workspace.workspace.sqlite3": (1, {"requests","bindings","preferences","erasures"}),
    "core/work.sqlite3": (5, {"schedule_items","schedule_google_state","schedule_generation",
        "schedule_notification_deliveries","schedule_notification_audit","schedule_google_operations",
        "schedule_google_events","schedule_instance_metadata","schedule_transfers"}),
}


def readonly(path):
    if path.resolve(strict=True) != path.absolute() or path.stat().st_nlink != 1:
        raise ValueError("redirected database")
    db = sqlite3.connect(path.absolute().as_uri()+"?mode=ro",uri=True,timeout=2)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    return db


def pragma(db, name):
    return db.execute("PRAGMA "+name).fetchone()[0]


def inspect(db, key):
    version, required = STORES[key]
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if pragma(db,"user_version") != version or not required <= tables:
        raise ValueError("inconsistent snapshot")
    # journal_inventory already performs the full owner schema and integrity check.
    result = {}
    if "jobs" in required:
        from open_llm_vtuber.agent_workspace.store import journal_inventory
        result.update(journal_inventory(db))
        if any(result["orphans"].values()):
            raise ValueError("journal orphan")
    elif (db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
          or db.execute("PRAGMA foreign_key_check").fetchone()):
        raise ValueError("inconsistent snapshot")
    if "requests" in required:
        db.execute("SELECT id,signature,op,actor,history,result,updated FROM requests LIMIT 0")
        db.execute("SELECT actor,history,project FROM bindings LIMIT 0")
        db.execute("SELECT key,value FROM preferences LIMIT 0")
        db.execute("SELECT id,actor,history,project,source FROM erasures LIMIT 0")
        result["requests"] = dict(db.execute("SELECT state,count(*) FROM requests GROUP BY state"))
        result["erasures"] = dict(db.execute("SELECT phase,count(*) FROM erasures GROUP BY phase"))
    if "schedule_items" in required:
        from kuro_core.schedule_store import verify_schema
        from kuro_core.calendar_store import _v5_objects
        verify_schema(db)
        for name, sql in _v5_objects():
            row = db.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()
            if not row or row[0].split() != sql.split():
                raise ValueError("calendar schema mismatch")
        generation = db.execute("SELECT version FROM schedule_generation WHERE id=1").fetchone()
        if not generation or type(generation[0]) is not int or generation[0] < 0:
            raise ValueError("invalid generation")
        result["generation"] = generation[0]
        result["visible"] = db.execute("SELECT count(*) FROM schedule_visible").fetchone()[0]
        result["delivery"] = dict(db.execute("SELECT state,count(*) FROM schedule_notification_deliveries GROUP BY state"))
        result["google"] = dict(db.execute(
            "SELECT json_extract(payload,'$.state'),count(*) FROM schedule_google_operations GROUP BY 1"))
    counts = {}
    digests = {}
    h = sha256()
    for table in sorted(tables | {"sqlite_master"}):
        if not table.replace("_","").isalnum():
            raise ValueError("unexpected table")
        counts[table] = 0
        table_hash = sha256()
        for row in db.execute(f'SELECT rowid,* FROM "{table}" ORDER BY rowid'):
            counts[table] += 1
            encoded = repr((table,row)).encode()
            h.update(encoded)
            table_hash.update(encoded)
        digests[table] = table_hash.hexdigest()
    result.update(schema=version,counts=counts,digest=h.hexdigest(),tableDigests=digests)
    return result


def _digest(path):
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _check_file(source):
    if source.resolve(strict=True) != source.absolute() or source.stat().st_nlink != 1:
        raise ValueError("redirected snapshot")
    if any(os.path.lexists(str(source) + suffix) for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("snapshot sidecar")


def verify_member(source, expected):
    _check_file(source)
    if source.stat().st_size != expected["bytes"] or _digest(source) != expected["sha256"]:
        raise ValueError("restore hash mismatch")


def _restore_one(source, target, key, expected):
    _check_file(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, target.open("xb") as out:
        shutil.copyfileobj(src, out)
    verify_member(target, expected)
    with closing(readonly(target)) as check:
        for field, value in inspect(check, key).items():
            if field == "tableDigests" and field not in expected:
                continue  # Earlier receipts still bind the same complete digest and file SHA.
            if expected.get(field) != value:
                raise ValueError("restore mismatch")


def restore_stores(dest, empty_path):
    """Verify the entire set before exposing inert copies at the original relative paths."""
    if os.path.lexists(empty_path) or empty_path.parent.resolve(strict=True) != empty_path.parent.absolute():
        raise ValueError("new isolated destination required")
    proof = dest / "verified.json"
    if proof.resolve(strict=True) != proof.absolute() or proof.stat().st_nlink != 1:
        raise ValueError("redirected receipt")
    receipt = json.loads(proof.read_bytes())
    if set(receipt["stores"]) != set(STORES):
        raise ValueError("incomplete stores")
    with TemporaryDirectory(dir=empty_path.parent) as tmp:
        stage = Path(tmp) / "verified"
        for key in STORES:
            _restore_one(dest / Path(key).name, stage / key, key, receipt["stores"][key])
        stage.rename(empty_path)
    return receipt


def snapshot(root, dest, *, keep_restore=True):
    if dest.resolve() != dest.absolute():
        raise ValueError("redirected snapshot destination")
    dest.mkdir(parents=True)
    result = {}
    with ExitStack() as stack:
        if keep_restore:
            restored = dest/"restore"
            restored.mkdir()
        else:
            restored = Path(stack.enter_context(TemporaryDirectory(dir=dest)))
        started = time.time()
        identities = {k:(root/k).stat() for k in STORES}
        dbs = {k:stack.enter_context(closing(readonly(root/k))) for k in STORES}
        versions = {k:pragma(db,"data_version") for k,db in dbs.items()}
        start = time.perf_counter()
        for k,db in dbs.items():
            db.execute("BEGIN")
            db.execute("SELECT count(*) FROM sqlite_master").fetchone()
        skew = time.perf_counter()-start
        for k,db in dbs.items():
            target = dest/Path(k).name
            target.touch(exist_ok=False)
            with closing(sqlite3.connect(target)) as copy:
                db.backup(copy)
                if pragma(copy,"journal_mode=DELETE") != "delete":
                    raise ValueError("sidecar dependency")
            recovered = restored/target.name
            value = inspect(db,k)
            wal = Path(str(root/k)+"-wal")
            result[k] = dict(value, sha256=_digest(target),
                pages=pragma(db,"page_count"),free=pragma(db,"freelist_count"),
                wal=wal.stat().st_size if wal.exists() else 0, bytes=target.stat().st_size)
            _restore_one(target, recovered, k, result[k])
        for db in dbs.values():
            db.rollback()
        end_versions = {k:pragma(db,"data_version") for k,db in dbs.items()}
        if end_versions != versions or any(not os.path.samestat(info, (root/k).stat())
                                           for k,info in identities.items()):
            raise ValueError("concurrent commit, retry group")
    receipt = dict(stores=result, skewSeconds=skew, elapsed=time.perf_counter()-start, verifiedAt=time.time(),
                   startedAt=started, versionsBefore=versions, versionsAfter=end_versions,
                   postBackupChanges="unverified", atomicAcrossStores=False)
    with NamedTemporaryFile("w",dir=dest,delete=False,encoding="utf8") as temp:
        json.dump(receipt,temp,allow_nan=False)
        temp.flush()
        os.fsync(temp.fileno())
    os.replace(temp.name, dest/"verified.json")
    return receipt
