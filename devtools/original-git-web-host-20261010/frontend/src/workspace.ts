import type {OwnerTransport} from "./owner-bridge";
import {button, node, panels, modes, type Context} from "./workspace-panels";

export function matches(scope:any, row:any) {
  return !!scope?.history && scope.actor === row?.actor && scope.history === row?.history;
}

// A revision names one owner generation. Position, not timestamp or text, orders
// its rows. An append can race an older-page read and keeps the old anchor.
function mergePage(previous:any, data:any) {
  if (data.mode==="replace") return data;
  if (!matches(previous,data) || !previous.revision) throw Error("缺少對話起始頁");
  if (data.mode==="unchanged" && data.revision===previous.revision) return previous;
  const prepend=data.mode==="prepend" && data.revision===previous.revision;
  if (!prepend && data.mode!=="append") throw Error("對話版本已變更");
  const before=prepend ? data.before : previous.before;
  const timeline=prepend ? [...data.timeline,...previous.timeline] : [...previous.timeline,...data.timeline];
  if (timeline.length+(before||1)-1!==data.total) throw Error("對話頁面不連續");
  const [newer,older]=prepend ? [previous.receipts,data.receipts] : [data.receipts,previous.receipts];
  const incoming=new Set(newer.map((r:any)=>r.request));
  const receipts=[...newer,...older.filter((r:any)=>!incoming.has(r.request))];
  return {...data,before,timeline,receipts};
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
  let snapshot:any, voice:any, settings:any, projects:any[] = [], busy = false;
  let olderRequested=false, repaint=false, readiness="", focusing=false, settling="";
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
  const older = button("載入較早訊息",()=>{
    if (!snapshot?.before || busy || olderRequested) return;
    olderRequested=true;
    render(); refresh();
  },"ws-older");
  const halt = button("停止工作",()=>run(async()=>{
    const receipt = pending();
    if (receipt && matches(t.identity, receipt)) await call("stop",{actor:receipt.actor,request:receipt.request},true);
  },"已要求停止工作"));
  const pending = () => snapshot?.receipts?.find((r:any)=>r.state==="pending" && matches(t.identity,r));
  bar.append(projectButton,summary,mode,pin,stop,tasks,tools,older,progress,halt,notice);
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
    pin.title=focusing ? "正在確認語音焦點" :
      voice?.focus ? "語音焦點 · "+voice.focus.actor+" / "+voice.focus.history : "跟隨目前對話";
    older.hidden=!snapshot?.before;
    older.disabled=olderRequested || busy;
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
  let loaded=-1, statusAt=0;
  async function readPage(current:any,expected:string,anchor:number,fresh=false) {
    const {actor,history}=current;
    const cursor=!fresh && snapshot?.revision;
    for(let page=60;;page=Math.max(1,Math.floor(page/2))) {
      try {
        return await call("get",{actor,history,page,...(cursor?{revision:cursor}:{}),...(anchor?{before:anchor}:{})});
      } catch(e) {
        if ((e as Error).message!=="WORKSPACE_RESPONSE_TOO_LARGE" || page===1 || scope()!==expected) throw e;
      }
    }
  }
  async function readHistory(current:any,expected:string,request:string,anchor:number,full:boolean) {
    if (!current.history) return;
    if (!full && !anchor && request && snapshot) {
      let receipt;
      try {
        receipt=await call("receipt",{actor:current.actor,history:current.history,request});
      } catch(e) {
        if(scope()!==expected || (e as Error).message!=="UNKNOWN") throw e;
        // The cached pending state may itself be stale after reconnect.
        const page=await readPage(current,expected,null,true);
        if(scope()===expected && t.workspaceRequest===request && !busy &&
           !page.receipts.some((r:any)=>r.request===request)) {
          t.workspaceRequest="";
          report("找不到這次送出的回執，請先核對對話。未重新送出。");
        }
        return page;
      }
      if (scope()!==expected || !matches(current,receipt) || receipt.request!==request) return;
      if (receipt.state==="pending") return {progressOnly:receipt};
      // A terminal receipt is sufficient to release the sender even if the
      // transcript is briefly unavailable. Never resend the original turn.
      if (request===t.workspaceRequest) {
        settling=request;
        t.workspaceRequest="";
        snapshot.receipts=snapshot.receipts.map((r:any)=>r.request===request ? {...r,...receipt} : r);
        repaint=true;
      }
    } else if (!full && !anchor && !request && !settling) return;
    const page=await readPage(current,expected,anchor);
    if(scope()===expected && settling && page.mode==="unchanged")
      return readPage(current,expected,null,true);
    return page;
  }
  async function sync() {
    const current=t.identity;
    if(!current?.actor || !current.client || active) return;
    active=true;
    const {actor,history}=current, expected=scope(), version=revision;
    const full=loaded!==version, anchor=olderRequested ? snapshot?.before : null;
    const request=t.workspaceRequest;
    const polling=request && !full && !anchor && Date.now()<statusAt;
    try {
      const results=await Promise.allSettled([
        polling ? voice : speak("status"),
        readHistory(current,expected,request,anchor,full),
        polling ? settings : call("settings",{actor,...(history?{history}:{})}),
        full ? call("projects") : {projects}
      ]);
      if(expected!==scope()) return;
      const value=(i:number)=>results[i].status==="fulfilled" ? (results[i] as PromiseFulfilledResult<any>).value : null;
      voice=value(0); settings=value(2);
      if(!polling) statusAt=Date.now()+4000;
      if (value(3)) projects=value(3).projects||[];
      const data=value(1);
      warning=results.some(r=>r.status==="rejected") ? "同步未確認" : "";
      if(anchor) olderRequested=false;
      if(results[1].status==="rejected") {
        loaded=-1;
        warning="對話同步未確認 · "+results[1].reason.message;
      } else loaded=version;
      if(data?.progressOnly && request===t.workspaceRequest) {
        const receipt=data.progressOnly;
        const prior=snapshot.receipts.find((r:any)=>r.request===receipt.request);
        repaint ||= receipt.source==="web" && receipt.text!==prior?.text;
        snapshot.receipts=[{...prior,...receipt},...snapshot.receipts.filter((r:any)=>r.request!==receipt.request)];
      } else if(matches(current,data)) {
        const next=mergePage(snapshot,data);
        repaint ||= next!==snapshot;
        snapshot={...next,projectRevision:projects.find(p=>p.id===data.project)?.revision};
        if(anchor && data.mode==="append" && snapshot.before) { olderRequested=true; rerun=true; }
        unread.delete(key(current));
        if(settling && data.mode!=="unchanged" && data.mode!=="prepend") settling="";
        const receipt=pending();
        if(!t.workspaceRequest || t.workspaceRequest===request) {
          if(receipt || !request || snapshot.receipts.some((r:any)=>r.request===request))
            t.workspaceRequest=receipt?.request || "";
        }
      }
      if(matches(current,snapshot)) {
        const latest=snapshot.receipts?.[0];
        if(latest?.error) warning="工作未完成 · "+latest.error;
      }
      if(!busy && repaint && matches(current,snapshot)) {
        const receipt=pending();
        const timeline=[...snapshot.timeline];
        if(receipt?.source==="web" && receipt.text &&
            !timeline.some(row=>row.request===receipt.request && row.role==="ai"))
          timeline.push({role:"ai",content:receipt.text});
        repaint=false;
        t.notify("onWorkspaceHistory",{...snapshot,timeline});
      }
      render();
      const project=snapshot?.project||"";
      const confirmed=(v:any)=>matches(current,v?.current) && (v.current.project||"")===project;
      if (!polling && voice && history && matches(current,snapshot) && !confirmed(voice)) {
        focusing=true; render();
        try {
          let result;
          try { result=await speak("focus",{history,project}); }
          catch(e) {
            if (scope()!==expected) return;
            result=await speak("status");
          }
          if (scope()!==expected) return;
          voice=result;
          if(!confirmed(result)) report("語音焦點未確認，將依目前對話重新核對");
        } finally {
          focusing=false;
          if (scope()===expected) render();
        }
      }
    } catch(e) { if(expected===scope()) report((e as Error).message); }
    finally { active=false; if(rerun) { rerun=false; refresh(); } }
  }
  t.on("onIdentityChange",()=>{
    revision++; snapshot=settings=voice=undefined; busy=olderRequested=focusing=repaint=false; readiness=settling="";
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
  t.on("onWorkspaceSubmitted",request=>{ t.workspaceRequest=request; refresh(true); });
  t.on("onChatState",state=>{
    const was=busy;
    busy=["thinking","processing","speaking","loading"].includes(state.aiState);
    const ready=JSON.stringify([state.wsConnected,state.historyReady]);
    if(was!==busy || ready!==readiness) { readiness=ready; repaint=true; refresh(true); }
  });
  t.on("onHistoryReadState",state=>{ if(state.state==="ready"){repaint=true;refresh(true);} });
  t.on("onReadAloud",message_id=>run(()=>speak("play",{message_id,history:t.identity.history}),"已要求單次朗讀"));
  window.setInterval(()=>{ if(t.workspaceRequest || pending() || settling) refresh(); },900);
  window.setInterval(()=>{ if(!t.workspaceRequest && !pending() && (!document.hidden || voice?.active)) refresh(); },4000);
  document.addEventListener("visibilitychange",()=>{ if(!document.hidden) refresh(true); });
  render(); refresh(true);
}
