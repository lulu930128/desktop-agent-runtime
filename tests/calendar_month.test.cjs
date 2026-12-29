const {test}=require("node:test");
const assert=require("node:assert/strict");
const ts=require("../pet-electron/node_modules/typescript");
const src=require("node:fs").readFileSync(require("node:path").join(__dirname,
  "../devtools/original-git-web-host-20261010/frontend/src/calendar-month.ts"),"utf8");
const api={};
new Function("exports",ts.transpileModule(src,{compilerOptions:{
  target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText)(api);
const query={...api.grid("2026-12-09"),timezone:"Asia/Taipei"};
test("reviewed panel patch and Qt bridge continue notifications with original revisions",async()=>{
  const path=require("node:path"), fs=require("node:fs");
  const root=path.resolve(__dirname,"../devtools/original-git-web-host-20261010/frontend");
  const panel=require(path.join(root,"work-panel-history.cjs")).loadPanel(path.join(root,"src/work-panel/schedule.ts"));
  assert.match(panel,/載入較早提醒/);
  assert.match(panel,/noticePages:this.noticePages/);
  const bridge={};
  new Function("exports",ts.transpileModule(fs.readFileSync(path.join(root,"src/owner-bridge.ts"),"utf8"),{
    compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText)(bridge);
  for(const id of ["0","100"]){
    const calls=[];
    const owner=bridge.makeOwnerBridge({on(){},notify(){},async call(method,{action,payload}){
      calls.push(payload);
      if(action!=="notifications")return {ok:true};
      const more=payload.cursor==="continuation";
      return {ok:true,consumerWriteContract:"kuro.core.notification-command.v1",
        items:Array.from({length:more?1:100},(_,n)=>({id:String(more?100:n),revision:"rev"+(more?100:n)})),
        hasMore:!more,nextCursor:more?null:"continuation"};
    }});
    const result=await owner.schedule("notifications",{noticePages:2});
    assert.deepEqual(calls,[{},{cursor:"continuation"}]);
    assert.equal(result.items.length,101);
    await owner.schedule("notification-action",{action:"dismiss",id});
    assert.equal(calls[2].expectedRevision,"rev"+id);
  }
});
function page(offset,total,version="one",instanceId="core"){
  const items=Array.from({length:Math.min(100,total-offset)},(_,i)=>version+":"+(offset+i));
  const nextOffset=offset+items.length;
  return {ok:true,version,instanceId,items,total,nextOffset,hasMore:nextOffset<total,coverage:"complete",
    startDate:query.start,endDateExclusive:query.end,timezone:query.timezone};
}
test("full Sunday grids including adjacent days and leap February",()=>{
  assert.deepEqual(api.grid("2026-12-31"),{start:"2026-11-29",end:"2027-01-03"});
  assert.deepEqual(api.grid("2027-01-01"),{start:"2026-12-27",end:"2027-02-07"});
  assert.deepEqual(api.grid("2024-02-29"),{start:"2024-01-28",end:"2024-03-03"});
  assert.equal(api.grid("2026-02-01").end,"2026-03-08");
});
test("no month total ceiling; every page is requested",async()=>{
  const offsets=[];
  const r=await api.readMonth(query,async o=>{offsets.push(o);return page(o,612)},()=>true);
  assert.deepEqual(offsets,[0,100,200,300,400,500,600]);
  assert.equal(r.items.length,612);assert.equal(r.items.at(-1),"one:611");
});
test("version or owner changes discard the entire earlier snapshot",async()=>{
  for(const key of ["version","instanceId"]){
    const offsets=[];
    const r=await api.readMonth(query,async o=>{
      offsets.push(o);return {...page(o,101),[key]:offsets.length===1?"old":"new",items:page(o,101,offsets.length===1?"old":"new").items};
    },()=>true);
    assert.deepEqual(offsets,[0,100,0,100]);assert.ok(r.items.every(v=>v.startsWith("new:")));
  }
});
test("late query, wrong month, stalled cursor, missing rows and churn cannot look complete",async()=>{
  assert.equal((await api.readMonth(query,async()=>page(0,1),()=>false)).ok,false);
  for(const read of [
    async()=>({...page(0,1),startDate:"2027-01-01"}),
    async()=>({...page(0,101),nextOffset:0}),
    async()=>({...page(0,1),total:2}),
    async o=>o?{ok:false}:page(0,101),
    async o=>page(o,101,String(o))
  ]){
    const r=await api.readMonth(query,read,()=>true);
    assert.ok(r.pageIssue);assert.equal(r.coverage,"incomplete");
  }
});
test("moved identity, equal titles, exclusive midnight and civil all-day dates",()=>{
  const event=(id,start,end,allDay=false)=>({id,occurrenceDate:"2026-11-01",item:{title:"same",kind:"event",start,end,allDay}});
  const rows=api.partition([
    event("a","2026-12-10T15:00:00Z","2026-12-10T16:00:00Z"),
    event("b","2026-12-10T15:00:00Z","2026-12-10T16:00:01Z"),
    event("c","2026-12-31","2027-01-03",true),
    {id:"d",item:{kind:"deadline",due:"2026-12-10",allDay:true}},
    {id:"e",item:{kind:"deadline",due:"2026-12-10T16:10:00Z"}},
    {id:"old",item:{kind:"deadline",due:"2024-01-01T00:00:00Z"}}
  ],query.timezone,query.start,query.end);
  const byId=Object.fromEntries(rows.slots.map(s=>[s.entry.id,s]));
  assert.equal(byId.a.first,"2026-12-10");assert.equal(byId.a.last,"2026-12-10");
  assert.equal(byId.a.time,"23:00");assert.equal(byId.b.last,"2026-12-11");
  assert.equal(byId.c.last,"2027-01-02");assert.equal(byId.e.first,"2026-12-11");
  assert.deepEqual(rows.tasks.map(e=>e.id),["d"]);assert.deepEqual(rows.outside.map(e=>e.id),["old"]);
});
test("compact times use view zone, preserve calendar boundaries and exclusive all-day end",()=>{
  const show=(item,day="2026-12-09")=>api.displayTime(item,"Asia/Taipei",day);
  assert.equal(show({start:"2026-12-09T05:00:00Z",end:"2026-12-09T06:00:00Z"}),"13:00–14:00");
  assert.equal(show({start:"2026-12-09T15:30:00Z",end:"2026-12-09T16:00:00Z"}),"2026-12-09 23:30 至 2026-12-10 00:00");
  assert.equal(show({allDay:true,start:"2026-12-09",end:"2026-12-10"}),"全天");
  assert.equal(show({allDay:true,start:"2026-12-31",end:"2027-01-03"}),"2026-12-31 至 2027-01-02 · 全天");
});
