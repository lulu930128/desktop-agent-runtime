"""Isolated Qt transport → live model. Explicit opt-in, no production chat or grants."""
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
VT = ROOT / "Open-LLM-VTuber"
sys.path[:0] = [str(ROOT), str(VT / "src"), str(VT)]


def setup(directory):
    import launcher_qt
    launcher_qt._load_env()
    for key in list(os.environ):
        if key.startswith("KURO_"):
            del os.environ[key]
    os.environ.update(KURO_MEMORY_ROOT=str(directory / "memory"),
                      KURO_LAUNCHER_SETTINGS_FILE=str(ROOT / "kuro_launcher.settings.yaml"))
    if "--rank" in sys.argv:
        from kuro_launcher.memory_profiles import configure_memory_profiles
        configure_memory_profiles(os.environ, VT)
        assert os.environ.get("KURO_MEMORY_ENCODER_DIR") and os.environ.get("KURO_MEMORY_RERANKER_DIR")
    shutil.copyfile(VT / "model_dict.json", directory / "model_dict.json")
    from kuro_launcher.agent_profiles import compose_profile
    from kuro_launcher.config import load_config
    from kuro_launcher.qt_controller import QtLauncherController
    from open_llm_vtuber.config_manager import Config
    from open_llm_vtuber.conversations import speech_failure_log
    speech_failure_log._LOG_PATH = directory / "private" / "speech.jsonl"
    cfg = load_config(ROOT / "kuro_launcher.settings.yaml")
    c = QtLauncherController.__new__(QtLauncherController)
    c.cfg, c.log = cfg, lambda *_: None
    c.reload_profiles()
    if "--third" in sys.argv:
        from live_roster import from_files
        assert "--tools" not in sys.argv
        config = Config(**from_files(c, directory))
        os.chdir(directory)
        return config, c
    result = {}
    for uid in ("kuro_01", "yumi_01"):
        char, = (v for v in c.character_records.values() if v.conf_uid == uid)
        data, role = compose_profile(cfg, char, c.selected_project(), c.desktop_agents[uid],
                                     "normal", cfg.openai_default_model)
        basic = role["agent_config"]["agent_settings"]["basic_memory_agent"]
        if "--tools" in sys.argv:
            from live_tools import configure
            configure(VT, directory, uid, basic)
        else:
            basic["use_mcpp"] = False
        data["silent"] = "--voice" not in sys.argv
        result[uid] = data
    primary_profile = result.pop("kuro_01")
    primary_profile["desktop_aliases"] = {
        alias.casefold(): key for key, spec in c.desktop_agents.items()
        for alias in spec.aliases if key == "kuro_01" or key in result
    }
    config = Config(**primary_profile, desktop_agents=result)
    os.chdir(directory)
    return config, c


async def main(out):
    from loguru import logger
    logger.remove()
    config, controller = setup(out)
    if "--team-memory" in sys.argv:
        assert "--team-sources" in sys.argv and "--memory" not in sys.argv
        from live_memory import desktop_owner, K, Y
        from long_memory import FIRST, distractions, submit_all
        from open_llm_vtuber import personal_experience as xp
        with desktop_owner(out, config.character_config.active_project_id) as (project, _):
            submit_all([FIRST, *distractions(103)], project=project)
            for actor in (K, Y):
                control = xp.context(actor, project, "回顧我今年的成長和進展。")
                timeline = json.loads(control.split("\n", 1)[1])["timeline"]
                assert timeline["total"] == 104 and len(timeline["items"]) == 12
            await run_session(out, config, controller)
        return
    if "--memory" in sys.argv:
        from live_memory import desktop_owner
        with desktop_owner(out, config.character_config.active_project_id) as owner:
            if "--archive" in sys.argv:
                from long_memory import distractions, submit_all
                submit_all(distractions(103), project=owner[0])
            await run_session(out, config, controller, owner)
        return
    await run_session(out, config, controller)


@contextmanager
def assistant_settings(controller, out):
    from types import SimpleNamespace
    from kuro_core.api_server import CoreApiServer
    from kuro_core.assistant_settings import AssistantSettings
    from kuro_launcher.core_runtime import CoreRuntime
    runtime = controller.core_runtime = CoreRuntime(SimpleNamespace(), lambda _: None)
    api = CoreApiServer(port=0, token=runtime.token)
    runtime.cfg.core_port = api.port
    settings = AssistantSettings(out / "settings.sqlite3")
    settings.register_routes(api)
    api.start()
    try:
        yield settings
    finally:
        api.stop()


async def run_session(out, config, controller, owner=None):
    from loguru import logger
    if {"--work", "--window", "--third", "--tools"} & set(sys.argv):
        from kuro_launcher.tool_review import launcher_verifier, VERIFY_ENV
        os.environ[VERIFY_ENV] = launcher_verifier()
        work_root = out
        if "--resume-work" in sys.argv:
            prior = sys.argv[sys.argv.index("--resume-work")+1]
            assert re.fullmatch(r"session-\d+", prior)
            work_root = (out.parent/prior).resolve(strict=True)
            assert work_root.parent == out.parent.resolve()
            assert (work_root/"work"/"state.sqlite3").is_file()
        if "--bibliography" in sys.argv or "--mixed-papers" in sys.argv:
            import sqlite3
            from contextlib import closing
            assert work_root != out and "--window" in sys.argv and "--work" not in sys.argv
            if "--mixed-papers" in sys.argv:
                assert "--third" in sys.argv
                published = json.loads((work_root/"report.json").read_bytes())["work"][0]["id"]
            else:
                published = json.loads((work_root/"cycle.json").read_bytes())["second"]
            assert re.fullmatch(r"[a-f0-9]{32}", published)
            source = (work_root/"work/state.sqlite3").as_uri() + "?mode=ro"
            (out/"work").mkdir(exist_ok=True)
            with closing(sqlite3.connect(source, uri=True)) as src, closing(
                sqlite3.connect(out/"work/state.sqlite3")
            ) as dest:
                src.backup(dest)
                published_day, = dest.execute(
                    "SELECT date(stamp/1000, 'unixepoch', 'localtime') FROM events WHERE job=? AND kind='published'",
                    (published,),
                ).fetchone()
                assert not dest.execute("SELECT id FROM jobs WHERE state IN ('queued','running')").fetchall()
            work_root = out
        if "--bad-job" in sys.argv:
            from live_work import seed_invalid
            assert work_root == out and "--work" in sys.argv
            invalid = seed_invalid(out)
        os.environ["KURO_AGENT_WORK_FILE"] = str(work_root/"work"/"state.sqlite3")
    import uvicorn
    from fastapi import FastAPI
    from PySide6.QtCore import QCoreApplication, Qt
    from kuro_launcher.qt_chat_client import QtRuntimeChatClient
    from kuro_launcher.qt_web_adapter import QtOwnerAdapter
    from open_llm_vtuber.service_context import ServiceContext
    from open_llm_vtuber.routes import init_client_ws_route
    from open_llm_vtuber.chat_history_manager import get_history
    from open_llm_vtuber.agent.stateless_llm.openai_compatible_llm import AsyncLLM

    if "--window" in sys.argv:
        from PySide6.QtWidgets import QApplication
        from kuro_launcher.qt_web_release import prepare_owner_presentation
        bundle = prepare_owner_presentation(ROOT)
        qt = QApplication([])
    else:
        qt = QCoreApplication.instance() or QCoreApplication([])
    events, usage, calls, errors, receipts = {}, [], [], [], []
    start = time.monotonic()
    def now():
        return round(time.monotonic() - start, 4)
    completions = []
    if "--rapid-turns" in sys.argv:
        from open_llm_vtuber.conversations import single_conversation
        formation = single_conversation.finish_pending_turns
        def slow_formation(actor, history, turn, *args, **kwargs):
            row = dict(actor=actor, start=now())
            completions.append(row)
            try:
                # Simulate a slower local writer. Keep the real formation logic.
                if actor == "kuro_01":
                    time.sleep(.4)
                return formation(actor, history, turn, *args, **kwargs)
            finally:
                row["end"] = now()
        single_conversation.finish_pending_turns = slow_formation

    def log(record):
        m = record.record["message"]
        if m.startswith("llm_usage "):
            usage.append({k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", m)})
        if record.record["level"].name in ("ERROR", "CRITICAL"):
            errors.append([record.record["function"], record.record["line"]])
        if m.startswith(("speech_playback_segment ", "speech_pet_receipt ", "speech_delivery ",
                         "speech_timing event=tts_", "speech_timing event=websocket_audio_sent", "Central voice unavailable: ", "Central voice synthesis passed: ")):
            receipts.append((now(), m))
    logger.add(log, level="INFO")
    complete = AsyncLLM.chat_completion
    async def measured(self, *args, **kwargs):
        row = dict(model=self.model, start=now(), instance=id(self),
                   local=str(self.base_url).startswith("http://127.0.0.1:11434/"))
        if "--tools" in sys.argv:
            api_tools = kwargs.get("tools") or []
            row["offered"] = [item["function"]["name"] for item in api_tools]
            row["callable"] = len([name for name in row["offered"] if name != "kuro_discover"])
        if "--group" in sys.argv:
            from live_group import observe
            row["group"] = observe(kwargs.get("messages", args[0] if args else []),
                                    kwargs.get("system", args[1] if len(args) > 1 else ""))
        if "--profile-cycle" in sys.argv:
            from live_profile import observe
            row["note"] = observe(kwargs.get("messages", args[0] if args else []),
                                  kwargs.get("system", args[1] if len(args) > 1 else ""))
        if "--history-tool" in sys.argv:
            from live_tools import BADGES
            messages = kwargs.get("messages", args[0] if args else [])
            system = kwargs.get("system", args[1] if len(args) > 1 else "")
            row["badgeScope"] = [uid for uid, token in BADGES.items() if token in str([messages, system])]
            assert len(row["badgeScope"]) <= 1
        if owner or "--team-memory" in sys.argv:
            messages = kwargs.get("messages", args[0] if args else [])
            system = kwargs.get("system", args[1] if len(args) > 1 else "")
            def marks(content):
                return [i for i, term in enumerate(("青杉紙雕", "海風紙雕", "杉野木工營", "水彩課第"))
                        if term in str(content)]
            row["dialogue"] = marks(messages[:-1])
            row["context"] = marks(system)
            if "--team-memory" in sys.argv:
                content = str([messages, system])
                payload, = (json.loads(m["content"].removeprefix("AGENT_NOTE_JSON "))
                            for m in messages if str(m.get("content")).startswith("AGENT_NOTE_JSON "))
                joint = payload["authoredWork"]["jointPublication"]
                row["subject"] = dict(distinct=joint["distinctSources"], shared=joint["sharedSources"],
                                      private=marks(content), timeline="omitted_from_prompt" in content)
                assert row["subject"] == dict(distinct=3, shared=2, private=[], timeline=False)
            assert not any(k.startswith("_") for message in messages for k in message)
        calls.append(row)
        diagnostic = row["local"] and "--work" in sys.argv
        output = []
        try:
            async for piece in complete(self, *args, **kwargs):
                row.setdefault("first", now())
                if diagnostic and isinstance(piece, str):
                    output.append(piece)
                yield piece
        finally:
            row["end"] = now()
            if diagnostic:
                row["schema"] = bool(getattr(self, "response_schema", None))
                row["localEvidence"] = getattr(self, "local_evidence", None)
                try:
                    data = json.loads("".join(output))
                    if isinstance(data, dict):
                        row["queryFormat"] = {k:dict(ascii=str(data[k]).isascii(),
                            comma="," in str(data[k]), hyphen="-" in str(data[k]),
                            words=len(str(data[k]).split()), scalar=isinstance(data[k], str))
                            for k in ("query", "focus") if k in data}
                except ValueError:
                    row["invalidJson"] = True
    AsyncLLM.chat_completion = measured
    async def wait(fn, phase, seconds=180):
        until = time.monotonic() + seconds
        while not fn():
            qt.processEvents()
            if time.monotonic() > until:
                raise TimeoutError(phase)
            await asyncio.sleep(.015)
        qt.processEvents()
    ctx = ServiceContext()
    # This text-only harness does not load the microphone or VAD models.
    ctx.asr_engine = object()
    ctx.character_config = config.character_config
    await ctx.load_from_config(config)
    from open_llm_vtuber.personal_experience import history_formation_lifespan
    app = FastAPI(lifespan=history_formation_lifespan)
    if "--drop-renderer" in sys.argv:
        from unittest.mock import patch
        from open_llm_vtuber import routes

        # Keep a handle to the actual handler so the fixture can close one
        # local, non-production WS after seeing renderer playback.
        handler = routes.WebSocketHandler(ctx)
        with patch.object(routes, "WebSocketHandler", return_value=handler):
            app.include_router(init_client_ws_route(ctx))
    else:
        app.include_router(init_client_ws_route(ctx))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="critical", access_log=False))
    task = asyncio.create_task(server.serve())
    await wait(lambda: server.started or task.done(), "host", 25)
    port = server.servers[0].sockets[0].getsockname()[1]
    url = f"ws://127.0.0.1:{port}/client-ws"
    primary = QtRuntimeChatClient()
    primary.configure_agents(controller.desktop_agents)
    unavailable = config.desktop_agent_failures
    main_uid = config.character_config.conf_uid
    clients = {main_uid: primary, **{uid: child for uid, child in primary.peers.items()
                                    if uid != main_uid and uid not in unavailable}}
    adapters = {}
    for key, chat in clients.items():
        adapter = QtOwnerAdapter(controller, chat, None, window_action=None)
        adapters[key] = adapter
        events[key] = []
        chat.message_received.connect(adapter.receive, Qt.ConnectionType.QueuedConnection)
        chat.state_changed.connect(adapter.on_state, Qt.ConnectionType.QueuedConnection)
        def capture(payload, actor=key):
            events[actor].append((now(), payload))
        chat.message_received.connect(capture)
    async def submit(uid, method, **params):
        adapter = adapters[uid]
        result = []
        adapter.prepare(method, params)
        adapter.dispatch(method, params, result.append)
        await wait(lambda: result, method, 30)
        assert result[0]["ok"], (uid, method, result[0].get("error"))
        return result[0]
    report = dict(port=port, calls=calls, usage=usage, errors=errors, receipts=receipts)
    if "--probe-progress" in sys.argv:
        states = report["presentationActivity"] = {actor: [] for actor in clients}
        for uid, adapter in adapters.items():
            def record(event, state, actor=uid):
                if event == "onChatState" and states[actor][-1:] != [state["aiState"]]:
                    states[actor].append(state["aiState"])
            adapter.event = record
    try:
        primary.connect_to(url + "?client_role=qt-primary")
        await wait(lambda: primary.agent_roster, "roster", 30)
        report["roster"] = primary.agent_roster
        if unavailable:
            observed_issues = {row["agent_id"]:row["reason"] for row in primary.agent_roster
                               if row.get("status") == "unavailable"}
            assert observed_issues == unavailable
            report["issues"] = observed_issues
        if "--adoption" in sys.argv:
            import httpx
            from kuro_launcher.runtime_revision import inventory, adoption
            async with httpx.AsyncClient(trust_env=False) as api:
                status = (await api.get(f"http://127.0.0.1:{port}/launcher/status")).raise_for_status().json()
            owner_inputs = inventory(ROOT)
            assert status["backend_pid"] == os.getpid()
            observed = adoption(owner_inputs, owner_inputs, llm=status, pet={}, core={}, bridge={})
            for group in ("conversation", "profiles", "tools", "retrieval"):
                assert observed["owners"][group]["state"] == "match", group
            assert {r["id"]:r["issue"] for r in observed["sessions"] if r["status"] == "unavailable"} == unavailable
            sessions = {r["id"]: r for r in observed["sessions"] if r["status"] == "ready"}
            assert set(sessions) == set(clients)
            assert all(row["model"] and row["provider"] and row["persona"] for row in sessions.values())
            if "--third" in sys.argv:
                assert sessions["mira_local"]["localOnly"] and sessions["mira_local"]["silent"]
            report["effective"] = sessions
        assert all(chat.history_ready and chat.conf_uid == uid for uid, chat in clients.items())
        await asyncio.gather(*(submit(uid, "createHistory") for uid in clients))
        if "--tool-window" in sys.argv:
            from dataclasses import replace
            from live_window import WindowProbe
            assert {"--window", "--tools", "--history-tool"}.issubset(sys.argv)
            controller.cfg = replace(controller.cfg, llm_host="127.0.0.1", llm_port=port)
            assert controller.cfg.llm_url.rstrip("/") == f"http://127.0.0.1:{port}"
            with assistant_settings(controller, out) as settings:
                window = WindowProbe(qt, bundle, controller, primary, out, report, tools=True)
                results = await window.tool_settings(late="--lag-inventory" in sys.argv)
                assert not settings.path.exists()
            assert not window.evidence.get("ownerFailures")
            if "--lag-inventory" in sys.argv:
                assert window.evidence.get("lateIgnored")
                assert all(reason == "stale_completion" for reason in window.evidence["errors"])
            else:
                assert not window.evidence["errors"]
            assert not calls
            assert all(row["uid"] == row["current"] and row["controls"] > 0 for row in results)
            assert results[0]["first"] == results[-1]["first"] and "可呼叫" in results[0]["first"]
            assert "未啟用" in results[1]["status"] and "可呼叫" not in results[1].get("first", "")
            report["ok"] = True
            return
        if "--voice" in sys.argv:
            from live_pet import start_pet
            pet = await start_pet(out, controller, port, wait)
            if "--preview" in sys.argv:
                from dataclasses import replace
                from live_window import WindowProbe
                assert "--window" in sys.argv and "--third" in sys.argv
                controller.cfg = replace(controller.cfg, llm_host="127.0.0.1", llm_port=port,
                    pet_control_host="127.0.0.1", pet_control_port=pet.port)
                assert controller.cfg.pet_control_url == f"http://127.0.0.1:{pet.port}"
                assert controller.cfg.llm_url.rstrip("/") == f"http://127.0.0.1:{port}"
                with assistant_settings(controller, out) as settings:
                    window = WindowProbe(qt, bundle, controller, primary, out, report)
                    await window.preview(pet)
                    assert not window.evidence["errors"] and not settings.path.exists()
                assert not calls
                report["ok"] = True
                return
            if "--drop-renderer" in sys.argv:
                from live_pet import drop_renderer
                await drop_renderer(handler, pet, clients, adapters, submit, wait, events, report)
                report["ok"] = True
                return
            if "--pet-only" in sys.argv:
                report["ok"] = True
                return
            if "--research-voice" in sys.argv:
                from live_pet import research_voice
                await research_voice(pet, clients, adapters, submit, wait, events, report)
                for actor, activity in report.get("presentationActivity", {}).items():
                    assert "thinking" in activity and "speaking" in activity
                    assert activity.index("thinking") < activity.index("speaking")
                    assert activity[-1] == "idle" and "processing" in activity
                report["ok"] = True
                return
            if "--interrupt" in sys.argv or "--cancel-prepared" in sys.argv:
                from live_pet import stop_during_playback
                await stop_during_playback(pet, clients, adapters, submit, wait, events, report)
                report["ok"] = True
                return
        if "--rapid-turns" in sys.argv:
            trace = report["turns"] = []
            report["formation"] = completions
            for seq in range(4):
                sizes = {a:len(events[a]) for a in clients}
                row = dict(start=now())
                trace.append(row)
                await asyncio.gather(*(submit(a,"sendText",text=f"桌面測試，第 {seq+1} 輪。請只說早安，跳過記憶。",
                                              attachments=[]) for a in clients))
                def ends(a):
                    return [(t,m) for t,m in events[a][sizes[a]:] if m.get("text")=="conversation-chain-end"
                            or m.get("type")=="error"]
                await wait(lambda: all(ends(a) for a in clients), "rapid-turn", 60)
                for actor in clients:
                    at, msg = ends(actor)[0]
                    row[actor] = dict(at=at, busy=msg.get("message")=="Conversation turn is already active.",
                                      ended=msg.get("text")=="conversation-chain-end")
                assert all(row[a]["ended"] for a in clients)
            for actor, chat in clients.items():
                history = get_history(actor, chat.current_history_uid, strict=True)
                assert len(history) == len(trace)*2
                assert len({m["turn_id"] for m in history}) == len(trace)
                by_actor = [o for o in completions if o["actor"] == actor]
                assert len(trace) == len(by_actor) and all(row[actor]["at"] >= commit["end"]
                                                         for row,commit in zip(trace,by_actor))
            report["ok"] = True
            return
        if "--long-history" in sys.argv:
            from live_history import verify
            await verify(clients, adapters, events, submit, report)
            if "--window" in sys.argv:
                from live_window import WindowProbe
                window = WindowProbe(qt, bundle, controller, primary, out, report)
                await window.enter()
                await window.browse()
            report["ok"] = True
            return
        if "--stop-stream" in sys.argv:
            from open_llm_vtuber.chat_event_manager import read_history_events
            actor = "kuro_01"
            uid = primary.current_history_uid
            await submit(actor, "sendText", text="請以繁體中文即興寫十段有情節的故事，首句是「風起。」", attachments=[])
            await wait(lambda: "風起" in adapters[actor].chat_state()["latestAssistantText"], "display", 60)
            state = adapters[actor].chat_state()
            request = primary._active_speech_request
            assert request
            await submit(actor,"control",action="interrupt",payload={})
            await wait(lambda: adapters[actor].chat_state()["speechStatus"]=="interrupted", "interrupted", 5)
            await submit(actor, "sendText", text="測試已結束，只回答「風停」。", attachments=[])
            await wait(lambda: any(e.get("text")=="conversation-chain-end" for _,e in events[actor]), "new_turn", 60)
            rows = get_history(actor, uid, strict=True)
            interrupted, = read_history_events(actor, uid, event_types={"conversation_interrupted"}, strict=True)
            report["stop"] = dict(partial=len(state["latestAssistantText"]),
                rows=[(m["role"], m.get("completion")) for m in rows], old=request, event=interrupted["detail"],
                new=adapters[actor].chat_state()["turnId"])
            assert interrupted["detail"] == {"speech_request_id": request, "turn_id": rows[0]["turn_id"]}
            assert [m["role"] for m in rows] == ["human", "human", "ai"]
            assert rows[1]["turn_id"] == rows[2]["turn_id"] != rows[0]["turn_id"]
            assert "風停" in rows[-1]["content"] and not any(events["yumi_01"][i][1].get("speech_request_id")
                                                          for i in range(len(events["yumi_01"])))
            report["ok"] = True
            return
        if owner:
            from live_memory import verify
            await verify(owner, clients, adapters, events, submit, wait, report)
            report["ok"] = True
            return
        if "--tools" in sys.argv:
            from live_tools import exercise
            await exercise(events, report, wait, submit, adapters, now)
            return
        if "--work" in sys.argv:
            from live_work import Probe
            probe = Probe(primary, wait, out, report)
            if "--group" in sys.argv:
                from live_group import check
                await check(probe, clients, events, submit, out, work_root, report)
                report["ok"] = True
                return
            if "--profile-cycle" in sys.argv:
                from live_profile import verify
                await verify(probe, clients, submit, adapters, events, out, work_root, report)
                report["ok"] = True
                return
            if "--overnight" in sys.argv:
                from live_cycle import cycle
                await cycle(probe, out, work_root, list(clients), report)
                report["ok"] = True
                return
            if "--resume-work" in sys.argv:
                old = json.loads((work_root/"report.json").read_bytes())
                key = old["work"][0]["id"]
                before = (await probe.send("detail", job=key))["job"]
                await probe.send("resume", job=key)
                job = await probe.finish(key)
                report["resumed"] = key
                previous = {s["seq"]:s for s in before["steps"] if s["state"] == "done"}
                assert previous and all(job["steps"][k] == value for k, value in previous.items())
                report["preservedSteps"] = len(previous)
                assert all(s["result"]["status"]=="completed" for s in job["steps"] if s["phase"]=="speak")
                if "--third" in sys.argv:
                    phases = {s["phase"]:s for s in job["steps"] if s["actor"] == "mira_local"}
                    assert phases["plan"]["result"]["localEvidence"] == phases["write"]["result"]["localEvidence"]
                    assert phases["write"]["result"]["citations"]
                    assert len(calls) == sum(s["seq"] not in previous and s["phase"] in ("plan","write","synthesis")
                                             for s in job["steps"])
                else:
                    assert len(calls) == 1 + sum(s["result"]["repairs"] for s in job["steps"] if s["phase"]=="speak")
                report["ok"] = True
                return
            await probe.experiment(clients, submit)
            if "--bad-job" in sys.argv:
                from live_work import verify_invalid
                await verify_invalid(probe, invalid, out, report)
            await wait(lambda: any(e.get("text") == "conversation-chain-end" for _, e in events["yumi_01"]),
                       "parallel_chat", 180)
            assert "風鈴" in adapters["yumi_01"].latest_assistant or "--extended" in sys.argv
            report["ok"] = True
            return
        queries = {"kuro_01": "請用一小句話自我介紹，並提到星砂。這是桌面連線測試，請不要記憶。",
                   "yumi_01": "請用一小句話自我介紹，並提到風鈴。這是桌面連線測試，請不要記憶。"}
        if "--third" in sys.argv:
            queries["mira_local"] = "請用繁體中文說一句「我是 Mira，今天看見月兔。」這是連線測試，請不要記憶。"
        if "--bibliography" in sys.argv:
            queries = {
                "kuro_01": "以星砂開頭。回顧上次你寫的多語長期對話記憶研究彙整，按論文識別碼去重後引用幾篇？"
                           "哪幾篇兩人都引用了？用論文簡稱就好。這次對話不要記憶。",
                "yumi_01": "以風鈴開頭。回顧上次多語長期對話記憶研究中你自己的個人稿，你引用了哪幾篇？"
                           "只列出論文簡稱，這次對話不要記憶。",
            }
        if "--team-sources" in sys.argv:
            assert "--bibliography" in sys.argv
            queries = {
                "kuro_01": "以星砂開頭。回顧你們上次多語長期對話記憶研究，兩份個人稿合計幾篇不同來源？"
                           "哪些是兩人都引用，哪篇只有一人引用？寫出角色名與論文簡稱。不要記憶這次對話。",
                "yumi_01": "以風鈴開頭。你們上次共同研究多語長期對話記憶時，哪些論文只有你引用？"
                           "哪些兩人都引用？用簡稱，再比較你們各自的建議，請不要記憶。"
            }
        if "--team-memory" in sys.argv:
            # Do not rely on opt-out. Read permission for this synthetic timeline is real.
            queries = {uid: re.sub("不要記憶這次對話。|，請不要記憶", "", query) for uid, query in queries.items()}
            assert all("不要記憶" not in query for query in queries.values())
            if "--through" in sys.argv:
                yyyy, mm, dd = map(int, published_day.split("-"))
                queries = {uid: query + f" 只採計截至 {yyyy}年{mm}月{dd}日發表的研究。"
                           for uid, query in queries.items()}
        queries = {uid: queries[uid] for uid in clients}
        if "--window" in sys.argv:
            from live_window import WindowProbe
            if "--today-window" in sys.argv:
                import live_today
                with live_today.inputs(controller.cfg, out, report) as read_today:
                    window = WindowProbe(qt, bundle, controller, primary, out, report, today=read_today)
                    await window.enter()
                    await live_today.verify(window, report)
                    report["ok"] = True
                    return
            window = WindowProbe(qt, bundle, controller, primary, out, report)
            if "--boot-recovery" in sys.argv:
                await window.until("q('[data-mode=chat]')", "web-owner")
                await window.js("q('[data-mode=chat]').click()")
                await window.focus("yumi_01")
                await window.until("q('[data-agent=kuro_01]')?.disabled && q('[data-agent=kuro_01]').innerText.includes('角色設定錯誤')",
                                   "failed-default")
                await window.capture("recovered-ready")
            else:
                await window.enter()
            if "--bad-profile" in sys.argv:
                for missing, message in (("missing_peer", "找不到設定"), ("invalid_peer", "本機模型設定錯誤")):
                    button = f'q(\'[data-agent="{missing}"]\')'
                    await window.until(f"{button}?.disabled && {button}?.innerText.includes('{message}')",
                                       "label-" + missing)
                await window.capture("roster-issues")
            if "--mixed-papers" in sys.argv:
                from live_work import Probe
                probe = Probe(primary, wait, out, report)
                publication = (await probe.send("detail", job=published))["job"]
                await window.mixed_papers(publication)
                assert not calls and not window.evidence["errors"]
                report["ok"] = True
                return
            if "--bibliography" in sys.argv:
                await window.bibliography(published)
            if "--group-window" in sys.argv:
                await window.group_dialogue()
                report["ok"] = True
                return
            if "--desk" in sys.argv:
                await window.research()
                report["ok"] = True
                return
            if "--turnover" in sys.argv:
                await window.turnover(clients)
            if "--probe-progress" in sys.argv:
                await window.watch_playback()
            await window.talk(queries)
        else:
            await asyncio.gather(*(submit(uid, "sendText", text=msg, attachments=[]) for uid, msg in queries.items()))
        await wait(lambda: all(any(e.get("text") == "conversation-chain-end" for _, e in row)
                               for row in events.values()), "turns", 300)
        if "--window" in sys.argv:
            if "--probe-progress" in sys.argv:
                await window.check_playback(clients)
            await window.verify(clients)
            assert not window.port.broker.uncertain
        checks = report["checks"] = {}
        for uid, chat in clients.items():
            state = adapters[uid].chat_state()
            answer = state["latestAssistantText"]
            history = get_history(uid, chat.current_history_uid, strict=True)
            markers = {"kuro_01":"星砂", "yumi_01":"風鈴", "mira_local":"月兔"}
            own = markers[uid]
            requests = {e.get("speech_request_id") for _, e in events[uid] if e.get("speech_request_id")}
            checks[uid] = dict(requests=sorted(requests), speech=state["speechStatus"], chars=len(answer),
                               matched=own in answer and not any(mark in answer for mark in markers.values() if mark != own),
                               named=bool(re.search({"kuro_01":"Kuro|クロ|小黑", "yumi_01":"Yuki|ユキ|雪雪",
                                                    "mira_local":"Mira"}[uid], answer, re.I)),
                               history=[r["content"] for r in history if r["role"] == "ai"] == [answer]
                               and [r["content"] for r in history if r["role"] == "human"] == [queries[uid]],
                               roles=all(e["conversation_scope"]["conf_uid"] == uid
                                         for _, e in events[uid] if "conversation_scope" in e))
        if "--bibliography" in sys.argv:
            for key, chat in adapters.items():
                answer = chat.chat_state()["latestAssistantText"]
                required = ["LSREP","EviMem"] + (["STAM-ASR"] if key == "yumi_01" or "--team-sources" in sys.argv else [])
                if "--team-sources" in sys.argv:
                    partner = "Yuki|ユキ|雪雪" if key == "kuro_01" else "Kuro|クロ|小黑"
                    assert re.search(partner, answer, re.I)
                checks[key]["papers"] = [s for s in required if s.lower() in answer.lower()]
                assert checks[key]["papers"] == required
                if key == "kuro_01":
                    assert re.search(r"[3三]\s*[篇份種個]", answer)
        assert len(calls) >= 2
        first, second = calls[:2]
        report["overlap"] = round(min(first["end"], second["end"]) - max(first["start"], second["start"]), 4)
        assert report["overlap"] > 0 and first["instance"] != second["instance"]
        assert len({r for check in checks.values() for r in check["requests"]}) == len(clients)
        assert all(c["matched"] and c["history"] and c["roles"] for c in checks.values())
        if "--voice" in sys.argv:
            assert all(c["speech"] == "completed" for uid,c in checks.items() if uid != "mira_local")
        if "--third" in sys.argv:
            import httpx
            roles = {a["agent_id"]: a for a in primary.agent_roster}
            third = roles["mira_local"]
            assert third["model"] == "qwen2.5:7b" and not third["use_mcpp"] and not third["voice"]
            assert checks["mira_local"]["named"] and len({r["instance"] for r in calls}) >= len(clients)
            assert all(r["local"] == (r["model"] == third["model"]) for r in calls)
            running = httpx.get("http://127.0.0.1:11434/api/ps", trust_env=False).json()["models"]
            report["localLoaded"] = any(r["name"] == third["model"] and not r.get("remote_host") for r in running)
            assert report["localLoaded"]
            from kuro_launcher.runtime_revision import _session
            async with httpx.AsyncClient(trust_env=False) as api:
                loaded = (await api.get(f"http://127.0.0.1:{port}/launcher/status")).raise_for_status().json()
            actual = next(a for a in loaded["agents"] if a["agent_id"] == "mira_local")
            evidence = report["localEvidence"] = _session(actual)["localEvidence"]
            assert evidence["state"] == "ollama_catalog"
            assert any(item["name"] == third["model"] and item["digest"].startswith(evidence["digest"])
                       for item in running)
            if "--collaborate" in sys.argv:
                from live_work import Probe
                probe = Probe(primary, wait, out, report)
                key = await probe.start(["kuro_01", "yumi_01", "mira_local"],
                    "用什麼小實驗能比較書面摘要是否保留了原文的不確定性？每位成員提出一個實用建議。", mode="discuss")
                job = await probe.finish(key)
                assert job["state"] == "completed" and len(job["steps"]) == 4
                assert job["steps"][2]["result"]["model"] == "qwen2.5:7b"
                assert job["steps"][2]["result"]["localEvidence"] == evidence
        report["ok"] = True
    finally:
        if "window" in locals():
            window.close()
        primary.disconnect()
        server.should_exit = True
        await task
        await ctx.close()
        if "pet" in locals():
            await pet.close()
        from open_llm_vtuber.memory_profile import retrieval_status
        report["retrieval"] = retrieval_status()
        report["wsErrors"] = {actor:[(t,"busy" if m.get("message")=="Conversation turn is already active." else "other")
                                    for t,m in rows if m.get("type")=="error"] for actor,rows in events.items()}
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
        print(json.dumps(report, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    if "--live" not in sys.argv:
        raise SystemExit("Requires --live and provider authorization")
    # Windows time_ns can be identical across processes in the same clock tick.
    directory = ROOT / ".tmp/kuro-autonomy" / f"session-{time.time_ns()}{os.getpid():08d}"
    directory.mkdir(parents=True)
    print(directory.name, flush=True)
    if "--recover-tool" in sys.argv:
        # Match the Workspace owner's own isolated test layout. Do not write
        # to any project root or reuse a denied operation.
        import tempfile
        previous = Path.cwd()
        with tempfile.TemporaryDirectory(prefix="tool-owner-") as temp:
            try:
                asyncio.run(main(Path(temp)))
            finally:
                os.chdir(previous)
                report_path = Path(temp) / "report.json"
                if report_path.is_file():
                    shutil.copyfile(report_path, directory / "report.json")
    else:
        asyncio.run(main(directory))
