const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("../pet-electron/node_modules/typescript");

const file = path.resolve(__dirname, "../devtools/original-git-web-host-20261010/frontend/src/life-panel.ts");
const scope = { exports:{}, require:name=>assert.equal(name,"./life-panel.css") };
vm.runInNewContext(ts.transpileModule(fs.readFileSync(file, "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText, scope);

test("Qt separates an announced purpose from tool evidence", () => {
  const describe = scope.exports.activityText;
  const activity = {purpose:"create",status:"confirmed",actions:[{tool:"patch_text_file",ok:true}],
    categories:["edit","calculation"],sources:[]};
  assert.match(describe(activity), /意向 · 創作 · 有行動回執 · 紀錄 · 改檔、計算/);
  assert.doesNotMatch(describe(activity), /查研|保存/);
  const replay = describe({...activity,status:"replayed",actions:[{ok:true,replay:true}],categories:["replay"]});
  assert.match(replay, /僅沿用舊回執/);
  assert.doesNotMatch(replay, /工具成功/);
});

test("Qt distinguishes wait intent, active plan, and queued slot", () => {
  const at = hour => Date.parse("2026-12-17T"+hour+":00:00+08:00");
  const plan = {title:"日落",wake:true,version:1,at:at(18)};
  const snapshot = {plans:{sun:plan},enabled:true,reason:"base",config:{zone:"Asia/Taipei"},
    current:{state:"queued",due:at(14)}};
  const view = () => scope.exports.waitText(snapshot,{decision:{intent:"wait_event",event:"sun",eventAt:at(18)}});
  assert.match(view(), /等待意向「日落」.*18:00.*下次排程.*14:00.*基礎時間/);
  plan.at=at(12);
  snapshot.reason="event";
  snapshot.current.due=at(12);
  assert.match(view(), /18:00.*已改期.*12:00.*行事曆回訪/);
  plan.cancelled=true;
  snapshot.reason="base";
  snapshot.current.due=at(14);
  assert.match(view(), /18:00.*已取消.*14:00/);
});
