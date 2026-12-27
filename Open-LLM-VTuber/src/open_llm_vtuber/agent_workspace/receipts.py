"""Durable workspace request identities. The transcript stays with History."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import secrets
import sqlite3

from .records import expect, WorkError
from .store import pack


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True).encode()).hexdigest()


def token_at(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="ascii") as stream:
            stream.write(secrets.token_urlsafe(48))
    except FileExistsError:
        pass
    token = path.read_text(encoding="ascii").strip()
    expect(re.fullmatch("[a-zA-Z0-9_-]{43,128}", token), "TOKEN_INVALID")
    return token


class Receipts:
    """Under the existing Workspace lifespan and single-writer lease."""
    def __init__(self, path):
        self.db = db = sqlite3.connect(path, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            expect(db.execute("PRAGMA user_version").fetchone()[0] in (0, 1), "SCHEMA_UNKNOWN")
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS requests(
                    id TEXT PRIMARY KEY, signature TEXT, op TEXT, actor TEXT, history TEXT,
                    state TEXT, result TEXT, updated TEXT
                );
                CREATE INDEX IF NOT EXISTS conversation ON requests(actor,history,updated);
                CREATE TABLE IF NOT EXISTS bindings(
                    actor TEXT, history TEXT, project TEXT, PRIMARY KEY(actor,history)
                );
                CREATE TABLE IF NOT EXISTS preferences(key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS erasures(
                    id TEXT PRIMARY KEY REFERENCES requests(id), actor TEXT, history TEXT, project TEXT,
                    source TEXT, phase TEXT, UNIQUE(actor,history)
                );
                PRAGMA user_version=1;
                COMMIT;
            """)
            for row in db.execute("SELECT * FROM requests WHERE state='pending'").fetchall():
                if row["op"] == "ai.send" and row["result"]:
                    self.save(row["id"], dict(json.loads(row["result"]), state="unknown",
                                              progress="unknown", error="RUNTIME_INTERRUPTED"), "unknown")
                else:
                    self.save(row["id"], None, "unknown")
        except BaseException:
            db.close()
            raise

    def replay(self, request, signature):
        row = self.db.execute("SELECT * FROM requests WHERE id=?", (request,)).fetchone()
        if row is None:
            return None
        expect(row["signature"] == signature, "CONFLICT")
        if self.erasing(request):
            return None
        expect(row["result"], "UNKNOWN")
        result = json.loads(row["result"])
        if row["state"] == "rejected":
            raise WorkError(result["error"])
        return result

    def erasing(self, request):
        return self.db.execute("SELECT * FROM erasures WHERE id=?", (request,)).fetchone()

    def claim(self, request, signature, op, actor, history):
        self.db.execute("INSERT INTO requests VALUES (?,?,?,?,?,'pending',NULL,?)",
                        (request, signature, op, actor, history, now()))

    def save(self, request, result, state="done"):
        stamp = now()
        history = ""
        if result and result.get("request") == request and "progress" in result:
            result["updated"] = stamp
            history = result["history"]
            result = dict(result, text="")
        self.db.execute("""UPDATE requests SET result=?,state=?,updated=?,
                        history=coalesce(nullif(?,''),history) WHERE id=? AND state!='deleted'""",
                        (pack(result) if result is not None else None, state, stamp, history, request))

    def receipt(self, actor, request):
        row = self.db.execute("SELECT result FROM requests WHERE actor=? AND id=? AND op='ai.send' "
                              "AND state!='rejected'", (actor, request)).fetchone()
        expect(row and row[0], "UNKNOWN")
        return json.loads(row[0])

    def turns(self, actor=None, history=None, limit=50):
        rows = self.db.execute("""SELECT result FROM requests WHERE op='ai.send' AND state!='rejected'
            AND result IS NOT NULL AND (? IS NULL OR actor=?) AND (? IS NULL OR history=?)
            ORDER BY updated DESC LIMIT ?""", (actor, actor, history, history, limit))
        return [json.loads(row[0]) for row in rows]

    def turn_metadata(self, actor, history):
        rows = self.db.execute("""SELECT id,json_extract(result,'$.tools') AS tools
            FROM requests WHERE actor=? AND history=? AND op='ai.send'
            AND result IS NOT NULL AND state!='rejected'""", (actor, history))
        return {row["id"].replace("-", ""): (row["id"], json.loads(row["tools"] or "[]")) for row in rows}

    def latest(self, actor):
        rows = self.db.execute("""SELECT history, id, state FROM requests
            WHERE actor=? AND op='ai.send' AND result IS NOT NULL AND state!='rejected'
            ORDER BY updated, rowid""", (actor,))
        return {history: dict(request=request, state=state) for history, request, state in rows}

    def bindings(self, actor):
        return dict(self.db.execute("SELECT history,project FROM bindings WHERE actor=?", (actor,)))

    def bind(self, actor, history, project):
        self.db.execute("INSERT OR REPLACE INTO bindings VALUES(?,?,?)", (actor, history, project))

    def bound(self, project):
        return list(self.db.execute("SELECT actor,history FROM bindings WHERE project=?", (project,)))

    def read(self, key):
        row = self.db.execute("SELECT value FROM preferences WHERE key=?", (pack(key),)).fetchone()
        return json.loads(row[0]) if row else {}

    def put(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO preferences VALUES(?,?)", (pack(key), pack(value)))


def observation_plan(db, actors, references=()):
    """Fail closed on unknown result shapes, fault evidence or control traffic."""
    from collections import Counter
    from uuid import UUID
    counts, candidates, latest = Counter(), {}, set()
    references = set(references)
    for table, cols in (("requests", "id,result"), ("preferences", "key,value")):
        for key, data in db.execute(f"SELECT {cols} FROM {table}"):
            references.update(re.findall(r"[0-9a-f-]{36}", data or ""))
            if table == "preferences":
                references.update(re.findall(r"[0-9a-f-]{36}", key))
    rows = db.execute("""SELECT id,signature,actor,history,state,result,updated FROM requests
                         WHERE op='ai.deviceAck' ORDER BY updated DESC,rowid DESC""")
    for key, signature, actor, history, state, raw, updated in rows:
        try:
            result = json.loads(raw)
            device = result["device"]
            actual = device["actual"]
            stamp = datetime.fromisoformat(updated)
            valid = (actor in actors and str(UUID(key, version=4)) == key
                     and re.fullmatch("[0-9a-f]{64}", signature)
                     and stamp.tzinfo and history == "" and state == "done"
                     and set(result) == {"device"} and device["id"] == "desktop"
                     and set(device) <= {"id","actual","desired","request","online","error","state"}
                     and device["request"] == "" and device["desired"] is None
                     and isinstance(actual, dict))
            if not valid:
                reason = "unknown"
            elif device.get("error") or device["state"] == "offline":
                reason = "fault"
            elif (device["state"] != "idle" or device["online"] is not True or not actual
                  or actual.get("appearance",{}).get("agentId") != actor
                  or actual["appearance"].get("scope") != "actor"):
                reason = "unverified"
            elif actor not in latest:
                latest.add(actor)
                reason = "latest"
            elif key in references:
                reason = "referenced"
            else:
                reason = "eligible"
                candidates[key] = digest([signature, actor, history, state, raw, updated])
        except (KeyError, TypeError, ValueError, AttributeError):
            reason = "unknown"
        counts[reason] += 1
    return dict(counts=dict(counts), candidates=candidates)


def retire_observations(db, actors, approved, references=()):
    """Offline receipt owner. One transaction, original IDs and exact versions only."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = observation_plan(db, actors, references)["candidates"]
        remove = [(key,) for key, value in current.items() if approved.get(key) == value]
        db.executemany("DELETE FROM requests WHERE id=? AND op='ai.deviceAck'", remove)
        return len(remove)
