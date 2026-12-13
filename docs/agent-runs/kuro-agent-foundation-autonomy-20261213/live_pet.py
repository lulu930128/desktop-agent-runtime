"""Launch the real Pet main/preload/renderer with a fresh user profile."""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import Request, urlopen
from uuid import uuid4

from kuro_launcher.agent_profiles import presentation_bindings


class ProbePet:
    def __init__(self, out, controller, port):
        self.out = out
        self.instance = uuid4().hex
        self.metrics = []
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        assert port not in {23456, 23567} and self.port not in {23456, 23567}
        cfg = controller.cfg
        agents = controller._presentation_agents()
        self.actors = tuple(uid for uid, spec in agents.items() if not spec.headless)
        roles = presentation_bindings(cfg, controller.character_records, agents)
        assert roles and len(roles) == len(self.actors)
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
            "TEMP", "TMP", "COMSPEC", "PROGRAMFILES", "PROGRAMFILES(X86)", "SYSTEMDRIVE", "USERNAME"
        }}
        env.update(KURO_PET_INSTANCE_ID=self.instance, KURO_PROBE_DIR=str(out),
                   KURO_PRESENTATIONS=json.dumps(roles), KURO_PET_CONTROL_HOST="127.0.0.1",
                   KURO_PET_CONTROL_PORT=str(self.port), KURO_BACKEND_BASE_URL=f"http://127.0.0.1:{port}",
                   KURO_BACKEND_WS_URL=f"ws://127.0.0.1:{port}/client-ws?client_role=pet-presentation")
        self.small = "--group" in sys.argv or "--small-pet" in sys.argv
        if self.small:
            env["KURO_PROBE_SMALL"] = "1"
        exe = cfg.pet_electron_dir / "node_modules/electron/dist/electron.exe"
        with (out / "pet.log").open("ab") as stream:
            self.proc = subprocess.Popen([str(exe), str(Path(__file__).with_name("pet_probe.cjs"))],
                cwd=cfg.pet_electron_dir, env=env, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT)
        self.watching = None

    def read(self, actor, route="status", **command):
        request = Request(f"http://127.0.0.1:{self.port}/{route}?agent_id={actor}")
        if command:
            request.add_header("Content-Type", "application/json")
            request.data = json.dumps(dict(agentId=actor, expectedInstanceId=self.instance, **command)).encode()
        reply = json.load(urlopen(request, timeout=4))
        if route == "status":
            assert reply["pid"] == self.proc.pid and reply["instanceId"] == self.instance
            assert reply["agentId"] == actor
        return reply

    async def ready(self):
        actors = self.actors
        for _ in range(240):
            if self.proc.poll() is not None:
                raise RuntimeError("pet_exit")
            try:
                rows = [await asyncio.to_thread(self.read, uid) for uid in actors]
                if all(r["capabilities"]["pet"]["state"] == "ready" and not r.get("placing")
                       and r.get("petPlacementBounds") and r["renderer"].get("wsConnected")
                       and r["renderer"]["playback"]["confUid"] == uid for uid, r in zip(actors, rows)):
                    break
            except OSError:
                pass
            await asyncio.sleep(.2)
        else:
            raise TimeoutError("pet_not_ready")
        assert len({row["presentationInstance"] for row in rows}) == len(actors)
        assert len({tuple(row["petAnchor"].values()) for row in rows}) == len(actors)
        from kuro_launcher.runtime_revision import inventory
        expected = inventory(Path(__file__).resolve().parents[3], ("pet", "presentation"))
        assert all(r.get("bootInputs") == expected for r in rows)
        (self.out / "pet-ready.json").write_text(json.dumps(rows), encoding="utf8")
        if self.small:
            for uid, row in zip(actors,rows):
                assert row["petWindowPolicy"]["visible"]
                result = await asyncio.to_thread(self.read, uid, "command", action="set-force-ignore-mouse",
                                                  enabled=True, expectedPresentation=row["presentationInstance"])
                assert result["ok"] and (await asyncio.to_thread(self.read, uid))["forceIgnoreMouse"]
            if len(actors) == 2:
                a,b = [r["petPlacementBounds"] for r in rows]
                assert a["left"] >= b["right"] or b["left"] >= a["right"]
            self.watching = asyncio.create_task(self.observe(actors))
            return
        assert (await asyncio.to_thread(self.read, actors[1], "command", action="hide-pet"))["ok"]
        assert not (await asyncio.to_thread(self.read, actors[1]))["petWindowPolicy"]["visible"]
        assert (await asyncio.to_thread(self.read, actors[0]))["petWindowPolicy"]["visible"]
        assert (await asyncio.to_thread(self.read, actors[1], "command", action="show-pet"))["ok"]
        await self.placement(actors, rows)
        await self.appearance(actors)
        self.watching = asyncio.create_task(self.observe(actors))

    async def placement(self, actors, rows):
        first, second = actors
        a, b = rows
        assert a["petZoomScale"] == .85 and b["canRestorePlacement"]
        assert b["petPlacementBounds"]["left"] > a["petPlacementBounds"]["right"]
        async def command(action):
            reply = await asyncio.to_thread(self.read, second, "command", action=action,
                expectedPresentation=b["presentationInstance"])
            assert reply["ok"], action
        async def settled(uid):
            for _ in range(60):
                state = await asyncio.to_thread(self.read, uid)
                info = (await asyncio.to_thread(self.read, uid, "live2d-inspector"))["snapshot"]
                if (info["ready"] and state["petEnvelopeTransformRevision"] == info["transformRevision"]
                        == state["petTransformRevision"] and state["petPlacementBounds"]):
                    assert abs(info["zoomScale"] - state["petZoomScale"]) < .00001
                    return state
                await asyncio.sleep(.08)
            raise TimeoutError("placement_not_observed")
        await command("arrange-pet")
        await command("restore-placement")
        restored = await settled(second)
        assert not restored["canRestorePlacement"] and restored["petZoomScale"] == 1
        assert restored["petAnchor"] != b["petAnchor"]
        await command("arrange-pet")
        moved = await settled(second)
        assert moved["canRestorePlacement"]
        for key in ("x","y"):
            assert abs(moved["petAnchor"][key]-b["petAnchor"][key]) < 1
        peer = await settled(first)
        assert peer["petAnchor"] == a["petAnchor"] and peer["petZoomScale"] == a["petZoomScale"]
        (self.out / "placement.json").write_text(json.dumps([{
            k:r.get(k) for k in ("agentId","petAnchor","petZoomScale","petPlacementBounds","petModelScreenBounds")
        } for r in (peer,restored,moved)]), encoding="utf8")

    async def appearance(self, actors):
        # In this disposable Electron instance only, verify actual Cubism values.
        k, y = actors
        async def command(uid, action, **body):
            return (await asyncio.to_thread(self.read, uid, "command", action=action, **body))["ok"]
        async def values(uid):
            snapshot = (await asyncio.to_thread(self.read, uid, "live2d-inspector"))["snapshot"]
            return {p["id"]: p["value"] for p in snapshot["model"]["parameters"]}
        assert not await command(y, "set-outfit", outfitId="hoodie", parameterId="Param10", value=1)
        assert not await command(y, "set-expression", expressionId="cry")
        assert await command(y, "set-expression", expressionId="happy", parameters={"Param6":1})
        assert await command(k, "set-expression", expressionId="angry")
        assert await command(k, "set-outfit", outfitId="hoodie")
        changes = {}
        for _ in range(36):
            a, b = await asyncio.gather(values(k), values(y))
            changes = dict(hoodie=a.get("Param10"), anger=a.get("Param7"), smile=b.get("Paramsmileshy"))
            if a.get("Param10",0) > .9 and a.get("Param7",0) > .4 and b.get("Paramsmileshy",0) > .3:
                break
            await asyncio.sleep(.1)
        (self.out/"appearance.json").write_text(json.dumps(changes), encoding="utf8")
        assert "Param10" not in b and "Param7" not in b and "Paramsmileshy" not in a
        assert changes["hoodie"] > .9 and changes["anger"] > .4 and changes["smile"] > .3
        assert await command(k, "set-expression", expressionId="neutral")
        assert await command(y, "set-expression", expressionId="neutral")
        assert await command(k, "set-outfit", outfitId="normal")

    async def observe(self, actors):
        while True:
            for actor in actors:
                try:
                    data = (await asyncio.to_thread(self.read, actor, "live2d-inspector"))["snapshot"]
                    model = data["model"]
                    mouth = [r.get("value") for r in model["parameters"] if r.get("id") in model["lipSyncParameterIds"]]
                    self.metrics.append([time.monotonic(), actor, model["performance"], mouth])
                except (OSError, KeyError, TypeError):
                    pass
            await asyncio.sleep(.09)

    async def close(self):
        if self.watching:
            self.watching.cancel()
            await asyncio.gather(self.watching, return_exceptions=True)
        (self.out / "pose.json").write_text(json.dumps(self.metrics), encoding="utf8")
        (self.out / "close").touch()
        await asyncio.to_thread(self.proc.wait, 20)


async def start_pet(out, controller, port, wait):
    pet = ProbePet(out, controller, port)
    try:
        await pet.ready()
        return pet
    except BaseException:
        await pet.close()
        raise

async def stop_during_playback(pet, clients, adapters, submit, wait, events, report):
    """Interrupt a playing or synthesized role; keep the peer live."""
    import re
    from open_llm_vtuber.chat_history_manager import get_history

    prompts = {
        "kuro_01": "請簡短講一段三句的童話，主角是星星，讓句子自然有畫面感。",
        "yumi_01": "請簡短講一段三句的童話，主角是雪人，讓句子自然有畫面感。",
    }
    prepared = "--cancel-prepared" in sys.argv
    first, second = ("yumi_01", "kuro_01") if "--lead-yuki" in sys.argv else ("kuro_01", "yumi_01")
    if prepared:
        prompts[first] = "講一個約一百字的短篇童話。小雪人在夜裡把迷路的星星送回天空，描述路上的遭遇與回家後的心情。"
        prompts[second] = "只回覆「流星來了」。"
        await submit(first, "sendText", text=prompts[first], attachments=[])
        await wait(lambda: any(m.startswith("speech_timing event=tts_request") for _,m in report["receipts"]),
                   "lead_generating", 90)
        await submit(second, "sendText", text=prompts[second], attachments=[])
    elif "--lead-yuki" in sys.argv:
        await submit("yumi_01", "sendText", text=prompts["yumi_01"], attachments=[])
        await wait(lambda: any(m.startswith("speech_timing event=tts_request") for _,m in report["receipts"]),
                   "yuki_generating", 90)
        await submit("kuro_01", "sendText", text=prompts["kuro_01"], attachments=[])
    else:
        await asyncio.gather(*(submit(uid,"sendText",text=msg,attachments=[]) for uid,msg in prompts.items()))
    def playing():
        return [(t, match[1]) for t, message in report["receipts"] if (
            match := re.search(r"speech_playback_segment request_id=(\w+) segment=\d+ phase=playing",message))]
    await wait(playing,"first_playing",180)
    first_at, request = playing()[0]
    await wait(lambda: all(any(e.get("speech_request_id") for _,e in rows) for rows in events.values()),
               "both_requests", 30)
    ids = {uid: {e["speech_request_id"] for _,e in rows if e.get("speech_request_id")}
           for uid, rows in events.items()}
    actor, = [uid for uid in clients if request in ids[uid]]
    other, = [uid for uid in clients if uid != actor]
    assert len(ids[other]) == 1 and not ids[actor] & ids[other]
    peer_request, = ids[other]
    if prepared:
        assert (actor, other) == (first, second)
        actor, other, request, peer_request = other, actor, peer_request, request
        def observed(name):
            return [(t,m) for t,m in report["receipts"]
                    if m.startswith("speech_timing event="+name+" ") and "request_id="+request in m]
        await wait(lambda: observed("tts_playback_wait") or any(key == request for _,key in playing()),
                   "prepared_while_peer_playing",120)
        assert observed("tts_playback_wait") and not observed("websocket_audio_sent")
        assert any("available=True" in m for t,m in observed("tts_complete"))
    info = report["interruption"] = dict(actor=actor, other=other, first=first_at, original=request, peer=peer_request)
    if prepared:
        info["prepared"] = observed("tts_playback_wait")[0][0]
    await submit(actor, "control", action="interrupt", payload={})
    await wait(lambda: adapters[actor].chat_state()["speechStatus"] == "interrupted", "interrupt", 10)
    info["stopped"] = next(t for t,e in events[actor] if e.get("status")=="interrupted")
    await wait(lambda: any(e.get("text") == "conversation-chain-end" for _,e in events[other]), "peer_complete")
    info["status"] = adapters[other].chat_state()["speechStatus"]
    info["missing"] = [e.get("missing_segments") for _,e in events[other] if e.get("missing_segments")]
    assert info["status"] == "completed"
    assert any(key == peer_request for _,key in playing())
    assert all(e.get("status") != "interrupted" for _,e in events[other])
    assert not any(key == request and t > info["stopped"] for t,key in playing())
    for uid in clients:
        history = get_history(uid, clients[uid].current_history_uid, strict=True)
        human, = [r for r in history if r["role"]=="human"]
        answer, = [r for r in history if r["role"]=="ai"]
        assert human["turn_id"] == answer["turn_id"] and human["content"] == prompts[uid]
        assert answer["content"] == adapters[uid].chat_state()["latestAssistantText"]
    # The interrupted role must accept a new, separately identified turn.
    await submit(actor, "sendText",text="只回覆「下次見」。",attachments=[])
    def completed():
        return [e for _,e in events[actor] if e.get("type")=="speech-status" and e.get("status")=="completed"
                and e.get("speech_request_id") not in ids[actor]]
    await wait(completed,"next_speech")
    info["next"] = completed()[0]["speech_request_id"]
    assert info["next"] != peer_request and "下次見" in adapters[actor].chat_state()["latestAssistantText"]
    await wait(lambda: adapters[actor].activity() == "idle","stopped_actor_returned")
    for uid in clients:
        status = await asyncio.to_thread(pet.read,uid)
        assert status["renderer"]["playback"]["confUid"] == uid
    info["busy"] = sum("Central voice unavailable: reason=busy" in m for _, m in report["receipts"])
    if prepared:
        info["sentAfterCancel"] = len(observed("websocket_audio_sent"))
        info["peerEnded"] = max(t for t,m in report["receipts"]
                                 if "request_id="+peer_request in m and "phase=ended" in m)
        assert first_at <= info["prepared"] <= info["stopped"] <= info["peerEnded"]
        assert not info["sentAfterCancel"] and not any(key == request for _,key in playing())
        assert not info["busy"]
    elif "--lead-yuki" in sys.argv:
        assert actor == "yumi_01"

async def research_voice(pet, clients, adapters, submit, wait, events, report):
    """Use real completion, Japanese render, central synthesis and both renderers."""
    from open_llm_vtuber.chat_history_manager import get_history
    prompts = {
        "kuro_01":"以下是虛構的研究摘要，請用原文回覆、不加前後說明。星光資料缺少分組方式與每一題的計分方法，不能直接當成評估基準。",
        "yumi_01":"虛構研究在報告裡只留下摘要，雨滴資料缺少標註規則和實驗條件，不能直接當成評估基準。請用繁體中文一句話保留「雨滴」、缺少的項目和限制。",
    }
    import sys
    from unittest.mock import patch
    from open_llm_vtuber.conversations import speech_recovery as recovery
    from open_llm_vtuber.conversations.speech_presentation import _unspoken_flags
    recovered = report["recoveredSpeech"] = []
    recover = recovery.recover_speech_lane
    async def require_translation(lane, **kwargs):
        # Explicitly simulate a provider without a final speech footer.
        # Both the primary completion and recovery use the live role model.
        result = await recover(dict(state="missing",text=""), **kwargs)
        gaps = _unspoken_flags(kwargs["display"], result.get("text",""))
        recovered.append(dict(state=result["state"], repairs=kwargs["metrics"]["repair_requests"],
                              gaps=sorted(gaps), voiceChars=len(result.get("text",""))))
        return result
    render = require_translation if "--exercise-render" in sys.argv else recover
    with patch.object(recovery, "recover_speech_lane", render):
        await asyncio.gather(*(submit(uid,"sendText",text=text,attachments=[]) for uid,text in prompts.items()))
        await wait(lambda: all(any(e.get("text")=="conversation-chain-end" for _,e in rows)
                               for rows in events.values()), "research_voice", 300)
    if "--exercise-render" in sys.argv:
        assert len(recovered)==2 and not any(s["gaps"] for s in recovered)
    checks = report["researchVoice"] = {}
    for actor, word, other in (("kuro_01","星光","雨滴"),("yumi_01","雨滴","星光")):
        history = get_history(actor, clients[actor].current_history_uid, strict=True)
        human, answer = [r for r in history if r["role"] in ("human","ai")]
        state = adapters[actor].chat_state()
        ids = {m["speech_request_id"] for _,m in events[actor] if m.get("speech_request_id")}
        ack = [m for _,m in events[actor] if m["type"]=="speech-status" and m.get("status")=="completed"]
        renderer = (await asyncio.to_thread(pet.read,actor))["renderer"]
        phases = [m for _, m in events[actor] if m["type"] == "speech-playback"]
        if "--probe-progress" in sys.argv:
            assert phases and phases[0]["playing"] is True and phases[-1]["playing"] is False
            assert all(m["speech_request_id"] in ids and m["turn_id"] == human["turn_id"]
                       and m["conversation_scope"]["conf_uid"] == actor for m in phases)
        checks[actor] = dict(requests=list(ids),status=state["speechStatus"],
                             progress=[m["playing"] for m in phases],
                             owner=renderer["playback"]["confUid"],acks=len(ack),
                             display=(word in state["latestAssistantText"] and other not in state["latestAssistantText"]),
                             history=(human["turn_id"]==answer["turn_id"] and human["content"]==prompts[actor]
                                      and answer["content"]==state["latestAssistantText"]))
    for actor,item in checks.items():
        assert item["status"]=="completed" and item["acks"] and item["owner"]==actor
        assert item["history"] and item["display"] and len(item["requests"])==1
    assert len({item["requests"][0] for item in checks.values()})==len(clients)

async def drop_renderer(handler, pet, clients, adapters, submit, wait, events, report):
    """Close one live Pet WS mid-playback. The peer and next turn must still play."""
    import re
    from open_llm_vtuber.chat_history_manager import get_history

    actor, peer = ("yumi_01", "kuro_01") if "--lead-yuki" in sys.argv else ("kuro_01", "yumi_01")
    initial, = handler.desktop.recipients(actor).items()
    other, = handler.desktop.recipients(peer)
    details = report["reconnect"] = dict(actor=actor, peer=peer)

    def playing():
        return [(t, m[1], int(m[2])) for t, msg in report["receipts"]
                if (m := re.search(r"speech_playback_segment request_id=(\w+) segment=(\d+) phase=playing", msg))]

    def ended(uid):
        return [e for _, e in events[uid] if e.get("text") == "conversation-chain-end"]

    def statuses(uid):
        return [e for _, e in events[uid] if e.get("reason") == "playback_result"]

    def output(request):
        return next(o for o in handler.primary_outputs.values() if o.request_id == request)

    first = "請用四個完整的短句，講一段小松鼠找到星星的睡前故事。"
    second = "用三個句子，講一則雨中撐傘的小貓故事。"
    await submit(actor, "sendText", text=first, attachments=[])
    await wait(playing, "first_playback", 120)
    t, original, segment = playing()[0]
    stream = output(original)
    assert stream.identity["conf_uid"] == actor and not stream.completed.is_set()
    details.update(old=original, playingAt=t, segment=segment)
    await submit(peer, "sendText", text=second, attachments=[])
    assert not stream.completed.is_set()
    await initial[1].close(code=1012)
    await wait(lambda: initial[0] not in handler.client_connections, "first_gone", 15)
    await wait(lambda: handler.desktop.recipients(actor), "reconnect", 30)
    (new_id, new_socket), = handler.desktop.recipients(actor).items()
    details.update(newConnection=new_id != initial[0], peerKept=other in handler.desktop.recipients(peer))
    assert details["newConnection"] and details["peerKept"]
    await wait(lambda: ended(actor) and statuses(actor), "interrupted_request_return")
    receipt, = statuses(actor)
    details.update(status=receipt["status"], missing=receipt["missing_segments"])
    assert receipt["speech_request_id"] == original and receipt["status"] == "unavailable"
    assert segment in details["missing"] and new_id not in stream.delivered_audio
    await wait(lambda: any(key != original for _, key, _ in playing()), "peer_playback")
    _, peer_request, _ = next(item for item in playing() if item[1] != original)
    other_output = output(peer_request)
    assert other_output.identity["conf_uid"] == peer
    assert not other_output.completed.is_set()
    await wait(lambda: adapters[actor].activity() == "idle", "actor_available", 30)
    await submit(actor, "sendText", text="只回覆「晚安，明天見」。", attachments=[])
    await wait(lambda: len({e["speech_request_id"] for _, e in events[actor] if e.get("speech_request_id")}) > 1,
               "next_request", 20)
    current, = {e["speech_request_id"] for _, e in events[actor]
                if e.get("speech_request_id") and e["speech_request_id"] != original}
    active = output(current)
    assert not active.completed.is_set()
    # Inject two stale packets at the real inbound boundary, never as evidence
    # of playback. Both final receipts must come from the real renderer.
    for request in (original,peer_request):
        await handler._route_message(new_socket, new_id, {
            "type": "frontend-playback-complete", "status": "interrupted",
            "request_id": request, "ended_segments": [segment],
        })
        assert new_id not in other_output.early_interrupts and new_id not in active.early_interrupts
        assert not active.completed.is_set()
    await wait(lambda: ended(peer) and len(ended(actor)) == 2, "both_complete")
    recovered = statuses(actor)[-1]
    normal, = statuses(peer)
    details.update(peerRequest=peer_request, next=current, peerStatus=normal["status"],
                   recovered=recovered["status"], lateIgnored=True)
    for uid, key, item, length, rec in (
        (peer, peer_request, normal, 2, other),
        (actor, current, recovered, 4, new_id),
    ):
        assert item["status"] == "completed" and item["speech_request_id"] == key
        assert any(k == key for _, k, _ in playing())
        assert any(f"speech_pet_receipt request_id={key} status=completed" in m for _,m in report["receipts"])
        assert not item["missing_segments"]
        assert rec in handler.desktop.recipients(uid)
        history = get_history(uid, clients[uid].current_history_uid, strict=True)
        assert len(history) == length and history[0]["content"] == (first if uid == actor else second)
        assert history[-1]["content"] == adapters[uid].chat_state()["latestAssistantText"]
        assert all(r["content"] and r["turn_id"] == history[i//2*2]["turn_id"]
                   for i,r in enumerate(history))
        status = await asyncio.to_thread(pet.read,uid)
        assert status["renderer"]["wsConnected"] and status["renderer"]["playback"]["confUid"] == uid
    assert "晚安" in adapters[actor].chat_state()["latestAssistantText"]
    assert len({original,peer_request,current}) == 3
    if "--probe-progress" in sys.argv:
        phases = details["phases"] = {}
        for key, uid in ((original, actor), (peer_request, peer), (current, actor)):
            updates = [m for _, m in events[uid]
                       if m["type"] == "speech-playback" and m["speech_request_id"] == key]
            assert all(m["conversation_scope"]["conf_uid"] == uid for m in updates)
            phases[key] = [m["playing"] for m in updates]
            assert updates and phases[key][0] and not phases[key][-1]
        assert all(adapters[uid].activity() == "idle" for uid in (actor, peer))
    tagged = [m for _,m in report["receipts"] if "request_id="+original in m]
    details["requested"] = sum("event=tts_request " in m for m in tagged)
    details["skipped"] = sum("event=tts_skip_closed " in m for m in tagged)
    details["petDeliveries"] = sum(m.startswith("speech_delivery ") for m in tagged)
    if "--require-skipped" in sys.argv:
        assert details["skipped"] > 0
    assert details["petDeliveries"] == 1
