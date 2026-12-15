"""Signed owner renderer + Qt client. Disposable settings. Optional --local uses loopback Ollama in a child process."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "Open-LLM-VTuber/src")]


def main():
    output = ROOT / ".tmp" / ("k10-ui-"+str(time.time_ns()))
    output.mkdir(parents=True, exist_ok=False)
    result = {"status": "RUNNING", "checks": [], "productionAdoption": False}
    from kuro_launcher.qt_web_release import VerifiedOwnerBundle, OwnerBundlePin
    from kuro_launcher.qt_web_host import create_existing_window_host
    from kuro_launcher.qt_web_host import register_candidate_scheme
    report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    pin = OwnerBundlePin(report["fingerprint"],report["manifestSha256"],report["publicKey"],report["signature"])
    bundle = VerifiedOwnerBundle.load(ROOT/"assets/qt-owner"/pin.fingerprint,pin)
    register_candidate_scheme()
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QMainWindow
    from kuro_launcher.qt_chat_client import QtRuntimeChatClient
    from web_candidate_fixtures import controller_fixture
    app = QApplication([]); app.setQuitOnLastWindowClosed(False)
    path = output / "synthetic-launcher.yaml"; path.write_text("fixture: true\n", encoding="utf-8")
    controller = controller_fixture()
    controller.read_assistant_settings.side_effect = OSError("synthetic Core offline")
    owner = QMainWindow(); owner.resize(1100, 820)
    owner.controller = controller; owner.chat_client = QtRuntimeChatClient(owner)
    view = None
    original_connect = socket.socket.connect
    def no_network(*args, **kwargs): raise AssertionError("No service/network IO in speech settings fixture")
    socket.socket.connect = no_network
    def js(code):
        values = []
        view.page().runJavaScript("JSON.stringify((()=>{" + code + "})())", values.append)
        end = time.monotonic() + 5
        while not values and time.monotonic() < end: app.processEvents(); time.sleep(.005)
        if not values: raise TimeoutError("JavaScript callback")
        return json.loads(values[0]) if values[0] else None
    def until(code):
        end = time.monotonic() + 12
        while time.monotonic() < end:
            if js("return (" + code + ");"): return
            app.processEvents(); time.sleep(.02)
        raise TimeoutError(code)
    def check(name, passed):
        result["checks"].append({"name": name, "passed": bool(passed)})
        if not passed: raise AssertionError(name)
    try:
        client=owner.chat_client
        client._connected=True
        from open_llm_vtuber.agent.stateless_llm.reasoning import capability
        local = "--local" in sys.argv
        consumer = ROOT / "docs/agent-runs/kuro-reasoning-control-20261214/consumer.py"
        command = [sys.executable, "-B", "-X", "utf8", str(consumer)]
        cap = (json.loads(subprocess.check_output(command+["--capability"], timeout=60)) if local
               else capability("openai_llm","gpt-6-luna").public())
        model = cap["model"]
        default, once = ("low","medium") if local else ("medium","high")
        client._handle_payload(dict(type="set-model-and-conf", client_uid="client", context_id="ctx",
            conf_uid="fixture", current_history_uid="history", active_project_id="project",
            history_protocol="kuro.conversation.history.v1", effective_model=model, thinking_power="normal",
            reasoning=cap))
        sent=[]
        def synthetic_send(p):
            sent.append(p)
            if p["type"]=="fetch-and-set-history":
                from PySide6.QtCore import QTimer
                QTimer.singleShot(0,lambda:client._accept_payload(dict(type="history-data",timeline=[],
                    history_uid="history",client_uid="client",conf_uid="fixture",context_id="ctx",
                    request_id=p["request_id"])))
            if p["type"]=="fetch-history-list":
                from PySide6.QtCore import QTimer
                QTimer.singleShot(0,lambda:client._accept_payload(dict(type="history-list",histories=[dict(uid="history",title="Synthetic")],timeline=[],
                    current_history_uid="history",client_uid="client",conf_uid="fixture",context_id="ctx",
                    request_id=p["request_id"])))
            return True
        client._send_json=synthetic_send
        controller.cfg.config_path=path
        controller.cfg.openai_models=[model]
        controller.llm_model=model
        view = create_existing_window_host(owner, bundle)
        owner.setCentralWidget(view)
        owner.show()
        until("!!document.querySelector('.rail-button[data-mode=chat]')")
        js("document.querySelector('.rail-button[data-mode=chat]').click()")
        until("!!document.querySelector('.native-reasoning select:not(:disabled)')")
        check("off-record",view.page().profile().isOffTheRecord())
        expected = ["","auto","off","low","medium","xhigh"] if local else ["","none","low","medium","high","xhigh","max"]
        check("model-options", js("return [...document.querySelector('.native-reasoning select').options].map(o=>o.value)") == expected)
        js(f"document.querySelector('.native-reasoning select').value='{default}'; document.querySelector('.native-reasoning button').click()")
        until("document.querySelector('.native-reasoning small').textContent.includes('已儲存')")
        from kuro_launcher.config import read_reasoning
        check("role-default",read_reasoning(path,"fixture",model)["preference"]==default)
        js("""const sel=document.querySelectorAll('.native-reasoning select')[1];
            sel.value='LEVEL';sel.dispatchEvent(new Event('change'));
            const text=document.querySelector('[data-composer-input]');
            text.value='請只回答 31 加 12 的數字。';text.dispatchEvent(new Event('input',{bubbles:true}));
            document.querySelector('[data-composer-action]').click();""".replace("LEVEL",once))
        until("document.querySelectorAll('.native-reasoning select')[1].value===''")
        check("one-turn", [p.get("reasoning_effort") for p in sent if p["type"]=="text-input"]==[once])
        scope=client._conversation_identity()
        if local:
            packet = dict(settings=path.read_text(encoding="utf8"), payload=next(p for p in sent if p["type"]=="text-input"))
            target = output/"consumer.json"
            subprocess.run(command+[str(target),"--from-qt"], input=json.dumps(packet).encode(), check=True, timeout=300)
            report = json.loads(target.read_text(encoding="utf8"))
            result["consumer"] = report
            check("provider-return", report["start"]["turn_id"] == report["ws"][0]["turn_id"])
            client._accept_payload(dict(report["start"],conversation_scope=scope))
            client._accept_payload(dict(report["ws"][0],conversation_scope=scope))
            until("document.querySelector('.native-reasoning small').textContent.includes('送出 medium')")
            tokens = report["history"][0]["requests"][0]["output_tokens"]
            check("provider-usage",js(f"return document.querySelector('.native-reasoning small').textContent.includes('輸出 {tokens}')"))
        else:
            client._accept_payload(dict(type="control",text="conversation-chain-start",turn_id="synthetic",conversation_scope=scope))
            client._accept_payload(dict(type="model-usage",turn_id="synthetic",conversation_scope=scope,
                requests=[dict(model=model,requested="high",status="completed",sent="high",reasoning_tokens=42)]))
            until("document.querySelector('.native-reasoning small').textContent.includes('推理 42')")
        check("missing-effective",js("return document.querySelector('.native-reasoning small').textContent.includes('回報 未知')"))
        result.update(status="ISOLATED_DOM_PASS",fingerprint=bundle.pin.fingerprint)
    except Exception as exc:
        result.update(status="FAIL", errorType=type(exc).__name__, error=str(exc))
        raise
    finally:
        socket.socket.connect = original_connect
        if view is not None: view.shutdown_candidate(); owner.close(); view.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete); app.processEvents()
        (output / "Result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__": raise SystemExit(main())
