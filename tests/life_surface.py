"""Signed Qt owner with a temporary Journal and no scheduler or provider."""

import json
import os
from pathlib import Path
import socket
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "Open-LLM-VTuber/src")]


def main():
    output = Path(os.environ["PROJECT_TEST_TEMP"]) / ("life-ui-" + str(time.time_ns()))
    output.mkdir(parents=True, exist_ok=False)
    result = {"status": "RUNNING", "checks": [], "productionAdoption": False}
    from kuro_launcher.qt_web_release import VerifiedOwnerBundle, OwnerBundlePin
    from kuro_launcher.qt_web_host import create_existing_window_host
    from kuro_launcher.qt_web_host import register_candidate_scheme

    report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    pin = OwnerBundlePin(
        report["fingerprint"], report["manifestSha256"], report["publicKey"], report["signature"]
    )
    directory = ROOT / "assets/qt-owner" / pin.fingerprint
    staged = Path(report.get("directory", directory)).resolve()
    if staged.is_relative_to(output.parent.resolve()) and staged.name == pin.fingerprint:
        directory = staged
    bundle = VerifiedOwnerBundle.load(directory, pin)
    register_candidate_scheme()
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QMainWindow
    from kuro_launcher.qt_chat_client import QtRuntimeChatClient
    from web_candidate_fixtures import controller_fixture

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    path = output / "synthetic-launcher.yaml"
    path.write_text("fixture: true\n", encoding="utf-8")
    controller = controller_fixture()
    controller.read_assistant_settings.side_effect = OSError("synthetic Core offline")
    owner = QMainWindow()
    owner.resize(1100, 820)
    owner.controller = controller
    owner.chat_client = QtRuntimeChatClient(owner)
    view = None
    original_connect = socket.socket.connect

    notices = None
    endpoint = None
    workspace = None

    def no_network(sock, address):
        if endpoint and address == endpoint:
            return original_connect(sock, address)
        raise AssertionError("No service/network IO in life fixture")

    socket.socket.connect = no_network

    def js(code):
        values = []
        view.page().runJavaScript("JSON.stringify((()=>{" + code + "})())", values.append)
        end = time.monotonic() + 5
        while not values and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.005)
        if not values:
            raise TimeoutError("JavaScript callback")
        return json.loads(values[0]) if values[0] else None

    def until(code):
        end = time.monotonic() + 12
        while time.monotonic() < end:
            if js("return (" + code + ");"):
                return
            app.processEvents()
            time.sleep(0.02)
        raise TimeoutError(
            code + " " + str(js("return document.querySelector('#local-schedule')?.innerText || document.querySelector('.research-desk')?.innerText"))[:360]
            + str(controller.read_schedule_notifications.call_args_list)[:200]
        )

    def check(name, passed):
        result["checks"].append({"name": name, "passed": bool(passed)})
        if not passed:
            raise AssertionError(name)

    def frame():
        # Offscreen Chromium can answer JavaScript even with a lost GPU context.
        from PySide6.QtTest import QTest
        QTest.qWait(250)
        image = view.grab().toImage()
        return tuple(image.pixel(x, y) for x in range(0, image.width(), 9)
                     for y in range(0, image.height(), 9))

    try:
        if "--core" in sys.argv:
            from test_web_notification_commands import NotificationCommands

            notices = NotificationCommands()
            notices.setUp()
            with notices.store.connect(write=True) as conn:
                raw = json.loads(conn.execute("SELECT payload FROM schedule_items").fetchone()[0])
                for n in range(100):
                    raw["title"] = f"Fixture {n}"
                    conn.execute("INSERT INTO schedule_items(id,revision,payload,cursor) VALUES(?,1,?,'2026-10-10')",
                                 (f"fixture-{n}", json.dumps(raw)))
            notices.store.advance("2026-10-11")
            notices.notices.tick(now=notices.now.isoformat())
            local = notices.controller()
            from urllib.parse import urlsplit
            url = urlsplit(local.core_runtime.url)
            endpoint = ("127.0.0.1", url.port)
            controller.read_schedule_notifications.side_effect = local.read_schedule_notifications
            controller.read_schedule_view.side_effect = local.read_schedule_view
            assert len(local.read_schedule_notifications()["items"]) == 100
            controller.schedule_calendar.return_value = {"ok": True}
            from unittest.mock import patch

            def synthetic_workspace(_, command):
                args, op = command["args"], command["op"]
                scope = dict(actor="fixture", history="history")
                if op == "get":
                    before = args.get("before")
                    mode = "prepend" if before else ("unchanged" if args.get("revision") else "replace")
                    key = "older" if before else "recent"
                    data = dict(**scope, project="", mode=mode, revision="test", total=2,
                                before=None if before else 2, receipts=[], timeline=[])
                    if mode != "unchanged":
                        data["timeline"].append(dict(role="ai", message_id=key, request=key, content="sample-"+key))
                        data["receipts"].append(dict(**scope, request=key, source="qt", state="finished",
                                                     tools=[dict(name="fixture::"+key, state="completed")]))
                elif op == "voice":
                    data = dict(current=scope, focus=scope)
                elif op in ("settings", "tools", "projects"):
                    data = dict(servers=[], projects=[])
                else:
                    raise AssertionError(op)
                return {"ok": True, "data": data}

            workspace = patch("kuro_launcher.qt_workspace.workspace_call", synthetic_workspace)
            workspace.start()
        client = owner.chat_client
        client._connected = True
        from open_llm_vtuber.agent_workspace import life
        from open_llm_vtuber.agent_workspace.store import Journal
        from kuro_launcher import tool_review

        os.environ[tool_review.VERIFY_ENV] = tool_review.launcher_verifier()
        db = Journal(output / "journal.sqlite3")
        model = "fixture"
        cap = {}
        client._handle_payload(
            dict(
                type="set-model-and-conf",
                client_uid="client",
                context_id="ctx",
                conf_uid="fixture",
                current_history_uid="history",
                active_project_id="project",
                history_protocol="kuro.conversation.history.v1",
                effective_model=model,
                thinking_power="normal",
                reasoning=cap,
            )
        )
        sent = []

        def synthetic_send(p):
            sent.append(p)
            if p["type"] == "agent-work":
                from PySide6.QtCore import QTimer

                assert tool_review.verify_workspace("client", p["request_id"], p["command"], p["signature"])
                data = db.execute(
                    p["command"],
                    set(life.SPACE_ACTORS),
                    {},
                    catalog=[
                        dict(name="fixture", id="fixture", provider="synthetic", selectable=True, levels=[])
                    ],
                )
                if p["command"]["action"] == "life" and data.get("actor") == "kuro_01":
                    data["history"] = [dict(id="fixture2", updated=1, outcome="activity", topic="Fixture",
                        experience=dict(purpose="think", status="confirmed", sources=[], categories=["edit","calculation"],
                                        actions=[dict(tool="calculate", ok=True), dict(tool="patch_text_file", ok=True)]))]
                    data["sharedLife"] = [dict(subject="測試", status="unanswered", letters=[
                        dict(actor="yumi_01", action="share", at=1, job="fixture", text="分享",
                             cue="queued", providedTo=dict(via="context", actor="kuro_01", job="fixture"),
                             responses=[dict(via="response", actor="kuro_01", job="fixture2", action="join")]),
                        dict(actor="kuro_01", action="join", at=2, job="fixture2", text="接續",
                             participation=dict(tool="calculate", index=0))])]
                QTimer.singleShot(
                    0,
                    lambda: client._accept_payload(
                        dict(
                            type="agent-work-result", owner="client", request_id=p["request_id"], result=data
                        )
                    ),
                )
            if p["type"] == "fetch-and-set-history":
                from PySide6.QtCore import QTimer

                QTimer.singleShot(
                    0,
                    lambda: client._accept_payload(
                        dict(
                            type="history-data",
                            timeline=[],
                            history_uid="history",
                            client_uid="client",
                            conf_uid="fixture",
                            context_id="ctx",
                            request_id=p["request_id"],
                        )
                    ),
                )
            if p["type"] == "fetch-history-list":
                from PySide6.QtCore import QTimer

                QTimer.singleShot(
                    0,
                    lambda: client._accept_payload(
                        dict(
                            type="history-list",
                            histories=[dict(uid="history", title="Synthetic")],
                            timeline=[],
                            current_history_uid="history",
                            client_uid="client",
                            conf_uid="fixture",
                            context_id="ctx",
                            request_id=p["request_id"],
                        )
                    ),
                )
            return True

        client._send_json = synthetic_send
        controller.cfg.config_path = path
        controller.cfg.openai_models = [model]
        from kuro_launcher.agent_profiles import DesktopAgent
        controller.desktop_agents = {key: DesktopAgent(key) for key in life.SPACE_ACTORS}
        controller.pet_agents = {}
        controller.appearance.return_value = dict(outfits=[], expressions=[])
        controller.llm_model = model
        view = create_existing_window_host(owner, bundle)
        owner.setCentralWidget(view)
        owner.show()
        until("!!document.querySelector('.rail-button[data-mode=chat]')")
        if notices:
            js("document.querySelector('.rail-button[data-mode=today]').click()")
            rows = "#local-schedule .reminder-row"
            until(f"document.querySelectorAll('{rows}').length===100")
            js("document.querySelector('#local-schedule details[data-key=notices] summary').click()")
            older = "Array.from(document.querySelectorAll('#local-schedule button')).find(b=>b.textContent==='載入較早提醒')"
            until("!!" + older)
            js(older + ".click()")
            until(f"document.querySelectorAll('{rows}').length===101")
            check("Qt notification cursor", any(c.kwargs.get("cursor") for c in
                                                 controller.read_schedule_notifications.call_args_list))
            check("101 distinct reminders", js(f"return new Set(Array.from(document.querySelectorAll('{rows} strong'),x=>x.textContent)).size===101"))
            check("last page", not js("return !!" + older))
            today_frame = frame()
            check("rendered schedule", len(set(today_frame)) > 16)
        js("document.querySelector('.rail-button[data-mode=chat]').click()")

        check("off-record", view.page().profile().isOffTheRecord())
        until("!!document.querySelector('[data-research]')")
        if workspace:
            until("document.querySelector('.ws-older')?.hidden===false")
            js("document.querySelector('.ws-older').click()")
            until("document.querySelector('.ws-older')?.hidden===true")
            until("document.querySelector('[data-message-inner]')?.textContent.includes('sample-older')")
            check("Qt previous history", js("return Array.from(document.querySelectorAll('.message-copy'),x=>x.textContent)") ==
                  ["sample-older", "sample-recent"])
            js("Array.from(document.querySelectorAll('.ws-bar button')).find(b=>b.textContent==='MCP').click()")
            until("document.querySelector('.ws-panel')?.textContent.includes('fixture::older')")
            check("Qt tool receipts", js("return document.querySelector('.ws-panel').textContent.includes('fixture::recent')"))
            tools_frame = frame()
            check("rendered tools", len(set(tools_frame)) > 16 and tools_frame != today_frame)
            js("document.querySelector('.ws-panel').close()")

        def click(text):
            js(
                "Array.from(document.querySelectorAll('dialog[open] button')).find(x=>x.textContent==="
                + json.dumps(text)
                + ")?.click()"
            )

        def card(text):
            until(
                "document.querySelector('.lf [data-actor=kuro_01]')?.innerText.includes("
                + json.dumps(text)
                + ")"
            )

        js("document.querySelector('[data-research]').click()")
        click("自主生活")
        card("未啟用")
        click("活動比較 · 今日 0 輪")
        until("document.querySelector('.lf-comparison')?.innerText.includes('前七日')")
        check("comparison", js("return Array.from(document.querySelectorAll('.lf-comparison tr th:first-child'),t=>t.textContent)") ==
              ["紀錄", "休息", "等待事件", "構思", "交流", "改檔", "計算", "查研", "創作", "保存", "沿用回執", "攔截重複", "未確認"])
        click("活動回執")
        until("document.querySelector('.lf')?.innerText.includes('未推定採用')")
        check("response", js("return document.querySelector('.lf').innerText.includes('有回應 · 參與')"))
        check("facets", js("return document.querySelector('.lf').innerText.includes('紀錄 · 改檔、計算')"))
        check("participation", js("return document.querySelector('.lf').innerText.includes('參與回執 · calculate #1')"))
        click("返回")
        js("document.querySelector('.lf-settings').click()")
        js(
            "const s=document.querySelector('.lf form select');s.value='fixture';s.dispatchEvent(new Event('change',{bubbles:true}))"
        )
        until("document.querySelector('.lf form .lf-primary')?.disabled===false")
        click("儲存並啟用")
        card("已排程")
        check("saved", life.state(db, "kuro_01")["config"]["model"] == "fixture")
        click("關閉")
        db.close()
        db = Journal(output / "journal.sqlite3")
        js("document.querySelector('[data-research]').click()")
        click("自主生活")
        card("fixture")
        click("暫停")
        card("生活已暫停")
        check("paused", life.state(db, "kuro_01")["paused"])
        click("恢復")
        card("已排程")
        check("resumed", not life.state(db, "kuro_01")["paused"])
        check("one wake", len(db.db.execute("select id from jobs").fetchall()) == 1)
        check("Yuki independent", not life.state(db, "yumi_01")["enabled"])
        click("角色與成長")
        until("document.querySelector('.rd-main')?.innerText.includes('自主探索與群聊不更新成長筆記')")
        check("growth", js("return document.querySelector('.rd-main').innerText.includes('0 件允許更新')"))
        db.close()
        result.update(status="ISOLATED_DOM_PASS", fingerprint=bundle.pin.fingerprint)
    except Exception as exc:
        result.update(status="FAIL", errorType=type(exc).__name__, error=str(exc))
        raise
    finally:
        socket.socket.connect = original_connect
        if view is not None:
            view.shutdown_candidate()
            owner.close()
            view.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        if notices:
            notices.doCleanups()
        if workspace:
            workspace.stop()
        (output / "Result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(output)
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
