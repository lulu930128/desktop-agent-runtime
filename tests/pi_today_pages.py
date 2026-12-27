"""Run with ProjectTestTemp, Qt projection and isolated headless Chromium. No live Hub, profile or mail."""
import json
import os
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import patch

from kuro_core.api_server import CoreApiServer
from kuro_core.today_capability import TodayCapability
from kuro_launcher.core_runtime import CoreRuntime
from kuro_launcher.qt_web_adapter import today_projection
from kuro_launcher.qt_web_protocol import MAX_BYTES
from test_g2_integration_boundaries import registry, parts, NOW
from test_kuro_core_api_host import TOKEN
from test_kuro_core_work_g1 import evidence
from test_today_delivery import source


def desktop():
    sources = registry(japanese_study=True, english_study=True)
    for name in ("japanese_study", "english_study"):
        rows = parts(name, rows=False)
        for index, bucket in enumerate(("due", "plan"), 1):
            rows[index].update(count=100, items=[
                dict(item_id=f"{bucket}-{i}", title=f"{name}-{bucket}-{i}", due_at=NOW.isoformat())
                for i in range(1, 101)])
        sources.readonly_sources[name].snapshot = (rows, NOW)
    mail = source("mail", *(evidence(evidence_id=f"mail:{i}", dedup_key=f"mail:{i}", title=f"mail-{i}")
                             for i in range(500)))
    temp = Path(os.environ["PROJECT_TEST_TEMP"])
    sources.integrations["mail"] = SimpleNamespace(status_path=temp/"mail.json", ttl_seconds=1800, max_bytes=65536)
    api = CoreApiServer(port=0, token=TOKEN)
    TodayCapability(sources, mail_work_path=temp/"work.json").register_routes(api)
    api.start()
    try:
        runtime = CoreRuntime(SimpleNamespace(core_port=api.port), print)
        runtime.token = TOKEN
        with patch("kuro_core.today_capability.read_mail_work", return_value=mail):
            start = time.perf_counter()
            raw = runtime.request("/v1/today?view=desktop")
            elapsed = time.perf_counter() - start
            compact = runtime.request("/v1/today")
        data = today_projection(raw)
        assert len(raw["items"]) == 900, raw["sourceOverview"]
        assert len(json.dumps(data).encode()) <= MAX_BYTES
        assert {i["source"] for i in compact["items"]} == {"mail", "japanese_study", "english_study"}
        assert not compact["complete"]
        print("desktop ms", round(elapsed * 1000), "Qt bytes", len(json.dumps(data).encode()),
              "compact rows", len(compact["items"]))
        return data
    finally:
        api.stop()
        sources.close()


def main():
    repo = Path(__file__).resolve().parents[1]
    temp = Path(os.environ["PROJECT_TEST_TEMP"]).resolve()
    assert temp.parent == repo / "temp"
    data = desktop()
    modules = subprocess.check_output(["node", "-e", r"""
const ts=require('./pet-electron/node_modules/typescript'),fs=require('fs');
const root='devtools/original-git-web-host-20261010/frontend/src/';
for(const name of ['desk-controls','reasoning','voice-controls','owner-presentation',
                   'work-panel/model','canonical-model','today-sources']){
 const js=ts.transpileModule(fs.readFileSync(root+name+'.ts','utf8'),{
   compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText;
 console.log('lib["./'+name+'"]={};((exports,require)=>{'+js+'\n})(lib["./'+name+'"],key=>lib[key]);');
}
"""], cwd=repo, encoding="utf8")
    script = "(()=>{const lib={};" + modules + "const data=" + json.dumps(data) + ";" + """
const list=new lib['./today-sources'].TodaySources().render(data,()=>{});
document.body.append(list);
const result={};
for(const id of ['japanese_study','english_study','mail']){
  list.querySelector('[data-source-id="'+id+'"]').click();
  const next=list.querySelector('nav button:last-child'), seen=[];
  for(let i=0;i<55;i++){
    seen.push(...[...list.querySelectorAll('.source-item-title')].map(n=>n.textContent));
    if(next.disabled) break;
    next.click();
  }
  const expected=data.canonical.items.filter(x=>x.source===id).map(x=>x.title);
  if(JSON.stringify(expected)!==JSON.stringify(seen)) return 'order';
  if(id!=='mail' && !['due-21','plan-21','due-100','plan-100'].every(k=>seen.includes(id+'-'+k))) return 'missing';
  result[id]=list.querySelector('.owner-source-range').textContent;
}
return JSON.stringify(result);
})()"""
    # Use the same Qt renderer sources with a disposable browser context.
    # The desktop interpreter has Qt. The system Python has Playwright.
    runner = """
from playwright.sync_api import sync_playwright
import sys
with sync_playwright() as pw:
    browser = pw.chromium.launch(channel='chrome', headless=True)
    try:
        page = browser.new_page()
        page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body='<body></body>'))
        page.goto('http://127.0.0.1/')
        print(page.evaluate(sys.stdin.read()))
    finally:
        browser.close()
"""
    result = subprocess.run(["py", "-3.12", "-B", "-c", runner], input=script,
                            text=True, encoding="utf8", stdout=subprocess.PIPE, check=True)
    print(result.stdout.strip())
    assert json.loads(result.stdout) == {
        "japanese_study": "199–200 / 200", "english_study": "199–200 / 200", "mail": "487–500 / 500"}


if __name__ == "__main__":
    main()
