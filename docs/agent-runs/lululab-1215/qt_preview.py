"""Render the verified candidate in a disposable, offscreen Qt WebEngine owner."""
import os
import json
from pathlib import Path
import sys
import faulthandler
from types import SimpleNamespace

os.environ["QT_QPA_PLATFORM"] = "offscreen"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

from kuro_launcher.qt_web_host import create_existing_window_host, register_candidate_scheme
from kuro_launcher.qt_web_release import RELEASE_PIN, OwnerBundlePin, VerifiedOwnerBundle
from kuro_launcher.qt_chat_client import QtRuntimeChatClient
from PySide6.QtWidgets import QApplication, QMainWindow
from PySide6.QtCore import QEventLoop, QTimer, Qt

faulthandler.dump_traceback_later(35, exit=True)
def pause(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()

register_candidate_scheme()
QApplication.setAttribute(Qt.ApplicationAttribute.AA_UseSoftwareOpenGL)
app = QApplication(["qt-preview", "--webEngineArgs", "--disable-gpu"])
window = QMainWindow()
window.synthetic_disposable_owner = True
window.controller = SimpleNamespace(desktop_agents={})
chat = window.chat_client = QtRuntimeChatClient(window)
chat._connected = True
chat.client_uid, chat.context_id, chat.conf_uid = "demo-client", "demo-context", "yuki"
chat.history_protocol = "kuro.conversation.history.v1"
chat.current_history_uid = "lesson-07"
chat.current_history_title = "旅行日語 · 在車站問路"
chat.conf_name = chat.character_name = "Yuki"
chat.effective_model = "study-demo"
window.resize(1440, 1080)
directory = ROOT / "assets/qt-owner" / sys.argv[1]
if "--release" in sys.argv:
    pin = RELEASE_PIN
else:
    record = json.loads((directory/"owner-build.json").read_text(encoding="utf8"))
    pin = OwnerBundlePin(sys.argv[1],record["manifestSha256"],record["publicKey"],record["signature"])
bundle = VerifiedOwnerBundle.load(directory, pin)
print("verified host", bundle.pin.fingerprint, flush=True)
view = create_existing_window_host(window, bundle)
view.resize(window.size())
port = view.owner_port
adapter = port.adapter
record = []
project = dict(id="travel", name="旅行日語", icon="旅", actor="yuki", model="study-demo", thinking="medium",
               instructions="先用日文示範自然說法，再用繁體中文解釋。每次只練習一個場景，最後留一道口說題。",
               tools=["japanese-study"], references=["旅行筆記 · 車站與轉乘"], style="簡潔、自然，保留假名",
               memory="project", path="", revision=3)
actors = [dict(id=actor, name=name, active=actor=="yuki", ready=True, state="idle", unread=actor=="kuro",
               visible=True, presentation="preview", model=project["model"], project=project["name"])
          for actor,name in [("kuro","Kuro"),("yuki","Yuki"),("codex","Codex")]]
messages = [dict(role=role,content=text,message_id=str(i),timestamp=f"2026-12-15T10:{20+i}:00+08:00")
            for i,(role,text) in enumerate([
                ("human","到京都車站後，想問往嵐山的電車在哪裡搭，怎麼說比較自然？"),
                ("ai","すみません、嵐山方面の電車は何番線ですか。\n\n「何番線（なんばんせん）」是問第幾月台。開頭加上「すみません」，適合向站務員問路。"),
                ("human","如果我已經在月台上，想確認這班車有沒有到呢？"),
                ("ai","この電車は嵯峨嵐山に止まりますか。\n這班電車會停靠嵯峨嵐山站嗎？\n\n換你試試看。把目的地改成「京都」，問問看這班車會不會停。")
            ])]
point = dict(actor="yuki",history=chat.current_history_uid,project=project["id"])
voice = dict(mode="study",device="desktop",pinned=point,focus=point,active=None,remote=False,background_enabled=True,
             policies=[dict(project="travel",foreground="full",background="mute")],
             notifications=[dict(actor="kuro",history="",task="job-k",status="completed",version=7)],
             receipts=[dict(actor="Yuki",status="played",reason="manual")])
state = dict(adapter.chat_state(),aiState="idle")
fixture = dict(getChatState=state,getAgents=dict(agents=actors),getHistories=dict(histories=[], messages=messages,
               current_history_uid=chat.current_history_uid, identity=adapter.identity()),
               getProfile=dict(characters=[],projects=[],models=["study-demo"],
                               reasoning=dict(model="study-demo",levels=["low","medium","high"],preference="medium")),
               getData=dict(items=[],sections=[]),
               getState=state, getMemories=dict(memories=[]),getTools=dict(tools=[]))

def dispatch(method, p, done):
    if method=="workspace":
        record.append(p)
        if p["op"] == "voice" and p["args"]["action"] == "read":
            if p["args"] != dict(action="read",device="desktop",actor="kuro",task="job-k",version=7):
                done(dict(ok=False,error="CONFLICT"))
                return
            voice["notifications"] = []
        data=dict(roles=dict(roles=actors), projects=dict(projects=[project]), voice=voice,
                  get=dict(**point,timeline=messages,receipts=[]),
                  history=dict(histories=[dict(id=point["history"],title=chat.current_history_title,project="travel")]),
                  settings=dict(effective=dict(model="study-demo",thinking="medium"),
                                sources=dict(model="project",thinking="project")))
        done(dict(ok=True,data=data.get(p["op"],{})))
    elif method in fixture:
        done(dict(fixture[method],ok=True))
    else:
        done(dict(ok=False,error="synthetic_unavailable"))

adapter.dispatch = dispatch
window.show()

def js(code):
    result = []
    view.page().runJavaScript(code, 0, result.append)
    for _ in range(150):
        if result:
            return result[0]
        pause(20)
    raise AssertionError("JS timeout")

def wait(condition):
    for _ in range(80):
        if js("Boolean("+condition+")"):
            pause(280)
            return
        pause(100)
    raise AssertionError(js("document.body.innerText.slice(0,600)"))

def click(selector, title):
    expr=f"[...document.querySelectorAll('{selector}')].find(b=>b.textContent.startsWith('{title}'))"
    wait(expr)
    js(expr+".click()")

def shot(name):
    if "--no-shots" in sys.argv:
        return
    pause(350)
    image = view.grab()
    assert image.save(str(HERE / ("qt-"+name+".png")))
    print(name, image.size(), flush=True)

try:
    click(".rail-button","對話")
    port.publish("onChatState", state)
    wait("document.querySelector('.ws-read') && document.querySelector('.ws-bar')?.innerText.includes('學習')")
    shot("home")
    click(".ws-bar button","語音")
    wait("document.querySelector('.ws-body')?.innerText.includes('前景')")
    shot("voice")
    click(".ws-tabs button","工程")
    click(".ws-body button","編輯工程")
    wait("document.querySelector('.ws-body textarea')")
    shot("project")
    click(".ws-tabs button","關閉")
    click(".ws-read","朗讀")
    click(".ws-bar button","停止朗讀")
    assert [r["args"]["action"] for r in record if r["op"]=="voice" and "id" in r][-2:]==["play","stop"]
    assert not any(r["op"]=="stop" for r in record)
    print("manual voice and stop isolated")
    js("const input=document.querySelector('[data-composer-input]');input.value='本機草稿';input.dispatchEvent(new Event('input'))")
    port.publish("onWorkspaceChange", dict(actor="kuro",history="other",request="background",state="finished"))
    pause(300)
    assert js("document.querySelector('[data-composer-input]').value")=="本機草稿"
    assert not any(r["op"]=="get" and r["args"]["actor"]=="kuro" for r in record)
    assert len([r for r in record if r["args"].get("action")=="focus"])==1
    messages.append(dict(role="ai",content="跨端測試完成",message_id="web-response"))
    port.publish("onWorkspaceChange", dict(point,request="web",state="finished"))
    wait("document.body.innerText.includes('跨端測試完成')")
    assert js("document.querySelector('[data-composer-input]').value")=="本機草稿"
    assert js("document.body.innerText.split('跨端測試完成').length") == 2
    print("same history readback, no focus transfer or draft loss")
    original = adapter.identity()
    focus_count = sum(r["args"].get("action") == "focus" for r in record)
    click(".ws-bar button","通知")
    click(".ws-body button","標為已讀")
    wait("document.querySelector('.ws-body')?.innerText.includes('沒有待看通知')")
    reads = [r for r in record if r["op"]=="voice" and r["args"].get("action")=="read"]
    assert len(reads)==1 and reads[0]["id"] and not voice["notifications"]
    assert port.adapter is adapter and original == adapter.identity() and original["actor"] == "yuki"
    assert sum(r["args"].get("action") == "focus" for r in record) == focus_count
    assert js("document.querySelector('[data-composer-input]').value") == "本機草稿"
    print("Yuki focused, Kuro job-k version 7 acknowledged once, no switch or draft loss")
finally:
    view.shutdown_candidate()
    window.close()
    view.deleteLater()
    pause(150)
