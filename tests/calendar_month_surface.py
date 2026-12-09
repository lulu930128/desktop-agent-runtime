"""Signed Today shell, real Qt bridge and isolated HTTP Core. Only synthetic screenshots."""

import argparse, json, os, sys, time, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "Open-LLM-VTuber/src")]
from calendar_fixture import Fixture
from web_candidate_fixtures import controller_fixture
from kuro_launcher.qt_web_release import OwnerBundlePin, VerifiedOwnerBundle
from kuro_launcher.qt_web_host import register_candidate_scheme, create_existing_window_host
from kuro_launcher.qt_controller import QtLauncherController
from kuro_launcher.qt_chat_client import QtRuntimeChatClient
from kuro_launcher.core_runtime import CoreRuntime
from PySide6.QtWidgets import QApplication, QMainWindow


class Surface(Fixture, unittest.TestCase):
    def runTest(self):
        events = self.events[self.primary]

        def event(key, title, start, end, **extra):
            field = "dateTime" if "T" in start else "date"
            events[key] = dict(
                id=key, etag='"one"', summary=title, start={field: start}, end={field: end}, **extra
            )

        event("trip", "跨年旅行", "2026-12-30", "2027-01-06")
        event(
            "table",
            "晚餐訂位",
            "2026-12-09T10:30:00Z",
            "2026-12-09T12:00:00Z",
            eventType="fromGmail",
            description="訂位原文\nhttps://example.invalid/" + "abc" * 140,
        )
        event(
            "review",
            "設計討論",
            "2026-12-09T01:00:00Z",
            "2026-12-09T02:00:00Z",
            location="工作室",
            description="確認下一版的版面與時程",
        )
        event("night", "跨夜列車", "2026-12-12T15:30:00Z", "2026-12-12T17:00:00Z")
        event("book", "讀書會", "2026-12-16T06:00:00Z", "2026-12-16T07:00:00Z")
        event("leave", "休假", "2026-12-20", "2026-12-23")
        for i in range(101):
            event("dense" + str(i), "分組討論 " + str(i), "2026-12-17T04:00:00Z", "2026-12-17T05:00:00Z")
        self.connect()
        self.cmd(action="sync", start="2026-11-29", end="2027-01-03")
        core = CoreRuntime(NS(core_enabled=True, core_port=self.server.port, root=ROOT), None)
        core.token, core.instance, core.proc = "s" * 40, "test", NS(popen=NS(pid=os.getpid()))
        actual = object.__new__(QtLauncherController)
        actual.core_runtime = core
        c = controller_fixture()
        c.presentation_state.return_value = {"ok": False, "state": "unavailable"}
        c.read_companion_diagnostics.return_value = {"ok": False, "state": "unavailable"}
        c.read_core_status.return_value["capabilities"]["schedule"].update(
            today="2026-12-09", timezone="Asia/Taipei"
        )

        def command(body):
            result = actual.schedule_calendar(body)
            # Fixture disables the background worker. Publish December through the
            # real owner, then deliberately leave January pending.
            if body.get("start") == "2026-11-29":
                self.cmd(action="sync")
            return result

        c.schedule_calendar.side_effect = command
        c.read_schedule_view.side_effect = actual.read_schedule_view
        owner = QMainWindow()
        owner.controller = c
        owner.chat_client = QtRuntimeChatClient(owner)
        owner._apply_lifecycle_status = Mock()
        view = create_existing_window_host(owner, bundle)
        owner.setCentralWidget(view)
        owner.resize(1366, 960)
        from PySide6.QtCore import Qt

        owner.setAttribute(Qt.WA_ShowWithoutActivating)
        owner.show()
        checks = []
        sizes = []

        def pump(seconds):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                app.processEvents()
                time.sleep(0.005)

        def js(code):
            values = []
            view.page().runJavaScript("JSON.stringify((()=>{" + code + "})())", values.append)
            end = time.monotonic() + 6
            while not values and time.monotonic() < end:
                pump(0.01)
            return json.loads(values[0] or "null")

        def expect(label, expr):
            end = time.monotonic() + 10
            while not js("return !!(" + expr + ")"):
                if time.monotonic() > end:
                    raise AssertionError(
                        (
                            label,
                            js("return document.querySelector('#local-schedule')?.innerText.slice(0,190)"),
                            len(c.read_schedule_view.call_args_list),
                        )
                    )
                pump(0.05)
            checks.append(label)

        try:
            expect("shell", "document.querySelector('.rail-button[data-mode=today]')")
            js(
                "window.q=s=>document.querySelector(s);window.qa=s=>Array.from(document.querySelectorAll(s));window.by=t=>qa('button').find(b=>b.textContent===t)"
            )
            js("q('.rail-button[data-mode=today]').click()")
            expect("month", "qa('.km-day').length===35 && q('.km-detail')?.textContent.includes('工作室')")
            expect(
                "complete", "!q('.km-coverage.partial') && q('.km-coverage').textContent.includes('107 筆')"
            )
            expect("tab order", "qa('.km-day').every((b,i,a)=>!i||b.dataset.day>a[i-1].dataset.day)")
            expect("no unrelated lane collision", "!q('[data-key=\"more:2026-12-09\"]')")
            expect("midnight split", "qa('.km-slot').filter(b=>b.title.includes('跨夜列車')).length===2")
            expect(
                "Gmail capabilities",
                "qa('.km-detail article').some(a=>a.textContent.includes('晚餐訂位')&&a.textContent.includes('從日曆移除')&&!a.textContent.includes('編輯'))",
            )
            js("window.meal=()=>qa('.km-detail article').find(a=>a.textContent.includes('晚餐訂位'))")
            expect(
                "compact default",
                """meal().innerText.includes('18:30–20:00') &&
              !meal().querySelector('details').open && !meal().innerText.includes('primary-test') &&
              !meal().innerText.includes('fromGmail') && !meal().innerText.includes('訂位原文') &&
              meal().innerText.includes('從日曆移除') && meal().innerText.includes('更多資訊')""",
            )
            js("meal().querySelector('summary').click()")
            expect(
                "full metadata",
                """meal().innerText.includes('primary-test') &&
              meal().innerText.includes('fromGmail') && meal().innerText.includes('訂位原文') &&
              meal().innerText.includes('https://example.invalid/'+'abc'.repeat(140))""",
            )
            js("q('#local-schedule').scrollIntoView({block:'start'})")
            pump(0.2)
            self.assertTrue(view.grab().save(str(output / "expanded.png")))
            js("meal().querySelector('summary').click()")
            js("q('.priority-item').click()")
            expect("Today drawer", "q('.stage.has-detail')")
            pump(0.25)
            print(
                "drawer",
                js(
                    "return [q('#local-schedule').clientWidth,q('.view-root').scrollWidth,q('.view-root').clientWidth,q('.km-grid').getBoundingClientRect().width,q('.km-detail').offsetTop,q('.km-grid').offsetTop]"
                ),
                flush=True,
            )
            expect(
                "drawer layout",
                "q('.view-root').scrollWidth<=q('.view-root').clientWidth+1 && (q('#local-schedule').clientWidth<=840)===(q('.km-detail').getBoundingClientRect().top>=q('.km-grid').getBoundingClientRect().bottom)",
            )
            js("q('#local-schedule').scrollIntoView({block:'start'})")
            pump(0.2)
            self.assertTrue(view.grab().save(str(output / "drawer.png")))
            js("q('[aria-label=關閉詳情]').click()")
            for width in (1366, 1024, 736, 520):
                owner.resize(width, 960)
                pump(0.25)
                js("q('#local-schedule').scrollIntoView({block:'start'})")
                pump(0.25)
                metrics = js("""const r=q('.view-root'),g=q('.km-grid').getBoundingClientRect(),d=q('.km-detail').getBoundingClientRect();
                    return {width:innerWidth,container:q('#local-schedule').clientWidth,overflow:r.scrollWidth-r.clientWidth,
                    stacked:d.top>=g.bottom,grid:Math.round(g.width),columns:q('.km-week').querySelectorAll('.km-day').length,
                    rows:qa('.km-week').length,details:qa('.km-detail article').length}""")
                sizes.append(metrics)
                print(metrics, flush=True)
                self.assertLessEqual(metrics["overflow"], 1)
                self.assertEqual(metrics["stacked"], metrics["container"] <= 840)
                self.assertTrue(view.grab().save(str(output / f"month-{width}.png")))
                js("q('[data-key=\"more:2026-12-17\"]').click()")
                expect(
                    "all dense rows " + str(width),
                    "qa('.km-detail article').length===101 && q('.km-detail').getBoundingClientRect().top<innerHeight",
                )
                js("qa('.km-slot').find(b=>b.title.includes('設計討論')).click()")
                expect(
                    "event focus " + str(width),
                    "document.activeElement.matches('.km-detail article') && document.activeElement.getBoundingClientRect().top<innerHeight",
                )
            js("by('編輯').click()")
            expect("edit prefill", "q('dialog[open] input')?.value==='設計討論'")
            js("q('dialog[open]').close()")
            pump(0.35)
            js("q('[data-day=\"2026-12-31\"]').click();by('新增行程').click()")
            expect("new date", "q('dialog[open] input[type=datetime-local]')?.value.startsWith('2026-12-31')")
            js("q('dialog[open]').close()")
            pump(0.35)
            js("q('.km-sync summary').click();by('清單').click()")
            expect(
                "list and settings",
                "q('.km-sync details[open]') && by('立即同步') && by('提醒設定') && qa('#local-schedule article').length===107",
            )
            expect(
                "list compact with date",
                """qa('#local-schedule article').some(a=>
              a.innerText.includes('晚餐訂位') && a.innerText.includes('2026-12-09 18:30–20:00') &&
              !a.innerText.includes('訂位原文') && !a.innerText.includes('fromGmail'))""",
            )
            js("by('月曆').click();q('[aria-label=下一個月]').click()")
            expect("settings retained", "q('.km-sync details[open]')")
            expect(
                "January",
                "q('[data-day=\"2027-01-31\"]') && qa('.km-slot').some(b=>b.title.includes('跨年旅行'))",
            )
            js("q('[data-day=\"2027-01-06\"]').click()")
            expect(
                "exclusive and partial",
                "!q('.km-detail article') && q('.km-detail').textContent.includes('尚未完整')",
            )
            expect(
                "no false empty",
                "q('.km-coverage.partial') && !q('.km-detail').textContent.includes('沒有安排')",
            )
            expect("local create", "by('本機待辦、學習或僅存本機')")
            js("by('本機待辦、學習或僅存本機').click()")
            expect(
                "local date", "q('dialog[open] input[type=datetime-local]')?.value.startsWith('2027-01-06')"
            )
            js("q('dialog[open]').close()")
            self.assertFalse(self.writes)
            queries = [call.kwargs for call in c.read_schedule_view.call_args_list]
            self.assertTrue(any(q["offset"] == 100 for q in queries))
            self.assertTrue(any(q["end"] == "2027-02-07" for q in queries))
            record = dict(
                fingerprint=bundle.pin.fingerprint,
                checks=checks,
                sizes=sizes,
                queries=queries,
                providerWrites=0,
            )
            (output / "dom.json").write_text(json.dumps(record, indent=2), encoding="utf8")
            print("passed", len(checks))
        finally:
            view.shutdown_candidate()
            owner.close()
            view.deleteLater()
            pump(0.1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("fingerprint")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    output = args.output
    output.mkdir(parents=True, exist_ok=False)
    folder = ROOT / "assets/qt-owner" / args.fingerprint
    r = json.loads((folder / "owner-build.json").read_text())
    pin = OwnerBundlePin(*(r[k] for k in ("fingerprint", "manifestSha256", "publicKey", "signature")))
    bundle = VerifiedOwnerBundle.load(folder, pin)
    register_candidate_scheme()
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    result = unittest.TextTestRunner().run(Surface())
    sys.exit(not result.wasSuccessful())
