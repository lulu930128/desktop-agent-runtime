export interface Context {
  root:HTMLElement; actor:string; history:string; snapshot:any;
  call(op:string,args?:any,write?:boolean):Promise<any>;
  speak(action:string,args?:any):Promise<any>;
  select(actor:string, history?:string,create?:boolean,project?:string):Promise<void>;
  open(name:string):Promise<void>;
  save(fn:()=>Promise<any>,message?:string):Promise<void>;
  tell(text:string):void;
}

export const modes={daily:"日常",focus:"專注",study:"學習",game:"遊戲",dnd:"勿擾",remote:"遠端"};
const readings={full:"完整朗讀",summary:"摘要朗讀",notify:"僅通知",mute:"靜音"};
const state=(v:any)=>v==null||v===""?"未知":v===true?"是":v===false?"否":String(v);
const lines=(v:string)=>v.split("\n").map(s=>s.trim()).filter(Boolean);
export function node<K extends keyof HTMLElementTagNameMap>(tag:K,text="",cls="") {
  const el=document.createElement(tag);
  el.textContent=text;
  if(cls) el.className=cls;
  return el;
}
export function button(text:string,fn:()=>any,cls="") {
  const el=node("button",text,cls);
  el.type="button";
  el.onclick=async()=>{
    el.disabled=true;
    try {await fn();}
    catch(e) {
      const target=document.querySelector(".ws-status");
      if(target) target.textContent=(e as Error).message;
    } finally {el.disabled=false;}
  };
  return el;
}
function group(...items:HTMLElement[]) {
  const div=node("div","","ws-row"); div.append(...items); return div;
}
function field(root:HTMLElement,name:string,value="",multi=false) {
  const wrap=node("label",name,multi?"ws-wide":"");
  const input=multi?node("textarea"):node("input");
  input.value=value||"";
  wrap.append(input);root.append(wrap);return input;
}
function choice(root:HTMLElement,label:string,options:Record<string,string>,value:string) {
  const wrap=node("label",label),select=node("select");
  for(const [k,v] of Object.entries(options)) select.add(new Option(v,k,false,k===value));
  wrap.append(select); root.append(wrap);return select;
}
function details(root:HTMLElement,title:string,value:any) {
  const fold=node("details");
  fold.append(node("summary",title),node("pre",JSON.stringify(value,null,2)??"未知"));
  root.append(fold);return fold;
}
function record(root:HTMLElement,title:string,subtitle:string) {
  const row=node("div","","ws-record");
  row.append(node("strong",title),node("small",subtitle));
  root.append(row);return row;
}
const location=(c:Context)=>({actor:c.actor,...(c.history?{history:c.history}:{})});
const projectOf=(c:Context)=>c.snapshot?.project||"";

async function projects(c:Context) {
  const {root,actor,history}=c;
  const [catalog,roster]=await Promise.all([c.call("projects"),c.call("roles")]);
  let selected=projectOf(c);
  const roles=Object.fromEntries(roster.roles.map((r:any)=>[r.id,r.name||r.id]));
  const folders=Object.fromEntries(catalog.projects.map((p:any)=>[p.id,[p.icon,p.name].filter(Boolean).join(" ")]));
  const top=node("div","","ws-grid");
  root.append(node("h2","工程與對話"),top);
  const folder=choice(top,"工程資料夾",{"*":"全部工程","":"普通對話",...folders},selected||"*");
  const who=choice(top,"角色",roles,actor);
  const actions=group(), editor=node("div"), search=field(root,"搜尋對話"), list=node("div");
  root.insertBefore(actions,search.parentElement);
  root.insertBefore(editor,search.parentElement);
  root.append(list);
  const legacy=(catalog.folders||[]).filter((f:any)=>f.actor===actor && f.histories?.length);
  if(legacy.length) {
    const fold=node("details");
    fold.append(node("summary","升級舊分類 · "+actor));
    for(const f of legacy) {
      const row=record(fold,f.name,f.histories.length+" 段對話 · 原分類與歷史保留，之後使用新工程指令。");
      row.append(button("升級為工程",()=>{
        row.append(button("確認整個分類升級",()=>c.save(()=>c.call("projectUpdate",
          {action:"upgrade",actor,folderId:f.id,revision:f.revision},true))));
      }));
    }
    root.append(fold);
  }
  let read=0;
  async function load() {
    const id=++read;
    const result=await c.call("history",{actor:who.value,...(search.value?{q:search.value}:{}),
      ...(folder.value==="*" ? {} : {project:folder.value})});
    if(id!==read) return;
    list.replaceChildren();
    for(const row of result.histories) {
      const label=[folders[row.project]||row.project||"普通對話",row.at,row.state].filter(Boolean).join(" · ");
      const entry=button(row.title||"新對話",()=>c.select(who.value,row.id),"ws-link");
      entry.append(node("small",label)); list.append(entry);
    }
    if(!list.childElementCount) list.append(node("p","尚無符合的對話。"));
  }
  function edit(p:any={}) {
    editor.replaceChildren(node("h3",p.id?"編輯工程 · 版本 "+p.revision:"建立工程"));
    const grid=node("div","","ws-grid");
    editor.append(grid);
    const name=field(grid,"名稱",p.name), icon=field(grid,"圖示",p.icon);
    const role=choice(grid,"預設角色",{"":"跟隨選取",...roles},p.actor||"");
    const path=field(grid,"本機路徑（選填）",p.path);
    const model=field(grid,"模型",p.model), thinking=field(grid,"推理強度",p.thinking);
    const instructions=field(grid,"核心指令",p.instructions,true);
    const style=field(grid,"回答風格",p.style),memory=choice(grid,"記憶範圍",{
      "":"預設",inherit:"繼承",personal:"個人",role:"角色",project:"工程",conversation:"對話",none:"不使用"
    },p.memory||"");
    const tools=field(grid,"工具偏好 · 每行填服務 ID 或 service::tool",(p.tools||[]).join("\n"),true);
    const refs=field(grid,"參考資料 · 每行一筆，請保留來源",(p.references||[]).join("\n"),true);
    editor.append(group(button("儲存工程",()=>c.save(async()=>{
      if(!name.value.trim()) throw Error("請填寫工程名稱");
      const patch={name:name.value.trim(),icon:icon.value,actor:role.value,path:path.value,
        model:model.value,thinking:thinking.value,instructions:instructions.value,style:style.value,
        memory:memory.value,tools:lines(tools.value),references:lines(refs.value)};
      await c.call("projectUpdate",p.id ? {action:"update",project:p.id,revision:p.revision,patch} : {action:"create",patch},true);
    },"已儲存，下輪生效"),"ws-primary"),button("取消",()=>editor.replaceChildren())));
  }
  function controls(){
    selected=folder.value==="*"?"":folder.value;
    const current=catalog.projects.find((p:any)=>p.id===selected);
    editor.replaceChildren();
    actions.replaceChildren(button("新增對話",async()=>{
      const target=who.value;
      const project=selected;
      await c.select(target,undefined,true,project);
    },"ws-primary"),button("建立工程",()=>edit()));
    if(current) actions.append(button("編輯工程",()=>edit(current)));
    if(history && folder.value!=="*" && selected!==projectOf(c)) {
      actions.append(button("移入目前對話",()=>{
        const project=selected;
        editor.replaceChildren(node("p","移動後，這段對話從下一輪起將使用「"+(folders[project]||"普通對話")+"」的指令與設定。"),
          button("確認移動",()=>c.save(()=>c.call("projectUpdate",{action:"bind",actor,history,project},true))));
      }));
    }
  }
  let timer=0;
  const reload=()=>{list.replaceChildren();read++;clearTimeout(timer);timer=window.setTimeout(()=>load().catch(e=>c.tell(e.message)),220);};
  search.oninput=reload;who.onchange=reload;
  folder.onchange=()=>{
    const p=catalog.projects.find((p:any)=>p.id===folder.value);
    if(p?.actor && roles[p.actor]) who.value=p.actor;
    controls();reload();
  };
  controls();await load();
}

async function voice(c:Context) {
  const {root,actor,history,speak}=c, v=await speak("status");
  const project=projectOf(c);
  root.append(node("h2","桌寵語音"),node("p",v.pinned?"已固定 · "+v.pinned.actor+" / "+v.pinned.history:
    "跟隨本機對話 · "+(v.focus?.actor||"尚未選取")));
  const grid=node("div","","ws-grid");root.append(grid);
  const mode=choice(grid,"裝置模式",modes,v.mode);
  const remote=choice(grid,"Web 對話在本機自動朗讀",{"off":"關閉","on":"允許"},v.remote?"on":"off");
  const background=choice(grid,"背景合併提醒",{on:"開啟",off:"關閉"},v.background_enabled?"on":"off");
  const save=button("儲存裝置設定",()=>c.save(()=>speak("settings",{
    mode:mode.value,remote:remote.value==="on",background_enabled:background.value==="on"
  })),"ws-primary");
  grid.append(save);
  if(v.settings_unavailable)root.append(node("p","裝置設定讀取失敗，無法確認已保存。"));
  for(const [label,scope] of [["工程",{project}],["目前對話",{actor,history}]] as const) {
    if(label==="工程"?!project:!history) continue;
    const policy=v.policies?.find((p:any)=>Object.entries(scope).every(([k,val])=>p[k]===val));
    root.append(node("h3",label+(policy?" · 已覆寫":" · 繼承上層")));
    const box=node("div","","ws-grid");root.append(box);
    const fg=choice(box,"前景",{"":"繼承",...readings},policy?.foreground||"");
    const bg=choice(box,"背景",{"":"繼承",...readings},policy?.background||"");
    root.append(group(button("套用"+label+"政策",()=>c.save(async()=>{
      if(!fg.value && !bg.value) return speak("policy",{...scope,reset:true});
      if((policy?.foreground && !fg.value)||(policy?.background && !bg.value))
        throw Error("請先恢復繼承，再單獨設定要覆寫的項目。");
      return speak("policy",{...scope,...(fg.value?{foreground:fg.value}:{}),...(bg.value?{background:bg.value}:{})});
    })), button("恢復繼承",()=>c.save(()=>speak("policy",{...scope,reset:true})))));
  }
  root.append(node("h3","播放回執"));
  if(v.active) record(root,v.active.actor+" · "+v.active.status,v.active.reason||"");
  for(const r of [...(v.receipts||[])].reverse().slice(0,30))
    details(root,[r.actor,r.status,r.reason].filter(Boolean).join(" · "),r);
  if(!v.active && !v.receipts?.length) root.append(node("p","尚無回執。"));
}

async function settings(c:Context) {
  const {root,actor,history}=c, project=projectOf(c);
  const data=await c.call("settings",location(c));
  root.append(node("h2","生效設定"));
  const labels={global:"全域",role:"角色",project:"工程",conversation:"對話"};
  const fields={model:"模型",thinking:"推理強度",style:"回答風格"};
  for(const [key,label] of Object.entries(fields)){
    const source=data.sources?.[key];
    record(root,label+" · "+state(data.effective?.[key]),"來源 · "+(labels[source]||state(source)));
  }
  const scopes={global:labels.global,role:labels.role,...(project?{project:labels.project}:{}),...(history?{conversation:labels.conversation}:{})};
  const select=choice(root,"修改範圍",scopes,history?"conversation":"role");
  const form=node("div");root.append(form);
  function edit(){
    const scope=select.value;
    form.replaceChildren();
    const inputs=Object.entries(fields).map(([key,label])=>[key,field(form,label,data[scope]?.[key])] as const);
    form.append(button("儲存設定",()=>c.save(()=>{
      const patch=Object.fromEntries(inputs.map(([k,input])=>[k,input.value.trim()||null]));
      const revision=c.snapshot?.projectRevision;
      return c.call("settingsUpdate",{actor,scope,patch,...(scope==="project"?{project,revision}:{}),...(scope==="conversation"?{history}:{})},true);
    }),"ws-primary"),node("small","欄位留空會恢復繼承。"));
  }
  select.onchange=edit;edit();
  const device=data.device||{},actual=device.actual||{};
  root.append(node("h3","桌寵 · "+(device.online?state(device.state):"離線，尚未套用")));
  if(device.error)root.append(node("p",device.error));
  const look=actual.appearance;
  if(look)record(root,"此外觀僅適用於 "+look.agentId,
    "不透明度 "+state(look.opacity)+"% · 大小 "+(look.scale==null?"未知":look.scale+"%")+
    " · 置頂 "+state(look.alwaysOnTop)+" · 錨點 "+state(look.x)+", "+state(look.y));
  if(device.online && look?.agentId===actor && look.scope==="actor" && device.state!=="pending") {
    const grid=node("div","","ws-grid");
    root.append(grid);
    const labels={opacity:"不透明度 %",scale:"大小 %",x:"錨點 X",y:"錨點 Y"};
    const inputs=Object.entries(labels).map(([key,label])=>{
      const input=field(grid,label,look[key]==null?"":String(look[key])) as HTMLInputElement;
      input.type="number"; input.step="any"; return {key,input,before:input.value};
    });
    const top=choice(grid,"視窗置頂",{"":"保持現況",on:"開啟",off:"關閉"},"");
    grid.append(button("套用角色外觀",async()=>{
      const patch:any={action:"set-appearance"};
      for(const {key,input,before} of inputs) if(input.value!==before && input.value) patch[key]=Number(input.value);
      if(top.value) patch.alwaysOnTop=top.value==="on";
      if(Object.keys(patch).length===1) return c.tell("尚未變更外觀。");
      const result=await c.call("settingsUpdate",{actor,scope:"device",patch},true);
      c.tell("裝置請求 · "+state(result.device?.state)+"，請讀回實際值。");
    }));
  }
  root.append(button("重新讀取桌寵狀態",()=>c.open("設定")));
  details(root,"遠端操作與讀回 · 音量為桌面共用",device);
  details(root,"生效快照 · "+state(data.version),data.effective);
  details(root,"用量 · "+(data.usage?"已接入":"餘額、估算、Token 和速率限制未知"),data.usage);
}

async function tools(c:Context) {
  const {root,actor}=c;
  const data=await c.call("tools",{actor});
  root.append(node("h2","MCP 工具"),node("p","目前角色 · "+actor));
  for(const s of data.servers) {
    const row=record(root,s.id+" · "+state(s.version),"註冊 "+state(s.registered)+"　連線 "+state(s.connected)+
      "　探索 "+state(s.discovered)+"　可用 "+state(s.available));
    row.append(node("small","最近探索 · "+state(s.lastDiscovery)));
    if(s.error) row.append(node("p",s.error));
    const refresh=async(reconnect:boolean)=>{
      const next=await c.call("toolRefresh",{actor,server:s.id,reconnect},true);
      await c.open("工具");
      c.tell(next.confirmed===false ? "探索未確認，工具增減未知" :
        ["新增 "+(next.added||[]).join("、"),"移除 "+(next.removed||[]).join("、"),"變更 "+(next.changed||[]).join("、")].join("　"));
    };
    row.append(group(button("重新探索",()=>refresh(false)),button("重新連線",()=>refresh(true))));
    for(const tool of s.tools||[])details(row,tool.name+" · 可用 "+state(tool.available),tool);
  }
  if(!data.servers.length)root.append(node("p","尚無服務資料。"));
  root.append(node("h3","目前對話的執行紀錄"));
  for(const r of [...(c.snapshot?.receipts||[])].reverse())
    details(root,[r.source,r.state,r.request].join(" · "),r);
}

async function tasks(c:Context) {
  const {root}=c;
  const results=await Promise.allSettled([c.speak("status"),c.call("tasks")]);
  function item(parent:HTMLElement,r:any,mark=false){
    const row=record(parent,r.title||r.task||r.id,[r.actor,r.status||r.state,r.error].filter(Boolean).join(" · "));
    const actions=group();row.append(actions);
    if(r.actor && r.history)actions.append(button("回到對話",()=>c.select(r.actor,r.history)));
    if(mark) {
      const {actor,task,version}=r;
      if(actor && task && Number.isSafeInteger(version) && version>=0)
        actions.append(button("標為已讀",()=>c.save(()=>c.speak("read",{actor,task,version}))));
      else row.append(node("small","通知身分不完整，請重新讀取。"));
    }
    if(r.id) actions.append(button("任務詳情",async()=>{
      const next=await c.call("tasks",{job:r.id,...(r.actor===c.actor?{actor:r.actor}:{})});
      details(row,"結果與失敗原因",next.detail||r).open=true;
    }));
  }
  root.append(node("h2","背景通知"));
  if(results[0].status==="fulfilled"){
    const v=results[0].value;
    for(const r of v.notifications||[])item(root,r,true);
    if(!v.notifications?.length)root.append(node("p","沒有待看通知。"));
    for(const r of [...(v.summaries||[])].reverse()){
      const target=node("div");
      root.append(button(r.text||"查閱合併通知",async()=>{
        const result=await c.speak("lookup",{summary_id:r.summary_id});
        target.replaceChildren(node("small","通知當時的狀態"));
        for(const event of result.items)item(target,event);
      }),target);
    }
  } else root.append(node("p","通知讀取失敗 · "+results[0].reason.message));
  root.append(node("h3","任務紀錄"));
  if(results[1].status==="fulfilled"){
    for(const r of results[1].value.tasks||[])item(root,r);
    if(!results[1].value.tasks?.length)root.append(node("p","尚無任務。"));
  } else root.append(node("p","任務讀取失敗 · "+results[1].reason.message));
}

async function memories(c:Context) {
  c.root.append(node("h2","記憶歸屬"),node("p","僅顯示目前角色與對話可讀的資料。"));
  const result=await c.call("memories",{...location(c),...(projectOf(c)?{project:projectOf(c)}:{})});
  for(const r of result.memories) record(c.root,[r.scope,r.actor,r.project,r.history].filter(Boolean).join(" · "),r.text);
  if(!result.memories.length)c.root.append(node("p","查無可用記憶。"));
}

export const panels:Record<string,(c:Context)=>Promise<void>>={
  工程:projects,語音:voice,通知:tasks,工具:tools,設定:settings,記憶:memories
};
