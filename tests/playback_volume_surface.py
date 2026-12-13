"""Offscreen signed owner UI with synthetic Pet and no network or audio."""
import json
import os
from pathlib import Path
import socket
import sys
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "Open-LLM-VTuber/src")]


def main():
    os.environ["QT_QPA_PLATFORM"]="offscreen"
    os.environ["QT_QUICK_BACKEND"]="software"
    output = ROOT / ".tmp" / ("volume-surface-"+str(time.time_ns()))
    output.mkdir(parents=True, exist_ok=False)
    result = {"status": "RUNNING", "checks": [], "productionAdoption": False}
    from kuro_launcher.qt_web_release import prepare_owner_presentation, RELEASE_PIN
    from kuro_launcher.qt_web_host import create_existing_window_host
    bundle = prepare_owner_presentation(ROOT)  # Register scheme before QApplication.
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QMainWindow
    from kuro_launcher.qt_controller import QtLauncherController
    from kuro_launcher.qt_chat_client import QtRuntimeChatClient
    from web_candidate_fixtures import controller_fixture
    app = QApplication([]); app.setQuitOnLastWindowClosed(False)
    path = output / "synthetic-launcher.yaml"; path.write_text("fixture: true\n", encoding="utf-8")
    actual = QtLauncherController.__new__(QtLauncherController)
    actual.cfg = SimpleNamespace(config_path=path)
    controller = controller_fixture()
    state=dict(ok=True,instanceId="fixture",revision=0,volume=50,restore=50,persisted=True,
               connected=True,confUid="extra",busy=False,preview="idle",previewAvailable=True)
    actions,saves,delay,fail=[],[],[False],[""]
    def playback(change=None,**kwargs):
        if change:
            assert change["revision"]==state["revision"]
            action=change["action"]
            actions.append(action)
            if action=="set-playback":
                state.update(volume=change["volume"],restore=change["restore"],revision=state["revision"]+1,persisted=False)
                if change["commit"] and not fail[0]:
                    if delay[0]: time.sleep(.35); delay[0]=False
                    saves.append(change["volume"])
                    state["persisted"]=True
            elif not fail[0]:
                state["preview"]="playing" if action=="preview-voice" else "stopped"
            if fail[0]:
                reason,fail[0]=fail[0],""
                return dict(ok=False,error=reason)
        return dict(state)
    controller.pet_playback=playback
    controller.read_chat_speech_settings = actual.read_chat_speech_settings
    controller.update_chat_speech_settings = actual.update_chat_speech_settings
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
            if js("return !!(" + code + ");"): return
            app.processEvents(); time.sleep(.02)
        raise TimeoutError((code, actions))
    def check(name, passed):
        result["checks"].append({"name": name, "passed": bool(passed)})
        if not passed: raise AssertionError(name)
    def section(label):
        js("[...document.querySelectorAll('.settings-nav-item')].find(n=>n.querySelector('strong')?.textContent===" + json.dumps(label) + ").click();")
    try:
        view = create_existing_window_host(owner, bundle); owner.setCentralWidget(view); owner.show()
        until("!!document.querySelector('.rail-button[data-mode=settings]')")
        js("document.querySelector('.rail-button[data-mode=settings]').click();")
        section("語音與感知")
        until("!!document.querySelector('[name=chatSpeechPolicy]:not(:disabled)')")
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        def wait(ms=150):
            QTest.qWait(ms)
        def refresh():
            js("window.oldSensors=document.querySelector('[data-perception-controls]')")
            view.owner_port.refresh_status()
            until("!oldSensors.isConnected")
        until("document.querySelector('#pet-volume:not(:disabled)')")
        js("""window.s=document.querySelector('#pet-volume');
            window.m=document.querySelector('.playback-actions button');
            window.v=m.nextElementSibling;
            window.st=document.querySelector('.playback-status');
            window.events=[];
            for (const name of ['pointerdown','gotpointercapture','lostpointercapture','pointermove','pointerup','change','input'])
                s.addEventListener(name,e=>events.push([name,e.buttons,s.value,s.hasPointerCapture(e.pointerId)]));""")
        for width in (820,1100):
            owner.resize(width,1480 if width==1100 else 900)
            wait(400)
            check(f"layout-{width}",js("""const p=s.closest('section'), r=s.getBoundingClientRect();
                return p.parentNode.firstElementChild===p && p.scrollWidth<=p.clientWidth+1 &&
                  r.width>55 && r.right<=p.querySelector('output').getBoundingClientRect().left &&
                  v.getBoundingClientRect().right<=innerWidth && document.documentElement.scrollWidth<=innerWidth"""))
            check("capture",owner.grab().save(str(output/f"volume-{width}.png")))
        js("v.click();v.click()")
        until("v.textContent==='停止試聽'")
        check("one preview",actions.count('preview-voice')==1)
        pos=js("const r=s.getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2,r.width]")
        pt=QPoint(round(pos[0]),round(pos[1]))
        target=view.focusProxy() or view
        QTest.mousePress(target,Qt.LeftButton,Qt.NoModifier,pt)
        QTest.mouseMove(target,pt+QPoint(36,0),30)
        wait(100)
        refresh()
        wait(2550)
        refresh()
        check("mounted focused pointer",js("return s.isConnected && document.activeElement===s"))
        end=pt+QPoint(round(pos[2]*.3),42)
        QTest.mouseMove(target,end,30)
        wait(120)
        last=js("return s.valueAsNumber")
        check("captured outside range after refresh",js("return events.some(e=>e[0]==='gotpointercapture') && !events.some(e=>e[0]==='lostpointercapture')"))
        check("changed live before release",last>65 and not saves and state["volume"]==last)
        delay[0]=True
        QTest.mouseRelease(target,Qt.LeftButton,Qt.NoModifier,end)
        js("s.blur();v.click()")
        until("v.textContent==='試聽目前角色' && !v.disabled && st.textContent.includes('已套用')")
        check("single save and stop queued",saves==[last] and actions[-2:]==['set-playback','stop-preview'])
        js("s.focus()")
        QTest.keyPress(target,Qt.Key_Left)
        wait()
        refresh()
        check("keyboard focus",js("return document.activeElement===s"))
        QTest.keyRelease(target,Qt.Key_Left)
        until("st.textContent.includes('已套用')")
        check("keyboard saved",saves==[last,last-1])
        js("""s.dispatchEvent(new PointerEvent('pointerdown'));
            for (let i=1;i<=100;i++) {s.value=i;s.dispatchEvent(new Event('input'))}
            s.dispatchEvent(new PointerEvent('lostpointercapture'));s.blur()""")
        until("st.textContent.includes('已套用')")
        check("100 inputs coalesced and final saved once",saves==[last,last-1,100] and len(actions)<25)
        js("m.click()")
        until("m.textContent.startsWith('恢復') && st.textContent==='已靜音'")
        js("m.click()")
        until("st.textContent.includes('已套用')")
        check("restore",saves[-2:]==[0,100])
        owner.resize(820,900)
        wait()
        check("narrow controls reachable",js("return document.elementFromPoint(m.getBoundingClientRect().x+10,m.getBoundingClientRect().y+10)===m"))
        fail[0]="preview-unavailable"
        js("v.click()")
        until("st.textContent.includes('試聽無法')")
        check("preview failure leaves controls",js("return !s.disabled && !v.disabled"))
        js("v.click()")
        until("v.textContent==='停止試聽'")
        fail[0]='playback-save-failed'
        js("m.click()")
        until("st.textContent.includes('儲存失敗')")
        check("failed save can stop",js("return !s.disabled && !v.disabled && v.textContent==='停止試聽'"))
        js("v.click()")
        until("st.textContent.includes('尚未儲存')")
        js("document.querySelector('.playback-actions button:last-of-type').click()")
        until("st.textContent==='已靜音'")
        check("retry persisted",saves[-1]==0)
        owner.resize(1100,820)
        check("signed-source-pin", bundle.pin == RELEASE_PIN)
        check("default-values", js("return document.querySelector('[name=chatSpeechPolicy]').value==='summary' && document.querySelector('[name=chatSpeechLocale]').value==='ja-JP';"))
        check("three-policies", js("return [...document.querySelector('[name=chatSpeechPolicy]').options].map(o=>o.value).join(',')==='brief,summary,detailed';"))
        check("locale-capability-truth", js("return [...document.querySelector('[name=chatSpeechLocale]').options].filter(o=>o.value!=='ja-JP').every(o=>o.textContent.includes('未驗證')) && document.querySelector('[data-owner-chat-speech]').textContent.includes('暫不送合成');"))
        check("separate-Core-proactiveVoice", js("return !!document.querySelector('[name=proactiveVoice]') && document.querySelector('[name=proactiveVoice]').disabled && !document.querySelector('[name=chatSpeechPolicy]').disabled;"))
        js("window.__speechPanel=document.querySelector('[data-owner-chat-speech]'); document.querySelector('[name=chatSpeechPolicy]').value='detailed'; document.querySelector('[name=chatSpeechLocale]').value='en-US';")
        view.owner_port.publish("onState", view.owner_port.adapter.chat_state())
        until("document.querySelector('[data-owner-chat-speech]')===window.__speechPanel")
        check("polling-keeps-draft", js("return document.querySelector('[name=chatSpeechPolicy]').value==='detailed';"))
        js("document.querySelector('[data-chat-speech-save]').click();")
        until("document.querySelector('[data-chat-speech-status]').textContent.includes('已儲存並讀回')")
        check("real-Launcher-YAML-roundtrip", actual.read_chat_speech_settings()["settings"] == {"locale":"en-US", "policy":"detailed", "route":"dual_lane"})
        check("speech save independent",state["volume"]==0 and state["persisted"])
        section("工具與權限"); section("語音與感知")
        check("navigation-retains-values", js("return document.querySelector('[name=chatSpeechLocale]').value==='en-US' && document.querySelector('[name=chatSpeechPolicy]').value==='detailed';"))
        read = actual.read_chat_speech_settings()
        actual.update_chat_speech_settings({"locale":"ja-JP", "policy":"brief", "route":"dual_lane"}, read["revision"])
        js("document.querySelector('[data-chat-speech-reload]').click();")
        until("!document.querySelector('[name=chatSpeechPolicy]').disabled && document.querySelector('[name=chatSpeechPolicy]').value==='brief'")
        check("reload-reads-owner", js("return document.querySelector('[name=chatSpeechLocale]').value==='ja-JP';"))
        check("no-input-language-control", js("return ![...document.querySelectorAll('select,input')].some(n=>/inputLanguage|asrLanguage/.test(n.name));"))
        check("private-web-profile", view.page().profile().isOffTheRecord())
        result.update(actions=actions,saves=saves)
        result.update(status="ISOLATED_DOM_PASS", fingerprint=RELEASE_PIN.fingerprint)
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
