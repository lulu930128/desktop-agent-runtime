"""Real signed Qt surface. Only the desktop data sources unrelated to chat are isolated."""
import asyncio
import json
import threading
import time
from types import SimpleNamespace


class WindowProbe:
    def __init__(self, app, bundle, controller, primary, out, report, *, today=None, tools=False):
        from PySide6.QtWidgets import QMainWindow
        from PySide6.QtCore import QTimer, Qt
        from kuro_launcher.qt_controller import RuntimeStatus
        from kuro_launcher.qt_web_host import create_existing_window_host

        self.out, self.qt = out, app
        self.evidence = report["window"] = {"bundle": bundle.pin.fingerprint, "events": [], "errors": []}
        controller.lifecycle = SimpleNamespace(lock=threading.RLock())
        controller.llm_model, controller.thinking_power = primary.effective_model, primary.thinking_power
        controller.set_outfit("normal")
        controller.read_runtime_status = lambda: RuntimeStatus(False, False, True, False)
        controller.read_companion_diagnostics = lambda: {"ok": False}
        controller.presentation_state = lambda: {"ok": False}
        controller.read_today = today or (lambda: dict(contract="kuro.core.today.v1", complete=False,
                                             items=[], sections=[], sourceStates=[], limitations=["isolated"]))
        controller.read_core_status = lambda: dict(contract="kuro.core.api.v1", capabilities={
            "schedule": dict(contract="kuro.core.schedule.v1", materialization="incomplete")})
        controller.read_schedule_notifications = lambda: dict(items=[], preferences={})
        controller.read_schedule_view = lambda **kw: dict(items=[], coverage="incomplete", limitations=["isolated"])
        controller.read_memory_records = lambda **kw: []
        controller.memory_formation = lambda *_: None
        controller.memory_processing_status = lambda *_: None
        if not tools:
            controller.read_tool_policy_summary = lambda *_: {"tools": []}
        self.frame = QMainWindow()
        self.frame.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.frame.setWindowTitle("Kuro • 雙角色驗收")
        self.frame.controller, self.frame.chat_client = controller, primary
        self.view = create_existing_window_host(self.frame, bundle)
        self.port = self.view.owner_port
        for view in self.port.agents.views.values():
            def observe(method, params, context, call=view._owned_call):
                try:
                    return call(method, params, context)
                except Exception as exc:
                    import traceback
                    frames = traceback.extract_tb(exc.__traceback__)
                    self.evidence.setdefault("ownerFailures", []).append([
                        method, type(exc).__name__, frames[-1].name, frames[-1].lineno])
                    raise
            view._owned_call = observe
        self.frame.setCentralWidget(self.view)
        self.frame.resize(1160, 774)
        self.frame.show()
        self.timer = QTimer(self.frame)
        self.timer.timeout.connect(self.port.refresh_status)
        self.timer.start(2500)
        broker_reply = self.port.broker.response

        def observe_reply(request, result):
            if not result.get("ok"):
                before = request.get("expected") or {}
                now = self.port.adapter.identity()
                self.evidence.setdefault("rejections", []).append({
                    "method":request.get("method"), "reason":result.get("error"),
                    "changed":[k for k in now if now[k] != before.get(k)],
                    "unknown":bool(result.get("unknownResult")),
                })
            return broker_reply(request, result)

        self.port.broker.response = observe_reply

        def response(raw):
            result = json.loads(raw)["result"]
            if not result.get("ok"):
                self.evidence["errors"].append(result.get("error", "unavailable"))
        self.port.wire.response.connect(response)

    async def js(self, code):
        value = []
        self.view.page().runJavaScript("(()=>{const q=(s)=>document.querySelector(s);" + code + "})()", 0, value.append)
        end = time.monotonic() + 10
        while not value and time.monotonic() < end:
            self.qt.processEvents()
            await asyncio.sleep(.01)
        if not value:
            raise TimeoutError("qt-eval")
        return value[0]

    async def until(self, test, phase, seconds=12):
        end = time.monotonic() + seconds
        while not await self.js("return Boolean(" + test + ")"):
            if time.monotonic() > end:
                self.evidence["failure"] = phase
                await self.capture("failed")
                raise TimeoutError(phase)
            await asyncio.sleep(.03)
        self.evidence["events"].append(phase)

    async def capture(self, name):
        for _ in range(7):
            self.qt.processEvents()
            await asyncio.sleep(.025)
        assert self.view.grab().save(str(self.out / (name + ".png")))

    async def focus(self, uid):
        control = f'q(\'[data-agent="{uid}"]\')'
        await self.until(control + " && !" + control + ".disabled", "ready-" + uid)
        if await self.js("return " + control + ".getAttribute('aria-pressed')") != "true":
            await self.js(control + ".click()")
        await self.until(control + "?.getAttribute('aria-pressed')==='true' && !" + control + ".disabled", "focus-" + uid)
        assert self.port.adapter.chat.conf_uid == uid

    async def tool_settings(self, *, late=False):
        """Switch the actual primary agent and inspect only counts and bounded status."""
        results = self.evidence["toolScopes"] = []
        seen, release, finished = (threading.Event() for _ in range(3))
        controller = self.frame.controller
        read = controller.read_tool_policy_summary

        def held(*args):
            controller.read_tool_policy_summary = read
            data = read(*args)
            assert data["access"]["actor"] == "kuro_01"
            seen.set()
            assert release.wait(18)
            finished.set()
            return data

        target = ("Array.from(document.querySelectorAll('.settings-nav-item')).find("
                  "n=>n.querySelector('strong')?.textContent==='工具與權限')")
        for uid in ("kuro_01", "yumi_01", "kuro_01"):
            await self.until("q('[data-mode=chat]')", "tool-chat")
            await self.js("q('[data-mode=chat]').click()")
            await self.focus(uid)
            await self.js("q('[data-mode=settings]').click()")
            await self.until(target, "tool-settings")
            await self.js(target+".click()")
            await self.until("q('[data-tool-reload]:not(:disabled)')", "tool-loaded")
            await self.capture("tools-"+str(len(results)))
            summary = await self.js("""return JSON.stringify({
                status:q('[data-tool-status]').textContent.slice(0,150),
                first:q('[data-tool-service="kuro-filesystem"] summary .owner-tool-count')?.innerText,
                controls:document.querySelectorAll('[data-tool-toggle]').length,
                enabled:document.querySelectorAll('[data-tool-toggle]:not(:disabled)').length,
                current:q('[data-owner-tool-settings]')?.dataset.actor || ''
            })""")
            results.append(dict(uid=uid, **json.loads(summary)))
            if late and len(results) == 1:
                controller.read_tool_policy_summary = held
                await self.js("q('[data-tool-reload]').click()")
                deadline = time.monotonic() + 7
                while not seen.is_set() and time.monotonic() < deadline:
                    self.qt.processEvents()
                    await asyncio.sleep(.02)
                assert seen.is_set()
            if late and len(results) == 2:
                assert not finished.is_set() and results[-1]["current"] == "yumi_01"
                release.set()
                await self.until("q('[data-tool-status]').textContent.includes('未啟用')", "disabled")
                for _ in range(26):
                    self.qt.processEvents()
                    await asyncio.sleep(.03)
                assert finished.is_set()
                assert await self.js("return q('[data-owner-tool-settings]').dataset.actor") == uid
                assert not await self.js("return q('[data-tool-groups]').textContent.includes('可呼叫 1')")
                self.evidence["lateIgnored"] = True
        return results

    async def type(self, text):
        await self.js("const node=q('[data-composer-input]');node.value=" + json.dumps(text) +
                      ";node.dispatchEvent(new Event('input',{bubbles:true}));")

    async def enter(self):
        await self.until("q('[data-mode=chat]')", "web-owner")
        await self.js("q('[data-mode=chat]').click()")
        await self.focus("kuro_01")
        await self.until("q('[data-model-select]')?.options.length", "model-menu")
        await self.type("海邊的記號")
        await self.js("""
            const row=q('[data-file-input]'), dt=new DataTransfer();
            dt.items.add(new File(['only for A'],'a-note.txt',{type:'text/plain'}));
            row.files=dt.files;
            row.dispatchEvent(new Event('change', {bubbles:true}));""")
        await self.until("q('[data-attachment-row]')?.textContent.includes('a-note')", "file-a")
        await self.focus("yumi_01")
        await self.until("!q('[data-composer-input]').value && !q('[data-attachment-row]').textContent", "clear-b")
        await self.type("山間的記號")
        await self.focus("kuro_01")
        await self.until("q('[data-composer-input]').value==='海邊的記號' && q('[data-attachment-row]').textContent.includes('a-note')",
                         "restore-a")
        await self.js("q('[data-attachment-row] button').click()")
        await self.focus("yumi_01")
        await self.until("q('[data-composer-input]').value==='山間的記號' && !q('[data-attachment-row]').textContent", "restore-b")
        await self.focus("kuro_01")
        await self.capture("chat-ready")

    async def turnover(self, actors):
        # Real focus controls, drafts and periodic status refresh. No extra
        # provider calls: use the normal talk/verify flow after rotating.
        drafts = {}
        for n in range(4):
            for uid in actors:
                await self.focus(uid)
                text = await self.js("return q('[data-composer-input]').value")
                if uid in drafts:
                    assert text == drafts[uid]
                drafts[uid] = "草稿" + str(n) + uid
                await self.type(drafts[uid])
                self.port.refresh_status()
        assert not self.port.broker.uncertain

    async def preview(self, pet):
        observed = self.evidence["preview"] = {}
        button = "q('.playback-actions button:nth-child(2)')"
        async def states():
            return {uid: (await asyncio.to_thread(pet.read, uid))["renderer"]["playback"]
                    for uid in pet.actors}

        for actor in ("nori_probe", "mira_local", "yumi_01"):
            await self.until("q('[data-mode=chat]')", "has-chat")
            await self.js("q('[data-mode=chat]').click()")
            await self.focus(actor)
            await self.js("q('[data-mode=settings]').click()")
            target = "Array.from(document.querySelectorAll('.settings-nav-item')).find(n=>n.querySelector('strong')?.textContent==='語音與感知')"
            await self.until(target, "settings")
            await self.js(target+".click()")
            await self.until("q('#pet-volume:not(:disabled)')", "gain-" + actor)
            prior = await states()
            assert all(v["confUid"] == uid and v["previewAvailable"] for uid, v in prior.items())
            if actor == "mira_local":
                await self.until(button+".disabled && q('.playback-status').textContent.includes('沒有可用')",
                                 "headless-disabled")
                gain = next(iter(prior.values()))["volume"]
                updated = 41 if gain != 41 else 56
                await self.js("const s=q('#pet-volume');s.value=" + str(updated) +
                              ";s.dispatchEvent(new Event('input'));s.dispatchEvent(new Event('change'));")
                for _ in range(60):
                    values = await states()
                    if all(v["volume"] == updated and v["persisted"] for v in values.values()):
                        break
                    self.qt.processEvents()
                    await asyncio.sleep(.05)
                assert all(v["volume"] == updated and v["persisted"] for v in values.values())
                observed[actor] = dict(disabled=True, gain=updated, applied=len(values))
                await self.capture("headless-volume")
                continue
            await self.until("!" + button + ".disabled", "preview-ready-" + actor)
            await self.js(button + ".click()")
            await self.until(button + ".textContent==='停止試聽'", "preview-playing-" + actor)
            for _ in range(5):
                self.qt.processEvents()
                await asyncio.sleep(.08)
            current = await states()
            assert current[actor]["preview"] == "playing"
            assert not any(value["preview"] in ("playing","starting") for uid,value in current.items() if uid!=actor)
            await self.js(button + ".click()")
            await self.until(button + ".textContent==='試聽目前角色' && !" + button + ".disabled", "preview-done-" + actor)
            after = await states()
            observed[actor] = dict(start=current[actor]["preview"], stop=after[actor]["preview"])
            assert after[actor]["preview"] not in ("playing", "starting")
            assert all(before["volume"] == after[uid]["volume"] for uid,before in prior.items())

    async def watch_playback(self):
        # Deliberately remove the fallback poll so background updates must
        # arrive through the owner bridge. Read labels, not message text.
        self.timer.stop()
        await self.js("""
            const seen = window.speechLabels = {};
            const observe = () => document.querySelectorAll('[data-agent]').forEach(el => {
              const labels = seen[el.dataset.agent] ??= [];
              const label = el.querySelector('span')?.textContent;
              if (label && label !== labels.at(-1)) labels.push(label);
            });
            new MutationObserver(observe).observe(q('[data-view-root]'), {
              childList:true, subtree:true, characterData:true
            });
            observe();
        """)

    async def check_playback(self, actors):
        for uid in actors:
            await self.until(f"['在線','有新回覆'].includes(window.speechLabels['{uid}']?.at(-1))",
                             "speech-done-" + uid)
        labels = self.evidence["speechLabels"] = json.loads(await self.js("return JSON.stringify(window.speechLabels)"))
        for uid in actors:
            states = labels[uid]
            assert states.index("思考中") < states.index("說話中")
        self.timer.start(2500)

    async def talk(self, queries):
        for uid, prompt in queries.items():
            await self.focus(uid)
            await self.type(prompt)
            await self.js("q('[data-composer-action]').click()")
            await self.until("!q('[data-composer-input]').value && q('[data-composer-action]').classList.contains('stop')",
                             "submitted-" + uid)
        await self.capture("both-working")

    async def verify(self, clients):
        for uid, chat in clients.items():
            view = self.port.agents.views[chat]
            await self.focus(uid)
            own, other = {"kuro_01": ("星砂", "風鈴"), "yumi_01": ("風鈴", "星砂"),
                          "mira_local": ("月兔", "星砂")}[uid]
            await self.until("q('[data-message-inner]').innerText.includes('" + own +
                             "') && !q('[data-message-inner]').innerText.includes('" + other + "')", "isolated-" + uid)
            assert own in view.latest_assistant and other not in view.latest_assistant
            alias = {"kuro_01":"Kuro", "yumi_01":"Yuki", "mira_local":"Mira"}[uid]
            await self.until("Array.from(document.querySelectorAll('.message-role')).some(n=>n.textContent.toLowerCase()==='" + alias.lower() + "') && q('[data-model-select]').value==='" + chat.effective_model + "'", "author-model-" + uid)
            await self.capture(uid)
        self.frame.resize(760, 540)
        await self.until("innerWidth<=760 && !q('[data-owner-history-progress]')", "compact-settled")
        await self.capture("minimum")
        assert await self.js("return document.documentElement.scrollWidth<=innerWidth && q('[data-composer-action]').getBoundingClientRect().bottom<=innerHeight && q('[data-composer-action]').getBoundingClientRect().right<=innerWidth")

    async def browse(self):
        await self.until("q('[data-message-inner]')?.innerText.includes('00010000')", "visible-before")
        await self.until("q('[data-open-log]') && !q('[data-open-log]').disabled", "reader-ready")
        await self.js("q('[data-open-log]').click()")
        await self.until("q('.history-reader[open] [data-older]:enabled')", "reader-live")
        await self.capture("reader-live")
        await self.js("q('.history-reader [data-oldest]').click()")
        await self.until("q('.history-reader [data-entry=\"1\"]')", "oldest")
        await self.js("q('.history-reader input').value='00000003';q('.history-reader form').requestSubmit()")
        await self.until("q('.history-reader [data-entry=\"4\"] button') && !q('.history-reader [data-entry=\"1\"]')", "match")
        await self.js("q('.history-reader article button').click()")
        await self.until("q('.history-reader .located') && !q('.history-reader [data-back]').hidden", "context")
        self.frame.resize(760, 540)
        await self.until("innerWidth<=760 && q('.history-reader footer').getBoundingClientRect().bottom<=innerHeight", "reader-compact")
        await self.capture("reader-compact")
        await self.js("q('.history-reader [data-back]').click()")
        await self.until("q('.history-reader .located button') && q('.history-reader [data-back]').hidden", "back")
        await self.js("q('.history-reader [data-close]').click()")
        await self.until("!q('.history-reader') && q('[data-composer-input]').value==='海邊的記號'", "read-preserves-draft")
        await self.focus("yumi_01")
        await self.js("q('[data-open-log]').click()")
        await self.until("q('.history-reader[open]')?.textContent.includes('還沒有訊息')", "empty-peer")
        await self.js("q('.history-reader [data-close]').click()")
        await self.focus("kuro_01")
        await self.until("q('[data-message-inner]')?.innerText.includes('00010000')", "visible-return")
        await self.capture("reader-return")

    def expire_first_group_reply(self):
        # Let the signed write complete first. Lose only the bridge wait,
        # then deliver the now-late original reply through the real dispatcher.
        agents,broker=self.port.agents,self.port.broker
        original,dispatch=agents.workspace_event,agents.request
        audit=self.evidence["expired"]=dict(creates=[],lookups=[],lost=False)
        def submit(body,done,active):
            if body["action"]=="create":
                audit["creates"].append(body["operation"])
            if body["action"]=="receipt":
                audit["lookups"].append(body["operation"])
            dispatch(body,done,active)
        def receive(payload):
            if (payload.get("type")=="agent-work-result" and audit["creates"] and not audit["lost"]
                    and payload.get("result",{}).get("job")==audit["creates"][0]):
                op=audit["creates"][0]
                pending,=[item for item in broker.pending.values() if item.request["payload"].get("operation")==op]
                audit["lost"]=True
                pending.started -= broker.timeout + 1
                broker.expire()
            original(payload)
        agents.workspace_event=receive
        agents.request=submit

    async def group_dialogue(self):
        import sys
        self.frame.resize(1160,774)
        if "--expire-work" in sys.argv:
            self.expire_first_group_reply()
        await self.js("q('[data-group-chat]').click()")
        await self.until("q('.research-desk[open] .group-new textarea') && q('[data-group-member=yumi_01]')", "group-entry")
        await self.capture("group-start")
        if "--voice" in sys.argv:
            await self.js("""
                q('.group-composer .rd-inline input[type=checkbox]').click()
                window.observedVoices=[];
                window.observedPreparation=[];
                new MutationObserver(()=>{
                    for (const [phase,trace] of [['playing',window.observedVoices],['preparing',window.observedPreparation]]) {
                        const current=[...document.querySelectorAll('[data-playback='+phase+']')]
                            .map(n=>n.closest('[data-author]').dataset.author).join(",");
                        if(current && current!==trace.at(-1)) trace.push(current);
                    }
                }).observe(q('.rd-main'),{childList:true,subtree:true});
            """)
        async def ask(message):
            await self.js("const area=q('.group-composer textarea'); area.value="+json.dumps(message)+
                          ";area.dispatchEvent(new Event('input')); q('[data-group-send]').click()")
        await ask("我們一起設計一間在月球上的圖書館，名字是「月桂」。用短短一句話，各提一個特色。")
        await self.until("q('.group-log') && q('.group-log [data-author=kuro_01]')","group-active")
        finished="q('.group-footer .group-composer:not([data-waiting]) textarea')"
        await self.until("q('.group-footer [data-waiting] textarea')", "compose-ahead")
        await self.js("""
            const area=q('.group-composer textarea');
            area.value="邊聽邊寫"; area.dispatchEvent(new Event('input')); area.focus();
            area.setSelectionRange(1,3); window.typedAhead=area;
            const lead=q('.group-composer select');lead.value='yumi_01';lead.dispatchEvent(new Event('change'));
        """)
        assert await self.js("return q('[data-group-send]').disabled")
        await self.until(finished+" && document.querySelectorAll('.group-log [data-author]').length===2",
                         "group-finished",180)
        assert await self.js("""return window.typedAhead===document.activeElement &&
              window.typedAhead.value==='邊聽邊寫' && window.typedAhead.selectionStart===1 &&
              window.typedAhead.selectionEnd===3 && q('.group-composer select').value==='yumi_01' &&
              !q('[data-group-send]').disabled""")
        if "--voice" in sys.argv:
            self.evidence["observedPreparation"]=json.loads(await self.js("return JSON.stringify(window.observedPreparation)"))
            self.evidence["observedSpeakers"]=json.loads(await self.js("return JSON.stringify(window.observedVoices)"))
            assert self.evidence["observedSpeakers"]==["kuro_01","yumi_01"]
            await self.js("q('.group-composer .rd-inline input[type=checkbox]').click()")
        if "--expire-work" in sys.argv:
            trace=self.evidence["expired"]
            assert trace["lost"] and len(trace["creates"])==1 and trace["lookups"]==trace["creates"]
            assert "timeout_result_unknown" in self.evidence["errors"]
        await self.capture("group-turn")
        await self.js("const lead=q('.group-composer select');lead.value='yumi_01';lead.dispatchEvent(new Event('change'))")
        await ask("還記得剛才的館名嗎？請帶上館名，再接一句你們的想法。")
        await self.until(finished+" && document.querySelectorAll('.group-self').length===2",
                         "follow-up",120)
        assert await self.js("return q('.group-log [data-author]')?.dataset.author==='yumi_01'")
        assert await self.js("return Array.from(document.querySelectorAll('.group-log [data-author] p')).every(n=>n.textContent.includes('月桂'))")
        assert await self.js("return !q('.group-log').textContent.includes('海邊的記號')")
        await self.capture("group-follow")
        await self.js("const area=q('.group-composer textarea');area.value='未送出的群組草稿';area.dispatchEvent(new Event('input'));q('.rd-close').click()")
        await self.until("q('[data-composer-input]').value==='海邊的記號' && !q('.research-desk[open]')","private-draft")
        await self.focus("yumi_01")
        await self.until("q('[data-composer-input]').value==='山間的記號'", "other-private-draft")
        self.frame.resize(760,540)
        await self.js("q('[data-group-chat]').click()")
        await self.until("q('.research-desk[open] .group-composer textarea')?.value==='未送出的群組草稿' && innerWidth<=760",
                         "group-draft")
        assert await self.js("return q('.rd-main').scrollWidth<=q('.rd-main').clientWidth && q('.research-desk').getBoundingClientRect().right<=innerWidth")
        await self.until("q('.group-composer textarea').getBoundingClientRect().bottom<=q('.rd-main').getBoundingClientRect().bottom",
                         "visible-draft")
        await self.capture("group-small")
        await ask("再各提一個不同的理由，給我們的月球圖書館選一句標語。說說為什麼這句話適合，請用自己的話。")
        await self.until("document.querySelectorAll('.group-self').length===3 && q('.group-log').scrollHeight>q('.group-log').clientHeight",
                         "new-messages")
        await self.js("q('.group-log').scrollTop=0")
        await self.until(finished+" && document.querySelectorAll('.group-self').length===3",
                         "third-round",120)
        await self.until("q('.group-log').scrollTop===0", "scroll-retained")
        await self.capture("group-reading")
        await self.js("q('.rd-close').click()")

    async def mixed_papers(self, task):
        self.frame.resize(1160,774)
        await self.js("q('[data-research]').click()")
        row = f"q('[data-work={json.dumps(task['id'])}]')"
        await self.until(row, "published-team")
        await self.js(f"{row}.click()")
        await self.until("document.querySelectorAll('.rd-writing').length===4", "all-three-and-summary")
        local = {s["phase"]:s["result"] for s in task["steps"] if s["actor"] == "mira_local"}
        urls = {p["label"]:p["url"] for p in local["read"]["items"]}
        selector = ("Array.from(document.querySelectorAll('.rd-writing'))"
                    ".find(n=>n.querySelector('h3').textContent==='Mira')")
        await self.until(f"{selector}?.textContent.includes('qwen2.5:7b')", "local-identity")
        clicked = []
        for label in local["write"]["citations"]:
            button = (f"Array.from({selector}.querySelectorAll('.rd-ref'))"
                      f".find(n=>n.textContent==={json.dumps('['+label+']')})")
            await self.until(button, "label-"+label)
            await self.js(f"{button}.click()")
            await self.until("q('.rd-main details[open] .rd-paper:has(.rd-back) input')?.value==="
                             + json.dumps(urls[label]), "source-"+label)
            await self.js("q('.rd-back').click()")
            await self.until(f"document.activeElement==={button}", "return-"+label)
            clicked.append(label)
        assert clicked
        self.evidence["localReferences"] = clicked
        await self.capture("mixed-publication")
        await self.js("q('.rd-close').click()")
        await self.until("!q('.research-desk[open]')", "leave-research")

    async def bibliography(self, key):
        self.frame.resize(1160,774)
        await self.js("q('[data-research]').click()")
        row = f"q('[data-work={json.dumps(key)}]')"
        await self.until(row, "cross-day-publication")
        await self.js(f"{row}.click()")
        await self.until("document.querySelectorAll('.rd-evidence').length===3", "three-bibliographies")
        evidence = json.loads(await self.js(
            "return JSON.stringify(Array.from(document.querySelectorAll('.rd-evidence'), n=>n.textContent))"))
        assert evidence == [f"引用 {n} 次 · {k} 個作者標記 · {m} 個不同來源"
                            for n,k,m in [(9,5,3),(2,2,2),(3,3,3)]], evidence
        self.evidence["citations"] = evidence
        await self.capture("distinct-papers")
        assert await self.js("return q('.rd-credits summary')?.textContent==='本期個人稿共引用 3 份來源，其中 2 份由多位作者引用'")
        await self.js("q('.rd-credits summary').click(); q('.rd-credits').scrollIntoView()")
        await self.until("q('.rd-credits[open]') && document.querySelectorAll('.rd-credit-ref').length===5",
                         "per-author-citations")
        await self.capture("common-sources")
        await self.js("Array.from(document.querySelectorAll('.rd-credit-ref')).find(n=>n.textContent==='[S1.3]').click()")
        await self.until("q('.rd-main details[open] .rd-paper:has(.rd-back) input')?.value.includes('2609.16730')", "shared-source")
        await self.js("q('.rd-back').click()")
        await self.until("document.activeElement?.classList.contains('rd-credit-ref')", "credit-return")
        await self.js("q('.rd-credits summary').click(); q('.rd-ref').click()")
        await self.until("q('.rd-main details[open] .rd-paper:has(.rd-back) input')?.value.startsWith('https://arxiv.org/')",
                         "resolve-original")
        await self.js("q('.rd-back').click()")
        await self.until("document.activeElement?.classList.contains('rd-ref')", "resume-reading")
        await self.js("q('.rd-close').click()")
        await self.until("!q('.research-desk[open]')", "leave-research")

    async def research(self):
        self.frame.resize(1160,774)
        await self.js("q('[data-research]').click()")
        await self.until("q('.research-desk[open] [data-member=yumi_01]')", "research-entry")
        await self.capture("assign")
        await self.js("""
            const topic=q('.rd-form textarea');
            topic.value='語言模型的長期記憶如何評估跨日時間推理與更正？';
            topic.dispatchEvent(new Event('input',{bubbles:true}));
            q('.rd-form > .rd-check:last-of-type input').checked=true;
            q('[data-start-work]').click();""")
        await self.until("q('.rd-progress')", "research-assigned")
        await self.capture("researching")
        await self.js("q('.rd-close').click()")
        await self.focus("kuro_01")
        await self.until("q('[data-research] .rd-count').textContent==='1'", "new-result", 120)
        await self.until("q('.rd-open-result')?.textContent.includes('查看成果')", "preview")
        assert await self.js("return q('[data-composer-input]').value==='海邊的記號' && !q('.research-desk[open]')")
        await self.capture("preview")
        await self.js("q('.rd-open-result').click()")
        await self.until("document.querySelectorAll('.rd-writing').length===3 && q('.rd-ref')", "complete-result")
        await self.until("!q('[data-research] .rd-count').textContent", "seen")
        await self.capture("written")
        await self.js("q('.rd-ref').click()")
        await self.until("q('.rd-main details[open] .rd-paper input')?.value.startsWith('https://')", "real-reference")
        assert await self.js("return q('.rd-writing h3').textContent.includes('彙整') && !q('.rd-writing').textContent.includes('**')")
        await self.capture("papers")
        await self.js("q('.rd-back').click()")
        await self.until("document.activeElement?.classList.contains('rd-ref')", "return-to-reference")
        await self.capture("returned")
        await self.js("q('.rd-heading .rd-primary').click()")
        await self.until("q('.rd-form textarea') && q('.rd-form > p')", "research-handoff")
        await self.js("q('[data-member=kuro_01]').click(); q('.rd-form textarea').value='請把前面的討論整理成一個對照實驗。'; q('[data-start-work]').click()")
        await self.until("document.querySelectorAll('[data-work]').length===2 && q('.rd-writing') && q('.rd-heading h2').textContent.includes('對照實驗')", "handoff-completed",90)
        await self.js("const search=q('.rd-body input[type=search]');search.value='跨日';search.dispatchEvent(new Event('input'))")
        await self.until("document.querySelectorAll('[data-work]').length===1 && q('[data-work]').textContent.includes('跨日')", "find-topic")
        await self.js("const search=q('.rd-body input[type=search]');search.value='';search.dispatchEvent(new Event('input'))")
        await self.until("document.querySelectorAll('[data-work]').length===2", "restore-list")
        await self.js("q('.research-desk > header button').click()")
        await self.until("q('.rd-main h2')?.textContent==='角色與成長' && q('.rd-writing')","self-history")
        await self.capture("profile")
        if await self.js("return !!q('.rd-writing button') && q('.rd-writing button').textContent==='還原原始人格'"):
            await self.js("q('.rd-writing button').click()")
            await self.until("q('.rd-writing summary')?.textContent.includes('原始人格')", "compare-baseline")
            await self.js("q('.rd-writing summary').click()")
            await self.until("q('.rd-writing details[open] h4')","compare-fields")
            await self.capture("compare")
            await self.js("Array.from(document.querySelectorAll('.rd-writing button')).find(b=>b.textContent==='還原這一版').click()")
            await self.until("q('.rd-writing summary')?.textContent.includes('使用中')", "restore-growth")
        await self.js("q('[data-new-work]').click()")
        self.frame.resize(760,540)
        await self.until("innerWidth<=760 && q('.rd-form textarea')", "small-research")
        await self.capture("minimum-research")
        assert await self.js("return q('.rd-main').scrollWidth<=q('.rd-main').clientWidth && q('.research-desk').getBoundingClientRect().right<=innerWidth")
        await self.js("q('.rd-close').click()")

    def close(self):
        self.timer.stop()
        self.view.shutdown_candidate()
        self.frame.close()
        self.frame.deleteLater()
        from PySide6.QtCore import QCoreApplication, QEvent
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.qt.processEvents()
