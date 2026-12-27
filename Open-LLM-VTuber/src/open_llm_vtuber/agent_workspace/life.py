"""Actor-owned scheduling state and receipts in the leased v1 Journal.

All mutations run inside Journal.write. Opaque namespaced keys cannot be
addressed by either transport's UUID receipt command.
"""

from hashlib import sha256
from uuid import uuid4

from kuro_launcher.agent_work_contract import SPACE_ACTORS
from . import life_time as clock
from .records import decode, expect

MODEL_WAITS = ("model_unavailable", "model_catalog_unavailable",
               "model_connection_unavailable", "model_capability_unavailable")
RESOURCE_WAITS = ("chat", "local_inference")
# First two probes span a measured 85 s local cold start. During a sustained
# outage, probe every five minutes inside the window, even between base slots.
PROBE_DELAYS_MS = (30_000, 60_000, 120_000, 240_000, 300_000)


def load(j, key, default=None):
    row = j.db.execute("SELECT digest,result FROM commands WHERE operation=?", ("life:" + key,)).fetchone()
    if not row:
        return default
    return verified(row)


def verified(row):
    """Validate a single v1 receipt, including rows from a usage scan."""
    expect(sha256(row["result"].encode()).hexdigest() == row["digest"], "invalid_life_receipt")
    return decode(row["result"])


def put(j, key, data):
    from .store import stamp, pack

    raw = pack(data)
    j.db.execute(
        "INSERT OR REPLACE INTO commands VALUES(?,?,?,?)",
        ("life:" + key, sha256(raw.encode()).hexdigest(), raw, stamp()),
    )


def state(j, actor):
    expect(actor in SPACE_ACTORS, "agent_unavailable")
    return load(
        j,
        actor,
        dict(
            actor=actor,
            version=0,
            enabled=False,
            paused=False,
            config=clock.DEFAULTS.copy(),
            plans={},
            visits=[],
            job=None,
            reason="",
            rest=0,
        ),
    )


def current(j, actor):
    from .store import pack

    row = j.db.execute(
        """SELECT id FROM jobs WHERE mode='explore' AND actors=?
                          AND state NOT IN ('completed','cancelled')""",
        (pack([actor]),),
    ).fetchone()
    return j.job(row[0]) if row else None


def owner(j, job):
    if job["mode"] == "explore":
        s = state(j, job["actors"][0])
        if s["job"] == job["id"]:
            return s


def queue(j, s, now, previous=None, first=False, key=None):
    key = key or uuid4().hex
    due, reason = clock.candidates(s, now, first)
    actor = s["actor"]
    s.pop("probeFailures", None)
    s.update(job=key, reason=reason, series=s.get("series") or key)
    j._create(key, dict(mode="explore", actors=[actor], topic=""), series=s["series"], due=due)
    if previous:
        j.db.execute("UPDATE jobs SET nextJob=? WHERE id=?", (key, previous))
    j.log(key, "life_scheduled", actor, reason=reason)
    put(j, actor, s)


def refresh(j, s, now, *, changed=False, availability=False):
    key = s["job"]
    if key and (s["enabled"] or s["reason"] == "finishing"):
        job = j.job(key)
        if (changed and job["state"] == "blocked" and not s["paused"] and s["actor"] not in j.paused()
                and close_rejected_period(j, job, s, now)):
            # advance persisted this same state, including an acknowledgement,
            # and either retired it or queued exactly one successor.
            return
        if job["state"] == "queued" and s["enabled"]:
            # Pausing changes availability only. Keep the due slot even if it
            # was already a catch-up. Explicit edits still recompute candidates.
            # Older journals persisted a short chat retry as the actual due.
            if availability and s["reason"] in RESOURCE_WAITS and job["due"] > now:
                return defer(j, s, now, "catch_up")
            if availability and job["due"] <= now and s["reason"] in (
                    "first", "base", "event", "revisit", "rest_until", "catch_up", "resume", *RESOURCE_WAITS):
                put(j, s["actor"], s)
                return
            if load(j, "lock:" + key) or s["reason"] in ("tokens", "time", "window"):
                if changed and s["reason"] in ("tokens", "time", "window", "paused", *MODEL_WAITS):
                    defer(j, s, clock.opening(s["config"], now), "resume")
            else:
                due, why = clock.candidates(s, now, s["reason"] == "first")
                if job["due"] <= now and s["reason"] in ("base", "first", "rest_until"):
                    due, why = clock.opening(s["config"], now), "catch_up"
                defer(j, s, due, why)
    put(j, s["actor"], s)


def defer(j, s, due, reason):
    if reason not in RESOURCE_WAITS:
        # A replan or a budget/window wait supersedes a queued resource wait.
        j.db.execute("""UPDATE steps SET error=NULL WHERE job=? AND state='queued'
                        AND error IN (?,?)""", (s["job"], *RESOURCE_WAITS))
    if (reason in MODEL_WAITS and reason != "model_capability_unavailable"
            and s["config"]["model"].startswith("ollama:") and not s.get("unknown")):
        from .store import stamp
        index = min(s.get("probeFailures", 0), len(PROBE_DELAYS_MS) - 1)
        due = min(due, clock.opening(s["config"], stamp() + PROBE_DELAYS_MS[index]))
        s["probeFailures"] = index + 1
    j.db.execute(
        "UPDATE jobs SET due=?,state='queued' WHERE id=? AND state IN ('queued','running')", (due, s["job"])
    )
    s["reason"] = reason
    j.log(s["job"], "life_wait", s["actor"], reason=reason)
    put(j, s["actor"], s)


def lock(j, key, now):
    job = j.job(key)
    s = owner(j, job)
    if not s or load(j, "lock:" + key):
        return
    c = s["config"]
    expect(s["enabled"] and not s["paused"], "life_paused")
    put(j, "lock:" + key, dict(version=s["version"], config=c, wake=s["reason"], due=job["due"]))
    if now > job["due"] and clock.local(c, now).date() != clock.local(c, job["due"]).date():
        j.log(key, "missed", s["actor"], reason="merged")
    s.update(rest=0, visits=[v for v in s["visits"] if v > now])
    for event in s["plans"].values():
        if event["at"] <= now and event["wake"] and not event["cancelled"]:
            event.setdefault("consumed", key)
    put(j, s["actor"], s)


def handoff(j, job, now):
    if job["mode"] != "explore":
        return False
    s = state(j, job["actors"][0])
    if not s["enabled"] or s.get("handoff") != job["id"]:
        return False
    s.pop("handoff")
    queue(j, s, now, job["id"], s.pop("first", False))
    return True


def advance(j, job, s, now):
    key = job["id"]
    if s.get("job") != key or j.job(key)["nextJob"]:
        return
    if not s["enabled"]:
        s.update(job=None, reason="disabled")
        put(j, s["actor"], s)
        return
    steps = j.steps(key)
    intent = {}
    for step in reversed(steps):
        if step["state"] != "done":
            continue
        proposed = (step.get("result") or {}).get("intent")
        if not proposed:
            continue
        reason = clock.fallback(proposed, s, now)
        if reason:
            j.log(key, "life_fallback", s["actor"], step.get("seq"), step.get("attempt"), reason=reason)
            continue
        intent = proposed
        break
    kind = intent.get("kind")
    if kind in ("rest_until", "rest_today"):
        s["rest"] = intent["at"]
    if kind == "revisit" and intent["at"] > now:
        # One outstanding copy per absolute instant. Never replay a rest-only loop.
        signature = [steps[0]["result"].get(k) for k in ("choice", "topicId", "reason", "question")]
        if signature[0] == "rest" and signature == s.get("lastVisit"):
            j.log(key, "life_fallback", s["actor"], reason="no_progress")
        else:
            s["visits"] = sorted(set(s["visits"] + [intent["at"]]))
        s["lastVisit"] = signature
    else:
        s.pop("lastVisit", None)
    queue(j, s, now, key)


def close_rejected_period(j, job, s, now, *, resuming=False):
    """Retire one proven output failure. Never replay an ambiguous request or save."""
    key = job["id"]
    if ((job["state"] != "blocked" and not (resuming and job["state"] == "paused")) or s["job"] != key
            or (not s["enabled"] and s["reason"] != "finishing") or s.get("unknown")
            or job["nextJob"] or job["outcome"]):
        return False
    from . import records, exploration, life_budget
    locked = load(j, "lock:" + key)
    if not locked:
        return False
    steps = j.steps(key)
    try:
        records.validate(job, steps)
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        return False
    chosen, read, draft, _ = steps
    failed = chosen if chosen["state"] == "failed" else draft
    if failed is draft and (chosen["state"] != "done" or chosen["result"]["choice"] not in exploration.WORK
                            or read["state"] not in ("done", "skipped")):
        return False
    if (failed["state"] != "failed" or not failed["attempt"]
            or any(t["state"] != "queued" or t["attempt"] or t["result"] for t in steps[failed["seq"]+1:])):
        return False
    outcome = exploration.rejected_outcome(failed, life_budget.local_lab(locked["config"]))
    if not outcome:
        return False
    j.db.execute("UPDATE steps SET state='skipped',finished=? WHERE job=? AND seq>?", (now, key, failed["seq"]))
    j.db.execute("UPDATE jobs SET state='completed',outcome=? WHERE id=?", (outcome, key))
    j.db.execute("DELETE FROM commands WHERE operation=?", (f"life:round:{key}:{failed['seq']}",))
    j.log(key, outcome, s["actor"], failed["seq"], failed["attempt"], failed["error"])
    advance(j, job, s, now)
    return True


def repair(j, now):
    for actor in SPACE_ACTORS:
        s = state(j, actor)
        if not s["enabled"]:
            if s["reason"] == "finishing" and s.get("job"):
                close_rejected_period(j, j.job(s["job"]), s, now)
            continue
        job = current(j, actor)
        if job:
            expect(job["id"] in (s["job"], s.get("handoff")), "life_series_conflict")
            if job["state"] == "blocked" and not s["paused"] and actor not in j.paused():
                close_rejected_period(j, job, s, now)
            continue
        key = s["job"]
        if not key or not j.db.execute("SELECT 1 FROM jobs WHERE id=?", (key,)).fetchone():
            queue(j, s, now, key=key)
            if load(j, "lock:" + s["job"]):
                j.block_life(s["job"], "lost_checkpoint")
        else:
            advance(j, j.job(key), s, now)


def configure(j, body, now, catalog):
    actor, action = body["actor"], body["action"]
    s = state(j, actor)
    job = current(j, actor)
    key = job and job["id"]
    if action == "lifePlan":
        return plan(j, actor, body["plan"], now, body["operation"])
    expect(s["version"] == body["expected"], "life_version_changed")
    if action == "lifeControl":
        mode = body["control"]
        if mode in ("pause", "resume"):
            expect(s["enabled"], "life_disabled")
            s["paused"] = mode == "pause"
        elif mode == "reset":
            expect(s["enabled"] and not s.get("unknown"), "finish_receipt_first")
            s["reset"] = now
        elif mode == "acknowledge":
            expect(s.get("unknown") and s["unknown"] == body.get("request"), "request_changed")
            expect(not job or not any(t["state"] == "running" for t in j.steps(key)), "finish_receipt_first")
            s.pop("unknown")
            if s["job"]:
                if j.job(s["job"])["state"] == "blocked" and all(
                    t["state"] not in ("failed", "unknown") for t in j.steps(s["job"])
                ):
                    j.db.execute("UPDATE jobs SET state='queued' WHERE id=?", (s["job"],))
                j.log(s["job"], "usage_acknowledged", actor, reason=body["request"])
        elif mode == "disable":
            expect(s["enabled"], "life_disabled")
            if job and key == s.get("handoff"):
                # No v2 work exists yet. The running legacy job keeps its original cadence.
                s.pop("handoff")
                s.pop("first", None)
                s.update(series=None, reason="disabled")
                job = None
            expect(not job or key == s["job"], "activity_already_scheduled")
            s.update(enabled=False, paused=False)
            if job:
                pending = any(t["state"] in ("running", "unknown") for t in j.steps(key))
                saved = j.step(key, 2)["state"] == "done"
                if pending or saved:
                    s["reason"] = "finishing"
                else:
                    j._change("cancel", dict(job=key, operation=body["operation"]))
                    s.update(job=None, reason="disabled")
        else:
            raise ValueError("invalid_control")
    else:
        c = clock.validate(body["config"])
        expect(
            any(
                m["id"] == c["model"]
                and m["selectable"]
                and (c["thinking"] == "default" or c["thinking"] in m["levels"])
                for m in catalog
            ),
            "model_unavailable",
        )
        if not s["enabled"]:
            if job:
                expect(body.get("transfer") == key and key != s["job"], "confirm_transfer")
                active = any(t["attempt"] is not None for t in j.steps(key))
                expect(job["state"] != "blocked", "finish_receipt_first")
                s.update(series=job["series"], paused=job["state"] == "paused")
                if active:
                    s.update(handoff=key, first=body.get("first", False), reason="handoff")
                else:
                    j._change("cancel", dict(job=key, operation=body["operation"]))
                j.log(key, "life_transfer", actor, reason=body["operation"])
            else:
                expect(not body.get("transfer"), "legacy_changed")
            s.update(enabled=True, config=c, rest=0, visits=[])
            if not s.get("handoff"):
                queue(j, s, now, key, body.get("first", False))
        else:
            # A failed availability probe submitted no request. A deliberate replacement
            # may resume that pending step without replaying successful decisions.
            if (
                s["reason"] in MODEL_WAITS
                and job
                and job["state"] == "queued"
                and not s.get("unknown")
                and (s["config"]["model"], s["config"]["thinking"]) != (c["model"], c["thinking"])
            ):
                prior = load(j, "lock:" + key)
                if prior:
                    put(j, "lock:" + key, dict(prior, config=c, version=s["version"] + 1))
                    j.log(key, "life_model_replaced", actor, reason=body["operation"])
            s["config"] = c
    s["version"] += 1
    put(
        j,
        "version:" + actor + ":" + str(s["version"]),
        dict(
            config=s["config"],
            enabled=s["enabled"],
            paused=s["paused"],
            operation=body["operation"],
            stamp=now,
        ),
    )
    refresh(j, s, now, changed=True,
            availability=action == "lifeControl" and body["control"] in ("pause", "resume"))
    return dict(
        ok=True,
        actor=actor,
        version=s["version"],
        job=s["job"],
        nextDue=j.job(s["job"])["due"] if s["job"] else None,
    )


def plan(j, actor, p, now, uid):
    s = state(j, actor)
    expect(
        isinstance(p, dict) and p.keys() <= {"id", "title", "when", "wake", "cancel", "expected"},
        "invalid_plan",
    )
    expect(
        ("id" not in p or (isinstance(p["id"], str) and p["id"] and type(p.get("expected")) is int))
        and type(p.get("cancel", False)) is bool,
        "invalid_plan",
    )
    key = p.get("id") or uid
    old = s["plans"].get(key)
    expect(
        (not p.get("id") and not old)
        or (old and not old["cancelled"] and old["version"] == p.get("expected")),
        "plan_changed",
    )
    if p.get("cancel") is True:
        expect(old, "invalid_plan")
        row = dict(old, cancelled=True, version=old["version"] + 1)
    else:
        title = p["title"]
        at = clock.instant(p["when"])
        expect(
            isinstance(title, str)
            and 0 < len(title.strip()) <= 180
            and title.isprintable()
            and type(p["wake"]) is bool
            and at > now,
            "invalid_plan",
        )
        row = dict(
            id=key,
            title=title,
            at=at,
            wake=p["wake"],
            cancelled=False,
            zone=s["config"]["zone"],
            version=1 if not old else old["version"] + 1,
        )
    row["updated"] = now
    s["plans"][key] = row
    refresh(j, s, now)
    return dict(ok=True, actor=actor, plan=row)


def snapshot(j, actor, now):
    from .life_budget import exhausted, totals

    s = state(j, actor)
    s.pop("legacy", None)  # Historical transfers remain in the journal only.
    if s.get("unknown"):
        # Look up the original reservation even across a day boundary. A
        # missing receipt cannot authorize replay or clear the owner's lock.
        s["pendingUsage"] = load(j, "use:" + actor + ":" + s["unknown"])
    job = current(j, actor)
    usage = totals(j, actor, s["config"], now, s.get("reset", 0))
    errors = []
    if job:
        # The queue records why it deferred the step. Today's allowance can
        # recover before the scheduled wake, including after a manual reset.
        budget = exhausted(s["config"], usage)
        if job["state"] == "queued" and s["reason"] in ("tokens", "time"):
            s["reason"] = budget or ("window" if clock.opening(s["config"], now) > now else "resume")
        for step in j.steps(job["id"]):
            error = step["error"]
            if step["state"] == "queued" and error in ("tokens", "time") and error != budget:
                continue
            if error:
                errors.append(error)
    rows = j.db.execute(
        """SELECT j.id,j.due,j.updated,j.outcome,j.topic,j.state,
            json_extract(f.result,'$.address') AS address, json_extract(c.result,'$.reason') AS reason,
            json_extract(c.result,'$.intent.minutes') AS planned
            FROM jobs j JOIN steps c ON j.id=c.job AND c.phase='choose'
            JOIN steps f ON j.id=f.job AND f.phase='save'
            WHERE j.mode='explore' AND c.actor=? AND j.state IN ('completed','cancelled')
            ORDER BY j.rowid DESC LIMIT 120""",
        (actor,),
    )
    return dict(
        ok=True,
        **s,
        now=now,
        history=[dict(r) for r in rows],
        usage=usage,
        globalPaused=actor in j.paused(),
        nextBase=clock.base(s["config"], now),
        current=job,
        missed=[
            dict(r)
            for r in j.db.execute(
                "SELECT job,stamp FROM events WHERE actor=? AND kind='missed' ORDER BY rowid DESC LIMIT 120",
                (actor,),
            )
        ],
        locked=load(j, "lock:" + s["job"]) if s["job"] else None,
        errors=errors,
    )
