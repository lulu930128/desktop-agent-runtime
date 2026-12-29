// Exercise the unbundled Qt owner component without touching its signed release.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("../pet-electron/node_modules/typescript");

class Element {
  constructor() {
    this.children = [];
    this.dataset = {};
  }
  setAttribute() {}
  replaceChildren(...children) { this.children = []; this.append(...children); }
  append(...children) {
    for (const child of children) {
      if (typeof child === "string") continue;
      child.parentNode = this;
      this.children.push(child);
    }
  }
  all() { return [this, ...this.children.flatMap(c => c.all())]; }
  text() { return this.all().map(c => c.textContent).join(" "); }
}

function loadPanel() {
  const file = path.resolve(__dirname, "../devtools/original-git-web-host-20261010/frontend/src/life-panel.ts");
  const source = ts.transpileModule(fs.readFileSync(file, "utf8"), {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
  });
  const scope = { exports:{}, document:{createElement:()=>new Element()}, require:name=>assert.equal(name,"./life-panel.css") };
  vm.runInNewContext(source.outputText, scope);
  return scope.exports.lifePanel;
}

test("Qt life card, owner receipts, legacy actor and model waits", async () => {
  const lifePanel = loadPanel();
  for (const [reason, label] of Object.entries({
    model_connection_unavailable:"等候模型連線", model_catalog_unavailable:"等候模型清單",
    model_capability_unavailable:"等候模型能力確認",
  })) {
    const host = new Element();
    let visit;
    lifePanel(host, async (actor, action) => {
      assert.equal(action, "life");
      const state = {ok:true, actor, enabled:true, reason, current:{id:"future",state:"queued",due:123456789},
        config:{zone:"Asia/Taipei",start:"08:00",end:"23:00",bases:["09:00"],tokens:100,model:"mock"},
        usage:{tokens:5,activeMs:20,externalMs:0,recent:[{start:1,model:"mock",tokensPerSecond:12.5}]},
        models:[{id:"mock",selectable:true}], errors:[], history:[{id:"past",topic:"舊稿",updated:1,outcome:"saved"}]};
      if (actor === "kuro_01") {
        const empty={counts:{},latest:{},periods:0,through:2};
        state.comparison={yesterday:empty,week:empty,priorWeek:empty,
          today:{...empty,periods:1,counts:{thought:1},latest:{thought:"now"}}};
        state.lastSaved={id:"past",updated:1};
        state.lastActivity={id:"now",updated:2};
        state.history.unshift({id:"now",topic:"雨後",updated:2,outcome:"activity",
          experience:{purpose:"organize",status:"partial",actions:[{ok:true},{ok:false},{ok:false,outcome:"duplicate_stopped"}],sources:[]}});
        state.sharedLife=[{subject:"風鈴",status:"later",letters:[{actor,action:"ask",text:"喜歡什麼音色？",at:2}]}];
      }
      return state;
    }, (...args)=>visit=args);
    await new Promise(resolve=>setImmediate(resolve));
    assert.ok(host.text().includes(label));
    assert.ok(!host.text().includes(reason));
    assert.match(host.text(), /整理 · 部分未完成 · 工具成功 1\/2/);
    assert.match(host.text(), /攔截重複 1 次/);
    assert.match(host.text(), /舊稿 → 雨後/);
    assert.match(host.text(), /風鈴 · 延後/);
    host.all().find(c=>c.textContent?.startsWith("最近保存")).onclick();
    assert.deepEqual(visit, ["kuro_01","past"]);
    host.all().find(c=>c.textContent==="活動比較 · 今日 1 輪").onclick();
    assert.match(host.text(), /今日未完/);
    host.all().find(c=>c.textContent==="1").onclick();
    assert.deepEqual(visit, ["kuro_01","now"]);
    host.all().find(c=>c.textContent==="活動回執").onclick();
    assert.match(host.text(), /喜歡什麼音色？/);
    assert.match(host.text(), /12.5 tokens\/s/);
    host.all().find(c=>c.textContent?.endsWith("無稿活動")).onclick();
    assert.deepEqual(visit, ["kuro_01","now"]);
  }
});
