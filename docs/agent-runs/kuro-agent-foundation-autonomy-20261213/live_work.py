"""Signed work probe on a disposable Host with live model providers and literature."""
import asyncio
import json
from uuid import uuid4
import time
import sys

from kuro_launcher.agent_work_contract import READS
from kuro_launcher.tool_review import sign_workspace


class Probe:
    def __init__(self, primary, wait, out, report):
        self.primary, self.wait, self.directory = primary, wait, out
        self.pending = {}
        self.results = report["work"] = []
        primary.message_received.connect(self.capture)

    def capture(self, row):
        if row.get("type") == "agent-work-result":
            self.pending[row["request_id"]] = row["result"]

    async def send(self, action, **kwargs):
        rid = uuid4().hex
        if action not in READS:
            kwargs.setdefault("operation", uuid4().hex)
        command = dict(action=action, **kwargs)
        signature = sign_workspace(self.primary.client_uid, rid, command)
        assert self.primary._send_json(dict(type="agent-work", request_id=rid, command=command, signature=signature))
        await self.wait(lambda: rid in self.pending, action, 30)
        result = self.pending.pop(rid)
        assert result["ok"], (action, result.get("error"), result.get("reason"))
        return result

    async def start(self, actors, topic, mode="research", **extras):
        op = uuid4().hex
        body = dict(topic=topic, mode=mode, actors=actors, operation=op, **extras)
        first = await self.send("create", **body)
        again = await self.send("create", **body)
        receipt = await self.send("receipt", operation=op)
        assert again["replay"] and receipt["receipt"] == first and first["job"] == op
        return op

    async def finish(self, key, wait_for=("completed", "blocked", "cancelled")):
        deadline = time.monotonic()+(1200 if "--voice" in sys.argv else 300)
        while True:
            job = (await self.send("detail", job=key))["job"]
            if job["state"] in wait_for and not (
                job["state"] == "blocked" and any(s["state"] == "running" for s in job["steps"])
            ):
                break
            if time.monotonic() > deadline:
                raise TimeoutError("work_completion")
            await asyncio.sleep(.25)
        (self.directory/(key+".json")).write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf8")
        rows = []
        for s in job["steps"]:
            result = s["result"]
            items = result.get("items", [])
            rows.append(dict(actor=s["actor"], phase=s["phase"], state=s["state"],
                started=s["started"], ended=s["finished"], error=s["error"], papers=len(items),
                abstracts=sum(bool(p["abstract"]) for p in items), source=items[0]["source"] if items else None,
                citations=result.get("citations"), usage=result.get("usage"), chars=len(result.get("text","")),
                speech=result.get("status"), growth=bool(result.get("growth"))))
        self.results.append(dict(id=key, state=job["state"], steps=rows, events=len(job["events"])))
        if "--short-context" not in sys.argv:
            assert job["state"] != "blocked", [r["error"] for r in rows]
        return job

    async def experiment(self, clients, submit):
        actors = list(clients)
        if "--local-lead" in sys.argv:
            assert "--third" in sys.argv
            actors.remove("mira_local")
            actors.insert(0, "mira_local")
        topic = "以檢索增強生成降低語言模型幻覺，如何評估檢索結果對回答可靠性的影響？"
        if "--compare" in sys.argv:
            topic = "多角色長期記憶如何驗證來源歸屬、跨日推理與更正"
        key = await self.start(actors, topic, evolve=True, speak="--voice" in sys.argv)
        # Normal chat on a different context while both authors are researching.
        await submit("yumi_01", "sendText", text="桌面並行實驗。用一句話說出自己的名字與風鈴，請不要記憶。", attachments=[])
        result = await self.finish(key)
        if "--short-context" in sys.argv:
            assert result["state"] == "blocked"
            failed, = (s for s in result["steps"] if s["state"] == "failed")
            assert (failed["actor"], failed["phase"], failed["error"]) == (
                "mira_local", "write", "model_local_context")
            assert "text" not in failed["result"]
            return key
        if "--voice" in sys.argv:
            assert all(s["result"]["status"] == "completed" for s in result["steps"] if s["phase"] == "speak")
        for actor in actors:
            phases = {s["phase"]:s["result"] for s in result["steps"] if s["actor"] == actor}
            evidence = {p["label"] for p in phases["read"]["items"]}
            assert phases["write"]["citations"] and set(phases["write"]["citations"]) <= evidence
            if actor == "mira_local":
                for phase in ("plan", "write"):
                    assert phases[phase]["provider"] == "ollama_llm"
                    assert phases[phase]["localEvidence"] and phases[phase]["model"] == "qwen2.5:7b"
                assert phases["write"]["localEvidence"] == phases["plan"]["localEvidence"]
        synthesis, = (s for s in result["steps"] if s["phase"] == "synthesis")
        assert synthesis["result"]["citations"] and synthesis["actor"] == actors[0]
        if "--local-lead" in sys.argv:
            assert synthesis["result"]["localEvidence"]["state"] == "ollama_catalog"
            assert synthesis["result"]["provider"] == "ollama_llm"
            body = synthesis["result"]["text"]
            assert all("評議 " + name in body for name in ("Kuro","Yuki","Mira"))
            assert all(part in body for part in ("綜合判斷","研究限制","後續驗證"))
        for actor in actors:
            history = await self.send("profile", actor=actor)
            version = history["current"]["version"]
            if version:
                baseline = await self.send("restore", actor=actor, version=0, expected=version)
                assert not (await self.send("profile", actor=actor))["current"]["traits"]
                await self.send("restore", actor=actor, version=version, expected=baseline["version"])
                assert history["current"]["traits"] == (await self.send("profile", actor=actor))["current"]["traits"]
        if "--extended" in sys.argv:
            await self.send("pauseAgent", actor=actors[0], paused=True)
            followup = await self.start(actors[:1], "比較兩人的方法，提出一個可重現的測試。", "discuss", parent=key)
            own = await self.start(actors[1:], "", evolve=True)
            waiting = (await self.send("detail", job=followup))["job"]
            assert not waiting["steps"][0]["attempt"]
            assert not any(r["kind"] == "accepted" for r in waiting["events"])
            await self.send("pauseAgent", actor=actors[0], paused=False)
            await asyncio.gather(self.finish(followup), self.finish(own))
            old = [c.context_id for c in clients.values()]
            await self.send("restartAgent", actor=actors[1])
            assert old[0] == clients[actors[0]].context_id and old[1] != clients[actors[1]].context_id
        return key

def seed_invalid(directory):
    """Write a torn result to one new synthetic journal before the owner opens it."""
    from contextlib import closing
    from open_llm_vtuber.agent_workspace.store import Journal
    db = directory / "work" / "state.sqlite3"
    assert not db.exists()
    key = uuid4().hex
    with closing(Journal(db)) as owner:
        owner.execute(dict(action="create", actors=["kuro_01"], mode="discuss",
                           topic="SYNTHETIC invalid", operation=key), {"kuro_01"}, {})
        owner.db.execute("UPDATE steps SET result='[' WHERE job=?", (key,))
    return key


async def verify_invalid(probe, bad, directory, report):
    import sqlite3
    from contextlib import closing
    overview = await probe.send("overview")
    assert overview["blocked"] == 1 and any(j["id"] == bad for j in overview["jobs"])
    detail = (await probe.send("detail", job=bad))["job"]
    assert detail["problem"] == "work_data_invalid" and detail["state"] == "blocked"
    uri = (directory / "work" / "state.sqlite3").resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        assert db.execute("SELECT attempt,result FROM steps WHERE job=?", (bad,)).fetchall() == [(None,"[")]
        assert db.execute("SELECT count(*) FROM events WHERE job=? AND kind='work_data_invalid'", (bad,)).fetchone() == (1,)
    assert (await probe.send("cancel", job=bad))["state"] == "cancelled"
    assert (await probe.send("overview"))["blocked"] == 0
    report["isolation"] = dict(rawPreserved=True, attempts=0, held=1, cancelled=True)
