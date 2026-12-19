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
    bundle = VerifiedOwnerBundle.load(ROOT / "assets/qt-owner" / pin.fingerprint, pin)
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

    def no_network(*args, **kwargs):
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
            code + " " + str(js("return document.querySelector('.research-desk')?.innerText"))[:360]
        )

    def check(name, passed):
        result["checks"].append({"name": name, "passed": bool(passed)})
        if not passed:
            raise AssertionError(name)

    try:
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
        controller.llm_model = model
        view = create_existing_window_host(owner, bundle)
        owner.setCentralWidget(view)
        owner.show()
        until("!!document.querySelector('.rail-button[data-mode=chat]')")
        js("document.querySelector('.rail-button[data-mode=chat]').click()")

        check("off-record", view.page().profile().isOffTheRecord())
        until("!!document.querySelector('[data-research]')")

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
        (output / "Result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(output)
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
