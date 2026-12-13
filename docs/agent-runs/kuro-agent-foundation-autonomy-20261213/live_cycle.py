"""Exercise the real recurring work owner across host lifetimes in an isolated store."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time

LOCAL = timezone(timedelta(hours=8))


def fingerprint(job):
    return {str(s["seq"]): [s["attempt"], s["finished"], s["state"]] for s in job["steps"]}


async def cycle(probe, out: Path, prior: Path, actors, report):
    state = prior / "cycle.json"
    if out == prior:
        # Model a missed morning slot. No system clock changes or direct DB
        # inserts; the next due date and the restart are both real wall time.
        now = datetime.now(LOCAL)
        start = now.replace(hour=0, minute=4, second=0, microsecond=0)
        assert start < now
        key = await probe.start(
            actors, "多語長期對話記憶如何追溯發話者，評估跨日時序與來源歸屬錯誤？",
            startAt=int(start.timestamp()), repeatDays=1, source="auto", evolve=True,
        )
        job = await probe.finish(key)
        assert job["outcome"] == "published" and job["nextJob"]
        next_job = (await probe.send("detail", job=job["nextJob"]))["job"]
        assert next_job["due"] == int((start + timedelta(days=1)).timestamp() * 1000)
        assert next_job["state"] == "queued" and not any(s["attempt"] for s in next_job["steps"])
        data = dict(first=key, second=job["nextJob"], due=next_job["due"], firstSteps=fingerprint(job),
                    local=now.isoformat(), expected=actors,
                    versions={actor: (await probe.send("profile", actor=actor))["current"]["version"] for actor in actors})
        state.write_text(json.dumps(data, indent=2), encoding="utf8")
        report["cycle"] = data
        return

    data = json.loads(state.read_bytes())
    assert time.time() * 1000 >= data["due"] and actors == data["expected"]
    first = (await probe.send("detail", job=data["first"]))["job"]
    assert data["firstSteps"] == fingerprint(first)
    job = await probe.finish(data["second"])
    assert job["parent"] == first["id"] and job["series"] == first["series"]
    assert job["outcome"] in ("unchanged", "published") and job["nextJob"]
    assert all(s["started"] is None or s["started"] >= data["due"] for s in job["steps"])
    starts = [e["step"] for e in job["events"] if e["kind"] == "started"]
    assert len(starts) == len(set(starts))
    assert bool(job["unread"]) == (job["outcome"] == "published")
    for s in job["steps"]:
        if s["phase"] == "plan":
            assert s["result"]["selfVersion"] == data["versions"][s["actor"]]
    successor = (await probe.send("detail", job=job["nextJob"]))["job"]
    assert successor["state"] == "queued" and not any(s["attempt"] for s in successor["steps"])
    await probe.send("cancel", job=job["nextJob"])
    overview = await probe.send("overview")
    assert len(overview["jobs"]) == 3 and not overview["working"]
    assert next(j["state"] for j in overview["jobs"] if j["id"] == successor["id"]) == "cancelled"
    report["cycle"] = dict(firstPreserved=True, starts=len(starts), outcome=job["outcome"],
                           due=data["due"], nextCancelled=True, unread=overview["unread"])
