"""Read-only, overlapping SQLite transactions. No owner startup or recovery."""
from contextlib import ExitStack, closing
from pathlib import Path
from hashlib import sha256
import json
import shutil
import sqlite3
import time

STORES = {
    "agent-work/workspace.sqlite3": (1, {"jobs","steps","events","commands","growth","pauses","evidence"}),
    "agent-work/workspace.workspace.sqlite3": (1, {"requests","bindings","preferences"}),
    "core/work.sqlite3": (5, {"schedule_items","schedule_google_state","schedule_generation",
        "schedule_notification_deliveries","schedule_notification_audit","schedule_google_operations"}),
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
    if (pragma(db,"user_version") != version or not required <= tables
            or db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
            or db.execute("PRAGMA foreign_key_check").fetchone()):
        raise ValueError("inconsistent snapshot")
    counts = {}
    h = sha256()
    for table in sorted(tables | {"sqlite_master"}):
        if not table.replace("_","").isalnum():
            raise ValueError("unexpected table")
        counts[table] = 0
        for row in db.execute(f'SELECT rowid,* FROM "{table}" ORDER BY rowid'):
            counts[table] += 1
            h.update(repr((table,row)).encode())
    result = dict(schema=version,counts=counts,digest=h.hexdigest())
    if "jobs" in tables:
        from open_llm_vtuber.agent_workspace.store import journal_inventory
        result.update(journal_inventory(db))
        if any(result["orphans"].values()):
            raise ValueError("journal orphan")
    if "schedule_items" in tables:
        db.execute("SELECT count(*) FROM schedule_visible").fetchone()
        result["delivery"] = dict(db.execute("SELECT state,count(*) FROM schedule_notification_deliveries GROUP BY state"))
    return result


def snapshot(root, dest):
    dest.mkdir(parents=True)
    restored = dest/"restore"
    restored.mkdir()
    result = {}
    with ExitStack() as stack:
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
            shutil.copyfile(target,recovered)
            value = inspect(db,k)
            with closing(readonly(recovered)) as check:
                if value != inspect(check,k) or recovered.read_bytes()!=target.read_bytes():
                    raise ValueError("restore mismatch")
            wal = Path(str(root/k)+"-wal")
            result[k] = dict(value, sha256=sha256(target.read_bytes()).hexdigest(),
                pages=pragma(db,"page_count"),free=pragma(db,"freelist_count"),
                wal=wal.stat().st_size if wal.exists() else 0, bytes=target.stat().st_size)
        for db in dbs.values():
            db.rollback()
        if any(pragma(db,"data_version")!=versions[k] for k,db in dbs.items()):
            raise ValueError("concurrent commit, retry group")
    receipt = dict(stores=result, skewSeconds=skew, elapsed=time.perf_counter()-start, verifiedAt=time.time())
    (dest/"verified.json").write_text(json.dumps(receipt),encoding="utf8")
    return receipt
