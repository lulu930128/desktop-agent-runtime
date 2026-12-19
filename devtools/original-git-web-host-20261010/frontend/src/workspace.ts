import type {OwnerTransport} from "./owner-bridge";
import {button, node, panels, modes, type Context} from "./workspace-panels";

export function matches(scope:any, row:any) {
  return !!scope?.history && scope.actor === row?.actor && scope.history === row?.history;
}

export function installWorkspace(t:OwnerTransport) {
  const bar = node("div","","ws-bar");
  const dialog = node("dialog","","ws-panel");
  const head = node("div","","ws-tabs");
  const body = node("div","","ws-body");
  const status = node("div","","ws-status");
  const notice = node("div","","ws-notice");
  for (const item of [status, notice]) item.setAttribute("role","status");
  dialog.setAttribute("aria-label","工作台");
  dialog.append(head,status,body);
  document.body.append(dialog);
  let sequence = 0, revision = 0, active = false, rerun = false;
  let snapshot:any, voice:any, settings:any, projects:any[] = [], seen = "", focus = "", busy = false;
  let warning = "", timer = 0, unread = new Set<string>();
  const key = (row:any) => JSON.stringify([row.actor,row.history]);
  const scope = () => JSON.stringify(t.identity);
  const report = (message:string) => {
    status.textContent = notice.textContent = message;
    clearTimeout(timer);
    if (message) timer = window.setTimeout(()=>{notice.textContent="";},8000);
  };
  async function call(op:string,args:any={},write=false) {
    const id = write ? crypto.randomUUID() : "";
    const result = await t.call("workspace",{op,args,...(id ? {id} : {})});
    if (!result?.ok) throw Error((result?.unknownResult ? "結果未確認，請先讀回 · "+id+" · " : "") + (result?.error||"無法連線"));
    return result.data;
  }
  const speak = (action:string,args:any={}) => call("voice",{
    actor:t.identity?.actor,device:"desktop",action,...args
  },!["status","lookup"].includes(action));

  async function select(actor:string, history?:string, create=false, project="") {
    if (actor !== t.identity?.actor) {
      const result = await t.call("focusAgent",{actor});
      if (!result.ok || t.identity?.actor !== actor) throw Error(result.error||"角色尚未就緒");
    }
    if (create || history && history !== t.identity.history) {
      const result = await t.call(create ? "createHistory" : "selectHistory",create ? {} : {historyUid:history});
      if (!result.ok || t.identity?.actor !== actor || !t.identity.history || history && t.identity.history !== history)
        throw Error(result.error||"對話選取未確認");
      const state = await t.call("getChatState");
      if (!state.ok || state.confUid !== actor || state.currentHistoryUid !== t.identity.history) throw Error("對話已變更");
      t.notify("onChatState",state);
      if(create && project) {
        try {
          await call("projectUpdate",{action:"bind",actor,history:t.identity.history,project},true);
        } catch(e) {
          report("已建立對話，工程綁定未確認 · "+(e as Error).message);
          refresh(true);
          return;
        }
      }
    }
    dialog.close();
    refresh(true);
  }

  async function run(fn:()=>Promise<any>, result="") {
    try { await fn(); report(result); refresh(true); }
    catch (e) { report(String((e as Error).message)); }
  }
  async function open(name:string) {
    const expected=scope(), current=++sequence;
    if (!dialog.open) dialog.showModal();
    body.replaceChildren(node("p","讀取中…"));
    body.scrollTop=0;
    status.textContent="";
    for (const b of head.querySelectorAll("button")) b.setAttribute("aria-pressed",String(b.textContent===name));
    const valid = () => dialog.open && current===sequence && scope()===expected;
    const root=node("section");
    const context:Context={root, ...t.identity, call, speak, select, open, snapshot,
      tell:message=>{ if(valid()) report(message); },
      save:async (fn,message="已更新")=>{
        if (!valid()) return;
        try {
          await fn();
          if(valid()) { await open(name); report(message); }
          refresh(true);
        } catch(e) { report((e as Error).message); }
      }};
    try {
      await panels[name](context);
      if(valid()) body.replaceChildren(root);
    } catch(e) {
      if(valid()) body.replaceChildren(node("p","讀取失敗 · "+(e as Error).message),button("重新讀取",()=>open(name)));
    }
  }
  for (const name of Object.keys(panels)) head.append(button(name,()=>open(name)));
  const close = button("關閉",()=>dialog.close());
  head.append(close);

  const projectButton = button("工程",()=>open("工程"));
  const summary = button("設定",()=>open("設定"));
  const pin = button("固定",()=>run(()=>voice?.pinned ? speak("unpin") :
    speak("pin",{history:t.identity.history,project:snapshot?.project||""})));
  const mode = button("語音",()=>open("語音"));
  const stop = button("停止朗讀",()=>run(()=>speak("stop",voice?.active?.speech_request_id ?
    {request:voice.active.speech_request_id} : {}),"已要求停止朗讀"));
  const tasks = button("通知",()=>open("通知"));
  const tools = button("MCP",()=>open("工具"));
  const progress = node("span","","ws-progress");
  const halt = button("停止工作",()=>run(async()=>{
    const receipt = pending();
    if (receipt && matches(t.identity, receipt)) await call("stop",{actor:receipt.actor,request:receipt.request},true);
  },"已要求停止工作"));
  const pending = () => snapshot?.receipts?.find((r:any)=>r.state==="pending" && matches(t.identity,r));
  bar.append(projectButton,summary,mode,pin,stop,tasks,tools,progress,halt,notice);
  function render() {
    const header=document.querySelector(".chat-header");
    if (header && !header.contains(bar)) header.append(bar);
    const id=snapshot?.project, project=projects.find(p=>p.id===id);
    const label=(el:HTMLElement,text:string)=>{if(el.textContent!==text)el.textContent=text;};
    label(projectButton,(project?.name||id||(snapshot ? "普通對話" : "工程"))+" ▾");
    label(summary,[settings?.effective?.model,settings?.effective?.thinking].filter(Boolean).join(" · ")||"設定");
    summary.title=warning||"生效設定與來源";
    label(mode,voice ? ["語音",modes[voice.mode],voice.active?.actor,voice.active?.status].filter(Boolean).join(" · ") : "語音");
    label(pin,voice?.pinned ? "解除固定 · "+voice.pinned.actor : "固定焦點");
    pin.disabled=!voice || !voice.pinned && !t.identity?.history;
    pin.title=voice?.focus ? "語音焦點 · "+voice.focus.actor+" / "+voice.focus.history : "跟隨目前對話";
    const count=voice?.notifications?.length||0;
    label(tasks,"通知"+(count ? " "+count : ""));
    tasks.classList.toggle("ws-unread",!!count);
    projectButton.classList.toggle("ws-unread",!!unread.size);
    projectButton.title=unread.size ? unread.size+" 筆其他對話有變更" : "搜尋對話與管理工程";
    const receipt=pending();
    halt.hidden=!receipt;
    label(progress,receipt ? String(receipt.progress||"工作進行中") : warning);
    progress.title=progress.textContent;
  }
  new MutationObserver(render).observe(document.querySelector("[data-view-root]")!,{childList:true});
  let scheduled=0;
  function refresh(full=false) {
    if(full) revision++;
    if(active) { rerun=true; return; }
    clearTimeout(scheduled);
    scheduled=window.setTimeout(sync,100);
  }
  let loaded=-1;
  async function sync() {
    const current=t.identity;
    if(!current?.actor || !current.client || active) return;
    active=true;
    const {actor,history}=current, expected=scope(), version=revision;
    const full=loaded!==version;
    try {
      const results=await Promise.allSettled([
        speak("status"),
        history && (full || pending() || t.workspaceRequest) ? call("get",{actor,history}) : snapshot,
        call("settings",{actor,...(history?{history}:{})}),
        full ? call("projects") : {projects}
      ]);
      if(expected!==scope()) return;
      const value=(i:number)=>results[i].status==="fulfilled" ? (results[i] as PromiseFulfilledResult<any>).value : null;
      voice=value(0); settings=value(2);
      if (value(3)) projects=value(3).projects||[];
      const data=value(1);
      warning=results.some(r=>r.status==="rejected") ? "同步未確認" : "";
      if(!warning) loaded=version;
      if(matches(current,data)) {
        snapshot={...data,projectRevision:projects.find(p=>p.id===data.project)?.revision};
        unread.delete(key(current));
        const receipt=pending();
        const latest=data.receipts?.[0];
        if(receipt) t.workspaceRequest=receipt.request;
        else if(t.workspaceRequest && data.receipts?.some((r:any)=>r.request===t.workspaceRequest))
          t.workspaceRequest="";
        if(latest?.error) warning="工作未完成 · "+latest.error;
        const timeline=[...(data.timeline||[])];
        if(receipt?.source==="web" && receipt.text &&
            !timeline.some(row=>row.request===receipt.request && row.role==="ai"))
          timeline.push({role:"ai",content:receipt.text});
        const next=JSON.stringify(timeline);
        if (!busy && next!==seen && timeline.length) {
          seen=next;
          t.notify("onWorkspaceHistory",{...data,timeline});
        }
      }
      render();
      const point=JSON.stringify([current.client,actor,history,snapshot?.project||""]);
      if (voice && history && matches(current,data) && focus!==point) {
        focus=point;
        await speak("focus",{history,project:snapshot?.project||""});
      }
    } catch(e) { if(expected===scope()) report((e as Error).message); }
    finally { active=false; if(rerun) { rerun=false; refresh(); } }
  }
  t.on("onIdentityChange",()=>{
    revision++; snapshot=settings=undefined; seen=""; busy=false;
    if(dialog.open) dialog.close();
    render(); refresh();
  });
  t.on("onWorkspaceChange",event=>{
    if(event.error && matches(t.identity,event)) report("工作未確認 · "+event.error);
    if(event.history && !matches(t.identity,event)) unread.add(key(event));
    if(matches(t.identity,event) || event.device) refresh(true);
    else refresh();
    render();
  });
  t.on("onWorkspaceSubmitted",()=>refresh(true));
  t.on("onChatState",state=>{
    const was=busy;
    busy=["thinking","processing","speaking","loading"].includes(state.aiState);
    if(was!==busy) { seen=""; refresh(true); }
  });
  t.on("onHistoryReadState",state=>{ if(state.state==="ready"){seen="";refresh(true);} });
  t.on("onReadAloud",message_id=>run(()=>speak("play",{message_id,history:t.identity.history}),"已要求單次朗讀"));
  window.setInterval(()=>{ if(pending()) refresh(); },900);
  window.setInterval(()=>{ if(!pending() && (!document.hidden || voice?.active)) refresh(); },4000);
  document.addEventListener("visibilitychange",()=>{ if(!document.hidden) refresh(true); });
  render(); refresh(true);
}
