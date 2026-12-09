"""Disposable Qt WebEngine DOM exercise. No account, network or installed renderer profile."""

import json, subprocess, sys
from pathlib import Path
from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile

root = Path(__file__).resolve().parents[1]
path = root / "devtools/original-git-web-host-20261010/frontend/src/calendar-panel.ts"
code = subprocess.check_output(
    [
        "node",
        "-e",
        """const ts=require('./pet-electron/node_modules/typescript');
for(const file of [process.argv[1].replace('calendar-panel.ts','calendar-month.ts'),process.argv[1]]) console.log('(()=>{'+ts.transpileModule(require('fs').readFileSync(file,'utf8'),
 {compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText+'\\n})();')""",
        str(path),
    ],
    cwd=root,
    encoding="utf8",
)
schedule = subprocess.check_output(
    [
        "node",
        "-e",
        """
const ts=require('./pet-electron/node_modules/typescript'),path=require('path');
const f=path.dirname(process.argv[1]),overlay=require(path.join(f,'../work-panel-history.cjs'));
console.log(ts.transpileModule(overlay.loadPanel(path.join(f,'work-panel/schedule.ts')),
 {compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText)
""",
        str(path),
    ],
    cwd=root,
    encoding="utf8",
)
app = QApplication([])
profile = QWebEngineProfile()
page = QWebEnginePage(profile)
from PySide6.QtWebEngineWidgets import QWebEngineView

view = QWebEngineView()
view.setPage(page)
view.show()
checks = []


def finished(ok):
    if not ok:
        app.exit(1)
        return
    page.runJavaScript(
        "const exports={};"
        + code
        + "\nconst require=()=>exports;\n"
        + schedule
        + """
    const dom=[],calls=[];
    const testSlots=exports.partition([
      ...["one","two"].map(id=>({id,state:"pending",item:{title:id,allDay:true,start:"2026-12-11",end:"2026-12-12"}})),
      {id:"mon",state:"pending",item:{title:"Monday",start:"2026-12-07T09:00:00Z",end:"2026-12-07T10:00:00Z"}}
    ],"UTC","2026-12-06","2026-12-13").slots;
    const testGrid=exports.monthGrid("2026-12-01","","",testSlots,true,()=>{});
    dom.push(testGrid.querySelectorAll(".km-slot").length===3&&!testGrid.querySelector(".km-more"));let poll,rev=1;
    window.setInterval=fn=>{poll=fn;return 1};
    const pause=()=>new Promise(resolve=>setTimeout(resolve,0));
    let release;const delayed=new Promise(resolve=>release=resolve);
    const live=new exports.SchedulePanel({schedule:async(action,body)=>{
      calls.push([action,body]);
      if(action==="status"){await delayed;return {ok:true,today:"2026-12-09",timezone:"UTC"};}
      if(action==="view")return {ok:true,version:String(rev),startDate:body.start,endDateExclusive:body.end,timezone:body.timezone,total:1,hasMore:false,coverage:"complete",calendar:{status:"unconnected"},
        items:[{id:"test:1",scheduleId:"test",state:"pending",overdue:true,item:{title:"updated-"+rev,kind:"event",start:"2026-12-09",end:"2026-12-10",allDay:true,notification:{enabled:false}}}]};
      return {ok:true,items:[]};
    }});
    document.body.append(live.root);
    const today=[...live.root.querySelectorAll("button")].find(b=>b.textContent==="今天");
    dom.push(today.disabled);today.click();release();
    const sent=[];
    const panel=new exports.CalendarPanel(async (_,body)=>{
      sent.push(body);return {ok:true,calendar:{state:"failed",reason:"etag_conflict",applied:false}};
    },()=>document.body.appendChild(document.createElement("dialog")),async()=>{});
    const warning=panel.header({status:"synced",operations:[{state:"unknown",operationId:"fixture"}]},"2026-12-09","2026-12-10");
    dom.push(warning.querySelector(":scope > .km-alert").textContent.includes("結果未確認"));
    const disconnected=panel.header({status:"unconnected"},"2026-12-09","2026-12-10");
    const failed=panel.header({status:"unconnected",authorization:"api_not_configured",
      authorizationFailure:{summary:"請檢查專案設定 (calendar_list / HTTP 403 / accessNotConfigured)"}},"2026-12-09","2026-12-10");
    dom.push(failed.textContent.includes("請檢查專案設定 (calendar_list / HTTP 403 / accessNotConfigured)"));
    const box=panel.header({account:"test",calendarId:"primary",timezone:"UTC",role:"owner"},"2026-12-31","2027-01-01");
    [...box.querySelectorAll("button")].find(b=>b.textContent==="新增行程").click();
    const d=document.querySelector("dialog"),title=d.querySelector("input");
    title.value="draft";d.querySelector("[type=checkbox]").click();
    const save=[...d.querySelectorAll("button")].find(b=>b.textContent==="儲存到 Google");
    save.click();
    setTimeout(()=>{title.value="revised";save.click()},0);
    """
    )
    QTimer.singleShot(
        300,
        lambda: page.runJavaScript(
            """JSON.stringify([
      disconnected.textContent.includes("尚未連線"),d.open,title.value==="revised",!save.disabled,
      d.querySelector("[role=alert]").textContent.includes("其他裝置"),
      sent.length===2,sent[0].operationId!==sent[1].operationId,
      sent[0].changes.end.date==="2027-01-01",sent[1].changes.summary==="revised"
    ])""",
            exercise,
        ),
    )


def exercise(value):
    if not value:
        app.exit(1)
        return
    checks.extend(json.loads(value))
    page.runJavaScript("""
    d.close();
    (async()=>{

      dom.push(live.root.textContent.includes("updated-1"),calls.some(([a,b])=>a==="calendar"&&b.action==="refresh"&&b.start==="2026-11-29"&&b.end==="2027-01-03"));
      dom.push(live.root.querySelector(".km-coverage").textContent.includes("僅本機資料")&&!live.root.querySelector(".partial"));
      live.root.querySelector("[data-day='2026-12-09']").focus();rev=2;poll();await pause();
      dom.push(live.root.textContent.includes("updated-2"),document.activeElement.dataset.day==="2026-12-09");
      dom.push(live.root.querySelector(".km-detail article .km-alert").innerText==="已逾期");
      live.root.querySelector(".km-info summary").click();
      live.root.querySelector(".km-detail article").focus();rev=5;poll();await pause();
      dom.push(live.root.querySelector(".km-info").open);
      dom.push(document.activeElement.matches(".km-detail article")&&document.activeElement.textContent.includes("updated-5"));
      [...live.root.querySelectorAll("button")].find(b=>b.textContent==="新增行程").click();
      const dialog=document.querySelector("dialog[open]"),input=dialog.querySelector("input");
      input.value="unsaved";input.focus();input.setSelectionRange(2,4);
      rev=3;poll();await pause();
      dom.push(dialog.open,input.value==="unsaved",input.selectionStart===2&&input.selectionEnd===4,
        !!dialog.querySelector("[data-calendar-change]"));
      rev=4;dialog.close();
    })();
    """)
    QTimer.singleShot(
        400,
        lambda: page.runJavaScript(
            'JSON.stringify([...dom,live.root.textContent.includes("updated-4")])', done
        ),
    )


def done(value):
    if value:
        checks.extend(json.loads(value))
    app.exit(0 if len(checks) == 26 and all(checks) else 1)


page.loadFinished.connect(finished)
QTimer.singleShot(12000, lambda: app.exit(2))
page.setHtml("<!DOCTYPE html><body></body>", QUrl("https://example.invalid/"))
rc = app.exec()
print("Qt DOM", checks)
view.close()
view = None
page = None
profile = None
sys.exit(rc)
