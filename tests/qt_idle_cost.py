"""Fresh process per sample. Real Qt, anonymous Windows event, synthetic traffic."""
from time import perf_counter, process_time

START = perf_counter()
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import socket
import tempfile
import threading


def counters():
    import win32api
    import win32process
    handle = win32api.GetCurrentProcess()
    return (perf_counter(), process_time(), win32process.GetProcessMemoryInfo(handle)["WorkingSetSize"],
            win32process.GetProcessIoCounters(handle))


def main(root):
    import launcher_qt
    import win32event
    from PySide6.QtCore import QEventLoop, QTimer, QEvent
    from PySide6.QtWidgets import QApplication, QMainWindow
    from kuro_launcher.qt_web_release import prepare_owner_presentation
    from kuro_launcher.qt_web_host import create_existing_window_host
    from kuro_launcher.qt_chat_client import QtRuntimeChatClient
    from kuro_launcher.agent_profiles import DesktopAgent
    from web_candidate_fixtures import controller_fixture
    bundle = prepare_owner_presentation(Path(__file__).resolve().parents[1])
    app = QApplication([])
    assert app.platformName() == "offscreen"
    owner = QMainWindow()
    owner.controller = c = controller_fixture()
    c.cfg.root = root
    c.lifecycle.lock = threading.RLock()
    c.actor_outfits = c.pet_agents = {}
    actors = ("alpha", "beta")
    c.desktop_agents = {a: DesktopAgent(a, headless=True, silent=True, local_only=True, aliases=(a,)) for a in actors}
    c.character_records = {a: SimpleNamespace(conf_uid=a) for a in actors}
    owner.chat_client = chat = QtRuntimeChatClient(owner)
    chat.configure_agents(["beta"])
    for client, actor in zip((chat, chat.peers["beta"]), actors):
        client._connected = True
        client._handle_payload(dict(type="set-model-and-conf", client_uid="client-"+actor,
                                   context_id="ctx-"+actor, current_history_uid="history-"+actor,
                                   conf_uid=actor, active_project_id="project",
                                   history_protocol="kuro.conversation.history.v1"))
    view = create_existing_window_host(owner, bundle)
    port = view.owner_port
    for adapter in port.agents.views.values():
        adapter.read_status = lambda: {"ok":False, "error":"synthetic-offline"}
        adapter._owned_call = lambda *_: {"ok":False, "error":"synthetic-unavailable"}
    owner.setCentralWidget(view)
    event = win32event.CreateEvent(None, False, False, None)
    wake = []
    owner.reveal = lambda: wake.append(perf_counter())
    launcher_qt._qt_activate_event_handle = int(event)
    activation = launcher_qt._start_activation_timer(owner)
    ticks = dict(activation=0, broker=0)
    for key, timer in [("activation",activation), ("broker",port.timer)]:
        if isinstance(timer, QTimer):
            timer.timeout.connect(lambda k=key: ticks.update({k:ticks[k]+1}))

    def wait(ms, predicate=None):
        if predicate:
            end = perf_counter()+ms/1000
            while not predicate() and perf_counter() < end:
                app.processEvents()
            assert predicate()
        else:
            loop = QEventLoop()
            QTimer.singleShot(ms, loop.quit)
            loop.exec()

    try:
        ready = []
        view.loadFinished.connect(ready.append)
        loading = QEventLoop()
        view.loadFinished.connect(loading.quit)
        if os.environ.get("QT_COST_HIDDEN") != "1":
            owner.resize(1200, 800)
            owner.show()
        QTimer.singleShot(60000, loading.quit)
        loading.exec()
        assert ready == [True], (ready, view.security_snapshot())
        cost = dict(coldMs=1000*(perf_counter()-START))
        owner.hide()
        wait(350)
        ticks.update(activation=0, broker=0)
        start = counters()
        wait(3000)
        end = counters()
        cost.update(idleSeconds=end[0]-start[0], cpuMs=1000*(end[1]-start[1]),
                    rss=[start[2],end[2]], io={k:end[3][k]-v for k,v in start[3].items()},
                    ticks=dict(ticks))
        for i in range(3):
            t = perf_counter()
            win32event.SetEvent(event)
            wait(1200, lambda: len(wake)>i)
            cost.setdefault("revealMs", []).append((wake[-1]-t)*1000)
        assert len(wake)==3
        out = []
        port.wire.event.connect(lambda raw: out.append(json.loads(raw)))
        views = list(port.agents.views.values())
        for index, adapter in enumerate(views):
            receive = adapter.receive
            def record(payload, n=index, original=receive):
                original(payload)
                if payload.get("type")=="full-text":
                    stamps[n] = 1000*(perf_counter()-start_pair)
            adapter.receive = record
        for i in range(30):
            target = (i+1)%2
            if not i and os.environ.get("QT_COST_PROFILE") == "1":
                import cProfile
                profile = cProfile.Profile()
                profile.enable()
            t = perf_counter()
            port.agents.focus(actors[target])
            cost.setdefault("switchMs", []).append(1000*(perf_counter()-t))
            if not i and os.environ.get("QT_COST_PROFILE") == "1":
                profile.disable()
                import pstats
                pstats.Stats(profile).strip_dirs().sort_stats("cumulative").print_stats(15)
            out.clear()
            stamps = {}
            start_pair = perf_counter()
            for n in (0, 1):
                client = views[n].chat
                scope = dict(zip(("client_uid","conf_uid","context_id","history_uid"), client.history_identity()))
                client.message_received.emit(dict(type="full-text", text=f"{actors[n]}-{i}",
                                                  conversation_scope=scope))
            wait(1000, lambda: len(stamps)==2)
            assert all(v.latest_assistant == f"{actors[n]}-{i}" for n,v in enumerate(views))
            visible = [m["value"]["latestAssistantText"] for m in out if m["name"]=="onChatState"]
            assert visible == [f"{actors[target]}-{i}"], visible
            cost.setdefault("firstTextMs", []).append(stamps[target])
            cost.setdefault("pairMs", []).append(max(stamps.values()))
        print(json.dumps(cost))
    finally:
        activation.stop()
        launcher_qt._qt_activate_event_handle = None
        view.shutdown_candidate()
        owner.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


if __name__ == "__main__":
    run = Path(os.environ["PROJECT_TEST_TEMP"])
    assert run.resolve().is_relative_to(Path(__file__).resolve().parents[1]/"temp")
    with tempfile.TemporaryDirectory(dir=run) as tmp, patch.object(
            socket.socket, "connect", side_effect=AssertionError("external connection")) as network:
        main(Path(tmp))
        network.assert_not_called()
