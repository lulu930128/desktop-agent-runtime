"""Single-host SQLite work journal. No user History, calendar or MCP authority here."""
from __future__ import annotations

from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from kuro_launcher.agent_work_contract import check
from kuro_launcher.tool_review import encoded

from . import exploration, group, records, life, life_budget, life_time, life_actions
from .records import WorkError, decode, expect
from .recall import parent_publication
from .schedule import next_slot, read_receipt

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT NOT NULL UNIQUE, parent TEXT, series TEXT NOT NULL, mode TEXT NOT NULL,
    topic TEXT NOT NULL, actors TEXT NOT NULL, source TEXT NOT NULL,
    evolve INTEGER NOT NULL, speak INTEGER NOT NULL, repeatDays INTEGER NOT NULL,
    created INTEGER NOT NULL, due INTEGER NOT NULL, updated INTEGER NOT NULL,
    state TEXT NOT NULL, unread INTEGER NOT NULL DEFAULT 0, nextJob TEXT, outcome TEXT
);
CREATE INDEX IF NOT EXISTS jobs_due ON jobs(state,due);
CREATE TABLE IF NOT EXISTS steps (
    job TEXT NOT NULL REFERENCES jobs(id), seq INTEGER NOT NULL, actor TEXT NOT NULL,
    phase TEXT NOT NULL, state TEXT NOT NULL, attempt TEXT, started INTEGER, finished INTEGER,
    error TEXT, result TEXT, baseVersion INTEGER, PRIMARY KEY(job,seq)
);
CREATE TABLE IF NOT EXISTS events (
    job TEXT NOT NULL REFERENCES jobs(id), actor TEXT, stamp INTEGER NOT NULL, kind TEXT NOT NULL,
    step INTEGER, attempt TEXT, reason TEXT
);
CREATE INDEX IF NOT EXISTS events_job ON events(job);
CREATE TABLE IF NOT EXISTS commands (
    operation TEXT PRIMARY KEY, digest TEXT NOT NULL, result TEXT NOT NULL, stamp INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS growth (
    actor TEXT NOT NULL, version INTEGER NOT NULL, base TEXT NOT NULL, stamp INTEGER NOT NULL,
    job TEXT, reason TEXT NOT NULL, traits TEXT NOT NULL, restored INTEGER,
    PRIMARY KEY(actor,version)
);
CREATE TABLE IF NOT EXISTS pauses (actor TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS evidence (
    series TEXT NOT NULL, ref TEXT NOT NULL, firstJob TEXT NOT NULL, PRIMARY KEY(series,ref)
);
PRAGMA user_version=1;
"""


def stamp():
    return time.time_ns() // 1_000_000


def pack(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _identity(db):
    return dict(db.execute(
        "SELECT name,sql FROM sqlite_master WHERE substr(name,1,7)<>'sqlite_'"
    ))


def validate_database(db, *, full=False):
    """Identify the exact journal before any recovery, copy or claim."""
    expect(db.execute("PRAGMA user_version").fetchone()[0] == 1, "work_schema_unknown")
    with closing(sqlite3.connect(":memory:")) as clean:
        clean.executescript(SCHEMA)
        expect(_identity(db) == _identity(clean), "work_database_conflict")
    pragma = "PRAGMA integrity_check" if full else "PRAGMA quick_check"
    expect(db.execute(pragma).fetchone()[0] == "ok", "work_integrity")
    expect(not db.execute("PRAGMA foreign_key_check").fetchone(), "work_relations")


class Journal:
    def __init__(self, path):
        path = self.path = Path(path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        db = self.db = sqlite3.connect(path, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            expect(version in (0, 1), "work_schema_unknown")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            if not version:
                expect(not _identity(db), "work_database_conflict")
                db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nCOMMIT;")
            validate_database(db)
            expect(db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal", "work_journal_mode")
            db.execute("PRAGMA synchronous=FULL")
            self.recover()
        except BaseException:
            db.close()
            raise

    @contextmanager
    def write(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def close(self):
        self.db.close()

    def recover(self):
        """A remote completion or sound can be irrevocable after interruption."""
        with self.write():
            for step in self.db.execute("SELECT * FROM steps WHERE state='running'").fetchall():
                if step["phase"] in ("read", "save"):
                    self._set_step(step, "queued", step["phase"] + "_interrupted")
                elif step["phase"] == "speak":
                    self._set_step(step, "done", "playback_unconfirmed")
                else:
                    self._set_step(step, "unknown", "model_result_unknown")
                    self.db.execute("UPDATE jobs SET state='blocked',updated=? WHERE id=? AND state='running'",
                                    (stamp(), step["job"]))
            self.db.execute("UPDATE jobs SET state='queued' WHERE state='running'")
            life.repair(self, stamp())
            # A crash while the controller was reloading one actor never auto-repeats it.
            self.db.execute("UPDATE commands SET result=? WHERE result=?",
                            (pack(dict(ok=False, error="restart_result_unknown")), pack(dict(ok=True, pending=True))))

        # Only reconcile an authenticated publication checkpoint. No guest dispatch.
        for operation, in self.db.execute("SELECT operation FROM commands WHERE operation LIKE 'lab-run:%'").fetchall():
            self.reconcile_lab("personal:"+operation.partition(":")[2])

    def checkpoint_lab(self, operation, name, digest, count):
        key = "lab-run:"+operation.partition(":")[2]
        with self.write():
            ref = self.receipt(key)["receipt"]
            expect(ref and "run" not in ref, "lab_receipt_conflict")
            ref.update(run=name, manifestHash=digest, artifactCount=count)
            self.db.execute("UPDATE commands SET result=? WHERE operation=?", (pack(ref),key))

    def reconcile_lab(self, operation):
        from . import lab_manifest, lab_runner
        ref = self.receipt("lab-run:"+operation.partition(":")[2])["receipt"]
        current = self.receipt(operation)["receipt"]
        if not ref or not ref.get("manifestHash") or not current or current.get("reason")!="personal_result_unknown":
            return
        try:
            with lab_runner.project_folder(ref["actor"],ref["project"]) as folder:
                state = lab_manifest.reconcile(folder,ref["run"],ref["actor"],ref["project"],ref["manifestHash"])
        except (OSError,ValueError,WorkError,KeyError):
            return
        if state == "published":
            self.finish_personal(operation,dict(ok=True,outcome="succeeded",recovered=True,
                outputs="Projects/"+ref["project"]+"/Runs/"+ref["run"],
                artifactCount=ref["artifactCount"],manifestHash=ref["manifestHash"]))

    def log(self, job, kind, actor=None, step=None, attempt=None, reason=None):
        now = stamp()
        self.db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?)", (job, actor, now, kind, step, attempt, reason))
        # Late presentation must not move a published work into another day.
        if kind not in ("cue_wait", "peer_cue", "companion"):
            self.db.execute("UPDATE jobs SET updated=? WHERE id=?", (now, job))

    def receipt(self, operation):
        row = self.db.execute("SELECT * FROM commands WHERE operation=?", (operation,)).fetchone()
        return dict(ok=True, found=bool(row), receipt=decode(row["result"]) if row else None)

    def reserve_personal(self, operation, *, experiment=None):
        # A crash after dispatch leaves an ambiguous receipt. Never repeat the
        # mutation just because a resumed model step asks for the same call.
        with self.write():
            self.db.execute("INSERT INTO commands VALUES(?,?,?,?)", (
                operation, operation.partition(":")[2], pack(dict(ok=False, reason="personal_result_unknown")), stamp()))
            if experiment is not None:
                # Index only lab executions, atomically with their pending receipt.
                # No command, credential or private MCP arguments enter this index.
                digest = operation.partition(":")[2]
                self.db.execute("INSERT INTO commands VALUES(?,?,?,?)", (
                    "lab-run:" + digest, digest, pack(experiment), stamp()))

    def finish_personal(self, operation, receipt):
        with self.write():
            self.db.execute("UPDATE commands SET result=? WHERE operation=?", (pack(receipt), operation))

    def execute(self, body, known, baselines, *, catalog=()):
        changes = check(body)
        action = body["action"]
        if action.startswith("life"):
            actor = body["actor"]
            expect(actor in known, "agent_unavailable")
            if action == "life":
                return dict(life_actions.snapshot(self, life.snapshot(self,actor,stamp())), models=catalog)
            if action == "lifePreview":
                s = life.state(self,actor)
                s["config"] = life_time.validate(body["config"])
                due, reason = life_time.candidates(s, stamp(), body["first"])
                return dict(ok=True,due=due,reason=reason)
        if not changes:
            if action == "overview":
                return self.overview(body.get("actor"), body.get("before"), body.get("query"))
            if action == "highlight":
                return dict(ok=True, highlight=self.highlight())
            if action == "detail":
                return dict(ok=True, job=self.detail(body["job"]))
            if action == "receipt":
                return self.receipt(body["operation"])
            return self.profile(body["actor"], baselines.get(body["actor"]), body.get("before"))
        op = body["operation"]
        digest = sha256(encoded(body)).hexdigest()
        with self.write():
            old = self.db.execute("SELECT * FROM commands WHERE operation=?", (op,)).fetchone()
            if old:
                expect(old["digest"] == digest, "work_operation_conflict")
                return {**decode(old["result"]), "replay": True}
            actor = body.get("actor")
            if actor:
                expect(actor in known, "agent_unavailable")
            if action == "lifeExport":
                result = dict(ok=True, actor=actor, pending=True)
            elif action.startswith("life"):
                result = life.configure(self, body, stamp(), catalog)
            elif action == "create":
                expect(set(body["actors"]) <= known, "agent_unavailable")
                if body["mode"] == "explore":
                    expect(not body["topic"].strip(), "activity_self_selects")
                    prior = self.db.execute("""SELECT 1 FROM jobs WHERE mode='explore' AND actors=?
                        AND state NOT IN ('completed','cancelled')""", (pack(body["actors"]),)).fetchone()
                    expect(not prior, "activity_already_scheduled")
                series = None
                if "parent" in body:
                    parent = self.job(body["parent"])
                    expect(parent["mode"] != "explore", "activity_private")
                    expect(parent["state"] == "completed", "handoff_not_ready")
                    if body["mode"] == "group":
                        expect(parent["mode"] == "group" and set(parent["actors"]) == set(body["actors"]),
                               "group_members_changed")
                        expect(not parent["nextJob"], "group_continued")
                        series = parent["series"]
                        self.db.execute("UPDATE jobs SET nextJob=?,unread=0 WHERE id=?", (op, parent["id"]))
                self._create(op, body, series=series)
                result = dict(ok=True, job=op)
                if "reasoning_effort" in body:
                    result["reasoning_effort"] = body["reasoning_effort"]
            elif action == "pauseAgent":
                if body["paused"]:
                    self.db.execute("INSERT OR IGNORE INTO pauses VALUES(?)", (actor,))
                else:
                    self.db.execute("DELETE FROM pauses WHERE actor=?", (actor,))
                if actor in life.SPACE_ACTORS:
                    life.refresh(self, life.state(self, actor), stamp(), changed=True, availability=True)
                result = dict(ok=True, actor=actor, paused=body["paused"])
            elif action == "restartAgent":
                result = dict(ok=True, pending=True)
            elif action == "restore":
                result = self.restore(actor, baselines[actor], body["version"], body["expected"])
            else:
                if action == "cancel":
                    row = self._row(body["job"])
                    if row["mode"] == "explore":
                        expect(not self.db.execute("SELECT 1 FROM commands WHERE operation=?",
                               ("life:lock:"+row["id"],)).fetchone() and
                               not any(row["id"] in (life.state(self,a)["job"],life.state(self,a).get("handoff")) for a in life.SPACE_ACTORS),
                               "use_life_disable")
                result = self._change(action, body)
            self.db.execute("INSERT INTO commands VALUES(?,?,?,?)", (op, digest, pack(result), stamp()))
            return result

    def settle(self, operation, result):
        with self.write():
            self.db.execute("UPDATE commands SET result=? WHERE operation=?", (pack(result), operation))

    def _create(self, key, data, *, series=None, due=None):
        actors = data["actors"]
        mode = data["mode"]
        now = stamp()
        due = due or data.get("startAt", 0) * 1000 or now
        self.db.execute("""INSERT INTO jobs(id,parent,series,mode,topic,actors,source,evolve,speak,
            repeatDays,created,due,updated,state) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'queued')""",
            (key, parent_publication(self.db, data.get("parent")), series or key, mode, data["topic"].strip(), pack(actors),
             data.get("source", "auto"), int(data.get("evolve", False)), int(data.get("speak", False)),
             data.get("repeatDays", 0), now, due, now))
        self.log(key, ("follow_up" if mode == "group" else "handoff") if data.get("parent") else "assigned", actors[0])
        for seq, (actor, phase) in enumerate(records.plan(mode, actors, data.get("speak"))):
            self.db.execute("INSERT INTO steps(job,seq,actor,phase,state) VALUES(?,?,?,?,'queued')",
                            (key, seq, actor, phase))

    def _change(self, action, body):
        key = body["job"]
        if action in {"cancel", "seen"}:
            # A user can still stop damaged work without trusting its contents.
            job = self._row(key)
        else:
            job = self.job(key)
            if action in {"resume", "readAloud"}:
                records.validate(job, self.steps(key))
        state = job["state"]
        if action == "seen":
            self.db.execute("UPDATE jobs SET unread=0 WHERE id=?", (key,))
        elif action == "readAloud":
            expect(state == "completed", "work_not_completed")
            step = self.step(key, body["step"])
            expect(step["phase"] in {"write", "synthesis"} and step["state"] == "done"
                   and step["result"].get("speech"), "no_spoken_result")
            last = self.db.execute("SELECT max(seq) FROM steps WHERE job=?", (key,)).fetchone()[0]
            self.db.execute("INSERT INTO steps(job,seq,actor,phase,state,result) VALUES(?,?,?,'speak','queued',?)",
                            (key, last + 1, step["actor"], pack(dict(target=body["step"]))))
            state = "running"
        else:
            expect(state not in {"completed", "cancelled"}, "work_final")
            if action == "cancel":
                if job["mode"] == "explore" and not job["outcome"]:
                    saving = self.db.execute("""SELECT state FROM steps WHERE job=? AND phase='save'
                        AND (state IN ('running','done') OR (state='queued' AND error='save_interrupted'))""",
                        (key,)).fetchone()
                    if saving:
                        # A file may already exist. Finish its original receipt and stop this series.
                        self.db.execute("UPDATE jobs SET state='running' WHERE id=?", (key,))
                        self.log(key, "stop_after_save", reason=body["operation"])
                        return dict(ok=True, job=key, state="running", finishingRevision=True)
                state = "completed" if job["outcome"] else "cancelled"
                if state == "cancelled" and job["mode"] == "group" and job["parent"]:
                    self.db.execute("UPDATE jobs SET nextJob=NULL WHERE id=? AND nextJob=?", (job["parent"],key))
                self.db.execute("UPDATE steps SET state='cancelled' WHERE job=? AND state IN ('queued','running')", (key,))
            elif action == "pause":
                state = "paused"
            elif action == "resume":
                expect(state in {"paused", "blocked"}, "work_not_paused")
                session = life.owner(self, job)
                if session and not any(t["state"] == "running" for t in self.steps(key)):
                    # Keep the original error/attempt until usage has been reconciled.
                    expect(not session.get("unknown"), "finish_receipt_first")
                    if life.close_rejected_period(self, job, session, stamp(), resuming=True):
                        return dict(ok=True, job=key, state="completed")
                unknown = self.db.execute("SELECT 1 FROM steps WHERE job=? AND state='unknown'", (key,)).fetchone()
                expect(not unknown or body.get("retryUnknown"), "model_result_unknown")
                self.db.execute("UPDATE steps SET state='queued',error=NULL WHERE job=? AND state IN ('failed','unknown')", (key,))
                state = "queued"
        if action != "seen":
            self.db.execute("UPDATE jobs SET state=? WHERE id=?", (state, key))
            self.log(key, action, reason=body["operation"])
        return dict(ok=True, job=key, state=state)

    def _row(self, key):
        row = self.db.execute("SELECT rowid AS cursor,* FROM jobs WHERE id=?", (key,)).fetchone()
        expect(row, "work_not_found")
        return row

    def job(self, key):
        row = self._row(key)
        # The signed create command already has a durable idempotent receipt.
        command = self.receipt(row["series"] if row["mode"] == "explore" else key)["receipt"] or {}
        return {**row, "actors": records.actors(row["actors"]),
                "reasoning_effort": command.get("reasoning_effort", {}),
                "parent": parent_publication(self.db, row["parent"])}

    @staticmethod
    def _decode(row):
        expect(row, "step_not_found")
        return {**row, "result": decode(row["result"]) if row["result"] is not None else {}}

    def step(self, key, seq):
        return self._decode(self.db.execute("SELECT * FROM steps WHERE job=? AND seq=?", (key, seq)).fetchone())

    def steps(self, key):
        return [self._decode(r) for r in self.db.execute("SELECT * FROM steps WHERE job=? ORDER BY seq", (key,))]

    def detail(self, key):
        row = self._row(key)
        try:
            job = self.job(key)
            steps = self.steps(key)
            records.validate(job, steps)
            previous = []
            if job["parent"] and any(s["result"].get("priorCitations") for s in steps):
                try:
                    previous = self.steps(job["parent"])
                    records.validate(self.job(job["parent"]), previous)
                except (ValueError, TypeError, KeyError, IndexError, RecursionError):
                    # An unreadable parent cannot support a citation count.
                    previous = []
            records.annotate_citations(steps, previous)
            if job["mode"] == "research" and job["outcome"] == "published" and len(job["actors"]) > 1:
                job["sourceCredits"] = records.source_credits(steps)
            if job["mode"] == "group":
                job["dialogue"] = group.page(self, job)
        except (ValueError, TypeError, KeyError, IndexError, RecursionError):
            # Do not pass damaged routing or malformed findings to a consumer.
            return dict(row, actors=[], steps=[], events=[], problem="work_data_invalid")
        events = [dict(r) for r in self.db.execute("SELECT * FROM events WHERE job=? ORDER BY rowid", (key,))]
        if job["state"] == "blocked" and any(e["kind"] == "work_data_invalid" for e in events):
            job["problem"] = "work_data_invalid"
        if job["mode"] == "explore":
            current = life.owner(self, job)
            job["experience"] = life_actions.detail(steps, job["outcome"])
            for event in events:
                if event["kind"] == "companion":
                    life_actions.companion_result(job["experience"], event["reason"])
            job["autonomous"] = bool(current or life.load(self, "lock:" + key))
            if job["autonomous"] or "purpose" in steps[0]["result"]:
                life_actions.display_decision(job, steps[0])
            job["usagePending"] = bool(current and current.get("unknown") and
                                       not any(t["state"] == "running" for t in steps))
        return dict(job, steps=steps, events=events)

    def highlight(self, actor=None):
        """Latest unread publication for an authenticated role or the Qt overview."""
        rows = self.db.execute("""
            SELECT j.id,j.mode,j.topic,s.actor,s.phase,s.result,s.finished
            FROM jobs j JOIN steps s ON s.job=j.id
            WHERE j.unread=1 AND j.outcome='published'
              AND (? IS NULL OR s.actor=?)
              AND s.phase IN ('write','synthesis') AND s.state='done'
            ORDER BY (SELECT max(e.stamp) FROM events e WHERE e.job=j.id AND e.kind='published') DESC,
                     j.rowid DESC, s.seq DESC""", (actor, actor))
        for row in rows:
            try:
                note = decode(row["result"])
            except WorkError:
                continue
            if isinstance(note.get("text"), str) and isinstance(note.get("takeaway", ""), str):
                return dict(id=row["id"], actor=row["actor"], mode=row["mode"], topic=row["topic"],
                            phase=row["phase"], takeaway=note.get("takeaway", ""), finished=row["finished"])
        return None

    def counts(self):
        """Public process telemetry excludes subjects, role notes and paper bodies."""
        counts = dict(self.db.execute("SELECT state,count(*) FROM jobs WHERE state IN ('queued','blocked') GROUP BY state"))
        now = stamp()
        due = self.db.execute("SELECT min(due) FROM jobs WHERE state='queued' AND due>? AND due<253402300800000 AND typeof(due)='integer'", (now,)).fetchone()[0]
        deferred = 0
        for row in self.db.execute("""
            SELECT s.result FROM steps s JOIN jobs j ON j.id=s.job
            WHERE s.state='queued' AND s.phase='read' AND s.result IS NOT NULL
              AND j.state IN ('queued','running')"""):
            try:
                until = decode(row[0]).get("deferUntil")
            except WorkError:
                continue  # Dispatch isolates the affected job.
            if type(until) is int and now < until < 253402300800000:
                deferred += 1
                due = min(due, until) if due else until
        return dict(working=self.working(), queued=counts.get("queued", 0), blocked=counts.get("blocked", 0),
                    nextDue=due, deferredReads=deferred,
                    unread=self.db.execute("SELECT count(*) FROM jobs WHERE unread=1").fetchone()[0])

    def overview(self, actor=None, before=None, query=None):
        # A page bounds one GUI read, never the number of retained or running jobs.
        args = []
        where = ["(j.mode<>'group' OR j.nextJob IS NULL)"]
        if before:
            where.append("j.rowid<?")
            args.append(before)
        if query and query.strip():
            where.append("""(instr(lower(j.topic),lower(?))>0 OR (j.mode='group' AND EXISTS
                (SELECT 1 FROM jobs p WHERE p.series=j.series AND p.mode='group'
                 AND p.outcome='published' AND instr(lower(p.topic),lower(?))>0)))""")
            args.extend([query.strip(),query.strip()])
        if actor:
            where.append("EXISTS (SELECT 1 FROM steps s WHERE s.job=j.id AND s.actor=?)")
            args.append(actor)
        clause = " WHERE " + " AND ".join(where) if where else ""
        rows = self.db.execute("SELECT j.rowid AS cursor,j.* FROM jobs j" + clause +
                               " ORDER BY j.rowid DESC LIMIT 31", args).fetchall()
        jobs = []
        for row in rows[:30]:
            try:
                jobs.append({**row, "actors": records.actors(row["actors"])})
            except WorkError:
                jobs.append(dict(row, actors=[], problem="work_data_invalid"))
        return dict(ok=True, jobs=jobs, more=len(rows) > len(jobs), paused=sorted(self.paused()), **self.counts())

    def paused(self):
        return {r["actor"] for r in self.db.execute("SELECT actor FROM pauses")}

    def source_cooldowns(self):
        """Restore real, unexpired backoff after a host restart."""
        now = stamp()
        limits = {}
        for row in self.db.execute(
            """SELECT result FROM steps WHERE phase='read' AND instr(result, '"retryAt":')>0"""
        ):
            try:
                attempts = decode(row[0]).get("attempts", [])
            except WorkError:
                continue
            if not isinstance(attempts, list):
                continue
            for attempt in attempts:
                if not isinstance(attempt, dict):
                    continue
                source, until = attempt.get("source"), attempt.get("retryAt")
                if isinstance(source, str) and type(until) is int and now < until < 253402300800000:
                    limits[source] = max(limits.get(source, 0), until)
        return limits

    def working(self):
        return dict(self.db.execute("SELECT actor,count(*) FROM steps WHERE state='running' GROUP BY actor"))

    def ready(self, as_of=None):
        now = stamp() if as_of is None else as_of
        return [row[0] for row in self.db.execute(
            """SELECT id FROM jobs WHERE state IN ('queued','running')
               AND (due<=? OR typeof(due)<>'integer' OR due>=253402300800000) ORDER BY due,rowid""", (now,))]

    def wait_seconds(self, as_of, deferred=None):
        # A deadline can pass during a dispatch or a UI update. Use the same
        # watermark so a due job cannot disappear between the two queries.
        due = self.db.execute("SELECT min(due) FROM jobs WHERE state='queued' AND due>? AND due<253402300800000 AND typeof(due)='integer'", (as_of,)).fetchone()[0]
        if deferred is not None:
            due = min(due, deferred) if due else deferred
        return max(.01, (due-stamp()) / 1000) if due else None

    def block_invalid(self, key):
        """Keep the original inputs and all attempts for diagnosis, never replay."""
        with self.write():
            changed = self.db.execute(
                "UPDATE jobs SET state='blocked' WHERE id=? AND state IN ('queued','running')", (key,))
            if changed.rowcount:
                self.log(key, "work_data_invalid")

    def lost_receipt(self, key, seq, attempt):
        """A task can exit before it has persisted its completion."""
        with self.write():
            step = self.db.execute(
                "SELECT * FROM steps WHERE job=? AND seq=? AND state='running' AND attempt=?",
                (key, seq, attempt)).fetchone()
            if not step:
                return
            if step["phase"] == "speak":
                self._set_step(step, "done", "playback_unconfirmed")
                return
            if step["phase"] in ("read", "save"):
                self._set_step(step, "failed", step["phase"] + "_interrupted")
            else:
                self._set_step(step, "unknown", "model_result_unknown")
            self.db.execute("UPDATE jobs SET state='blocked' WHERE id=? AND state IN ('queued','running')", (key,))

    def block_life(self,key,reason):
        self.db.execute("UPDATE jobs SET state='blocked' WHERE id=?",(key,))
        self.log(key,"life_blocked",reason=reason)

    def wait_resource(self, step, reason):
        """Park without consuming an attempt or changing the original wake reason.

        life.refresh needs that reason for catch-up across pause/resume. The
        queued step exposes the temporary reason until claim clears its error.
        """
        if step["error"] == reason:
            return False
        with self.write():
            changed = self.db.execute(
                "UPDATE steps SET error=? WHERE job=? AND seq=? AND state='queued' AND attempt IS ?",
                (reason, step["job"], step["seq"], step["attempt"]))
            if changed.rowcount:
                self.log(step["job"], "life_wait", step["actor"], step["seq"], step["attempt"], reason)
                return True
        return False

    def wait_life(self, step, wait):
        with self.write():
            key = step["job"]
            live = self.step(key,step["seq"])
            if live["attempt"] != step["attempt"] or live["state"] != "running":
                return
            life_budget.interval(self,step,stamp())
            s = life.state(self,step["actor"])
            self._set_step(step,"queued",wait.reason)
            if not s["enabled"]:
                self._change("cancel",dict(job=key,operation="life_disabled"))
                s.update(job=None,reason="disabled")
                life.put(self,s["actor"],s)
            elif wait.due is None:
                self.block_life(key,wait.reason)
            else:
                due = self.job(key)["due"] if wait.reason in life.RESOURCE_WAITS else wait.due
                life.defer(self, s, due, wait.reason)

    def claim(self, key, step):
        with self.write():
            life.lock(self,key,stamp())
            attempt = uuid4().hex
            actor, seq = step["actor"], step["seq"]
            version = self.current(actor)["version"]
            changed = self.db.execute("""UPDATE steps SET state='running',started=?,finished=NULL,
                    attempt=?,baseVersion=?,error=NULL WHERE job=? AND seq=? AND state='queued'""",
                    (stamp(), attempt, version, key, seq))
            expect(changed.rowcount == 1, "step_claim_conflict")
            self.db.execute("UPDATE jobs SET state='running' WHERE id=?", (key,))
            if not self.db.execute(
                "SELECT 1 FROM events WHERE job=? AND actor=? AND kind='accepted'", (key, actor)
            ).fetchone():
                self.log(key, "accepted", actor, seq, attempt)
            self.log(key, "started", actor, seq, attempt)
            return self.step(key, seq)

    def _set_step(self, step, state, error=None, result=None):
        key, seq = step["job"], step["seq"]
        self.db.execute("""UPDATE steps SET state=?,finished=?,error=?,result=coalesce(?,result)
                        WHERE job=? AND seq=?""", (state, stamp(), error, pack(result) if result is not None else None, key, seq))
        self.log(key, state, step["actor"], seq, step["attempt"], error)

    def record_cancelled_usage(self, step, telemetry):
        with self.write():
            self.db.execute("""UPDATE steps SET result=?,finished=? WHERE job=? AND seq=?
                            AND attempt=? AND state='cancelled'""",
                            (pack(telemetry), stamp(), step["job"], step["seq"], step["attempt"]))

    def finish(self, step, result, base, *, error=None, unknown=False):
        key, seq, actor = step["job"], step["seq"], step["actor"]
        with self.write():
            live = self.step(key, seq)
            if live["state"] != "running" or live["attempt"] != step["attempt"]:
                return False
            job = self.job(key)
            session = life.owner(self,job)
            if session:
                life_budget.interval(self,step,stamp())
                if not error:
                    self.db.execute("DELETE FROM commands WHERE operation=?",(f"life:round:{key}:{seq}",))
                if error in ("activity_space_unavailable", "activity_revision_unavailable", *life.MODEL_WAITS):
                    self._set_step(step,"queued",error)
                    life.defer(self,session,life_time.base(session["config"],stamp()),error)
                    return True
            if step["phase"] == "read" and not unknown:
                result = read_receipt(job, live["result"], result, error, stamp())
                if job["mode"] == "explore" and (job["repeatDays"] or session) and error and result.get("attempts"):
                    # Keep a short explicit reset in this period. An unavailable source cannot
                    # occupy the next decision slot, including after repeated empty searches.
                    boundary = life_time.base(session["config"],stamp()) if session else job["due"] + job["repeatDays"] * 86400000
                    if not (stamp() < result.get("deferUntil", 0) < boundary):
                        result.pop("deferUntil", None)
                        self._set_step(step, "failed", error, result)
                        self.db.execute("""UPDATE steps SET state='skipped',finished=? WHERE job=?
                            AND phase IN ('write','save') AND state='queued'""", (stamp(), key))
                        self.db.execute("UPDATE jobs SET state='completed',outcome='source_unavailable' WHERE id=?", (key,))
                        self.log(key, "source_unavailable", actor, seq, step["attempt"], error)
                        if session:
                            life.advance(self,job,session,stamp())
                        elif not life.handoff(self,job,stamp()):
                            self._successor(job, None)
                        return True
                if result.get("deferUntil"):
                    self._set_step(step, "queued", error, result)
                    self.log(key, "read_deferred", actor, seq, step["attempt"], error)
                    return True
            if step["phase"] == "speak" and "target" in live["result"]:
                result = dict(result, target=live["result"]["target"])
            failure = error and step["phase"] != "speak"
            if step["phase"] == "write" and not failure:
                result = {**result, "persona": base}
            self._set_step(step, ("unknown" if unknown else "failed") if failure else "done", error, result)
            if failure:
                if job["state"] != "paused":
                    self.db.execute("UPDATE jobs SET state='blocked' WHERE id=?", (key,))
                    if session and not unknown and step["phase"] in ("choose", "write"):
                        life.close_rejected_period(self, self.job(key), session, stamp())
            elif step["phase"] == "choose":
                self.db.execute("UPDATE jobs SET topic=? WHERE id=?", (result["title"], key))
                phases = [] if result["publicQuery"] else ["read"]
                if not exploration.drafting(result):
                    phases.extend(("write", "save"))
                for phase in phases:
                    self.db.execute("""UPDATE steps SET state='skipped',finished=?
                        WHERE job=? AND phase=? AND state='queued'""", (stamp(), key, phase))
            elif step["phase"] == "plan" and not job["topic"] and actor == job["actors"][0]:
                self.db.execute("UPDATE jobs SET topic=? WHERE id=?", (result["question"], key))
            return True

    def has_new(self, job, items):
        if not job["repeatDays"]:
            return True
        return any(not self.db.execute("SELECT 1 FROM evidence WHERE series=? AND ref=?",
                                        (job["series"], item["ref"])).fetchone() for item in items)

    def complete(self, job, items, *, quiet=False):
        key = job["id"]
        with self.write():
            current = self.job(key)
            if current["state"] not in {"running", "queued"}:
                return
            if quiet:
                self.db.execute("UPDATE steps SET state='skipped',finished=? WHERE job=? AND state='queued'", (stamp(),key))
            if current["outcome"]:  # Explicit playback can never fork the recurring series.
                self.db.execute("UPDATE jobs SET state='completed' WHERE id=?", (key,))
                self.log(key, "playback_settled")
                return
            # Publish the authors' changes atomically with the work. A cancelled
            # run or a draft waiting on a peer cannot change a character.
            if current["evolve"] and not quiet:
                for step in self.steps(key):
                    growth = step["result"].get("growth")
                    if not growth or step["phase"] != "write" or step["state"] != "done":
                        continue
                    actor = step["actor"]
                    if self.current(actor)["version"] == step["baseVersion"]:
                        self._grow(actor, step["result"]["persona"], growth["traits"], growth["reason"], key)
                    else:
                        self.log(key, "growth_stale", actor, step["seq"])
            outcome = "unchanged" if quiet else "published"
            activity = current["mode"] == "explore"
            if activity:
                pick = self.step(key, 0)["result"]
                outcome = ("saved" if exploration.drafting(pick) else
                           "activity" if pick["choice"] in exploration.WORK else pick["choice"])
            self.db.executemany("INSERT OR IGNORE INTO evidence VALUES(?,?,?)",
                                [(job["series"], r["ref"], key) for r in items])
            self.db.execute("UPDATE jobs SET state='completed',unread=?,outcome=? WHERE id=?",
                            (int(not quiet and not activity), outcome, key))
            self.log(key, outcome, job["actors"][0])
            stop = activity and self.db.execute(
                "SELECT 1 FROM events WHERE job=? AND kind='stop_after_save'", (key,)).fetchone()
            session = life.owner(self,current)
            if session:
                life.advance(self,current,session,stamp())
            elif not life.handoff(self,current,stamp()) and job["repeatDays"] and not stop:
                parent = current["parent"] if quiet else key
                self._successor(current, parent)

    def _successor(self, job, parent):
        successor = uuid4().hex
        following = dict(job, parent=parent, speak=False)
        if job["mode"] == "explore":
            following.update(parent=None, topic="")
        self._create(successor, following, series=job["series"], due=next_slot(job, stamp()))
        if job["state"] == "paused":
            self.db.execute("UPDATE jobs SET state='paused' WHERE id=?", (successor,))
        self.db.execute("UPDATE jobs SET nextJob=? WHERE id=?", (successor, job["id"]))

    def current(self, actor):
        row = self.db.execute("SELECT * FROM growth WHERE actor=? ORDER BY version DESC LIMIT 1", (actor,)).fetchone()
        return ({**row, "traits": decode(row["traits"])} if row
                else dict(actor=actor, version=0, traits={}, base=""))

    def profile(self, actor, base, before=None):
        rows = self.db.execute("SELECT * FROM growth WHERE actor=? AND version<? ORDER BY version DESC LIMIT 31",
                               (actor, before or 2**63-1)).fetchall()
        return dict(ok=True, actor=actor, base=base, current=self.current(actor), more=len(rows)>30,
                    growthStatus=self.growth_status(actor),
                    versions=[{**r, "traits":decode(r["traits"])} for r in rows[:30]])

    def growth_status(self, actor):
        """One write per author. Permission belongs to a job, never to a person."""
        eligible, enabled, published = self.db.execute("""
            SELECT count(*),count(*) FILTER (WHERE j.evolve=1),
                   count(*) FILTER (WHERE j.evolve=1 AND j.outcome='published' AND w.state='done')
            FROM steps w JOIN jobs j ON j.id=w.job
            WHERE w.actor=? AND w.phase='write' AND j.mode IN ('discuss','research')
        """, (actor,)).fetchone()
        row = self.db.execute("""
            SELECT w.job, w.seq, json_extract(w.result,'$.selfVersion') AS loadedVersion,
                   g.version AS publishedVersion,
                   CASE WHEN g.version IS NOT NULL THEN 'recorded'
                        WHEN EXISTS (SELECT 1 FROM events WHERE job=w.job AND actor=w.actor
                                     AND kind='growth_stale') THEN 'stale'
                        WHEN json_extract(w.result,'$.growthSkipped') THEN 'invalid'
                        WHEN json_type(w.result,'$.growth')='object' THEN 'unchanged'
                        ELSE 'not_proposed' END AS status
            FROM steps w JOIN jobs j ON j.id=w.job
            LEFT JOIN growth g ON g.job=w.job AND g.actor=w.actor AND g.restored IS NULL
            WHERE w.actor=? AND w.phase='write' AND w.state='done' AND j.mode IN ('discuss','research')
              AND j.evolve=1 AND j.outcome='published'
            ORDER BY (SELECT max(rowid) FROM events WHERE job=w.job AND kind='published') DESC,
                     w.finished DESC, w.rowid DESC LIMIT 1
        """, (actor,)).fetchone()
        version = self.db.execute("SELECT coalesce(max(version),0) FROM growth WHERE actor=?", (actor,)).fetchone()[0]
        detail = (f"成長筆記第 {version} 版" if version else "尚無成長筆記")
        detail += f"。研究與討論共 {eligible} 件，其中 {enabled} 件允許更新、{published} 件已授權並發表。"
        if row:
            detail += {"recorded":"最近一次已記錄。", "stale":"保留較新的版本。", "invalid":"提案未通過檢查。",
                       "unchanged":"提案與原版相同。", "not_proposed":"最近一次未提出更新。"}[row["status"]]
        return dict(eligibleJobs=eligible, enabledJobs=enabled, publishedWrites=published, version=version,
                    lastWrite=dict(row) if row else None, detail=detail+"自主探索與群聊不更新成長筆記。")

    def _grow(self, actor, base, traits, reason, job, restored=None):
        current = self.current(actor)
        if current["traits"] == traits and current["base"] == base and restored is None:
            return current["version"]
        version = current["version"] + 1
        self.db.execute("INSERT INTO growth VALUES(?,?,?,?,?,?,?,?)",
                        (actor, version, base, stamp(), job, reason, pack(traits), restored))
        return version

    def restore(self, actor, base, version, expected):
        expect(self.current(actor)["version"] == expected, "growth_version_changed")
        traits, source = {}, None
        if version:
            row = self.db.execute("SELECT * FROM growth WHERE actor=? AND version=?", (actor, version)).fetchone()
            expect(row and row["base"] == base, "growth_base_changed")
            traits = decode(row["traits"])
            source = row["job"]
        return dict(ok=True, version=self._grow(actor, base, traits, "由使用者還原", source, version))


def journal_inventory(db):
    validate_database(db, full=True)
    links = {"steps":"job","events":"job","growth":"job","evidence":"firstJob",
             "parent":"parent","successor":"nextJob","series":"series"}
    orphans = {}
    for name, field in links.items():
        source = "jobs" if name in {"parent","successor","series"} else name
        orphans[name] = db.execute(f"""SELECT count(*) FROM {source} s WHERE s.{field} IS NOT NULL
            AND s.{field}<>'' AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.id=s.{field})""").fetchone()[0]
    orphans["eventStep"] = db.execute("""SELECT count(*) FROM events e WHERE step IS NOT NULL AND NOT EXISTS
        (SELECT 1 FROM steps s WHERE s.job=e.job AND s.seq=e.step)""").fetchone()[0]
    return dict(orphans=orphans, states=dict(db.execute("SELECT state,count(*) FROM jobs GROUP BY state")),
                nextDue=db.execute("SELECT min(due) FROM jobs WHERE state='queued'").fetchone()[0],
                life=db.execute("SELECT count(*) FROM commands WHERE operation LIKE 'life%'").fetchone()[0])
