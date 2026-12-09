// Google fields remain provider-shaped. Never round-trip the local Item editor.
type Fields = Record<string, any>;
type Call = (action:string, body?:Fields)=>Promise<Fields>;
const node = <K extends keyof HTMLElementTagNameMap>(tag:K, text="") => {
  const e=document.createElement(tag); e.textContent=text; return e;
};
function button(label:string, run:()=>void) {
  const b=node("button",label); b.type="button"; b.className="quiet-button"; b.onclick=run; return b;
}
function input(type:string,value="") {
  const i=node("input"); i.type=type; i.value=value; return i;
}
function field(title:string,control:HTMLElement) {
  const l=node("label"); l.className="schedule-field"; l.append(node("span",title),control); return l;
}
const labels:Record<string,string>={
  unconnected:"尚未連線，本機安排仍可使用", synced:"已同步", stale:"快取已過期", pending:"等待同步",
  waiting_for_browser:"請在瀏覽器完成授權", authorization_expired:"授權已失效，請重新連線",
  desktop_client_required:"請先放置桌面 OAuth 用戶端檔案", missing_scope:"缺少日曆授權，請重新連線",
  etag_conflict:"其他裝置已修改，請同步並重新開啟事件", rate_limited:"Google 暫時限制請求，請稍後同步",
  transport_or_response_unknown:"無法確認 Google 回應", calendar_access_lost:"已失去日曆存取權",
  cancelled:"已取消", applied:"已套用", accepted:"已受理，待讀回", unknown:"結果未確認，請查原收據",
  busy_or_unknown_result:"請先查上一筆未確認操作的收據，再繼續編輯",
  draft:"草稿，尚未送出",awaiting_connection:"連線後請開啟草稿並確認目的日曆",read_only_calendar:"這份日曆只能讀取，請選擇可寫日曆",
  retryable:"上次被拒且未套用，將以原操作重試",queued:"待送出，恢復連線後由 Kuro 接續",not_dispatched:"尚未派送",withdrawn:"已撤回",submitted:"已受理，請重新查看移轉進度",
  transferred:"已切換至 Google",rolled_back:"已恢復本機顯示",needs_review:"需要核對",waiting:"等待讀回",projecting:"等待投影",retain_local:"保留本機",eligible:"可移轉",
  infinite_end_gap:"無限系列的結束時間不存在，保留本機",infinite_duration_change:"無限系列跨時制變更，實際時長不同，保留本機",mixed_local_task_exception:"系列含本機任務例外，保留本機",local_task:"本機任務",
  failed:"未套用", authorization_declined:"未授權", not_organizer:"主辦人限制此操作",
  invalid_interval:"結束時間必須晚於開始", invalid_arguments:"請核對欄位、時區與時間",
  api_disabled:"Google 回報服務未啟用，請檢查 Calendar API",api_not_configured:"請核對 Google 專案及 Calendar API 設定",
  account_changed:"帳戶已變更，請重新連線", google_forbidden:"Google 拒絕此操作"
};
const label=(s:string)=>labels[s]||s||"狀態不明";
export class CalendarPanel {
  private message="";
  private pending="";
  get feedback(){return this.message+"|"+this.pending;}
  constructor(private call:Call, private modal:(title:string)=>HTMLDialogElement, private refresh:()=>Promise<void>){}
  private async request(body:Fields):Promise<Fields>{
    const r:Fields=await this.call("calendar",body).catch(()=>({ok:false,error:"transport_or_response_unknown"}));
    return r.ok && r.calendar ? r.calendar : {state:"failed",reason:r.error||"core_unavailable",transport:r.unknownResult!==false,cancelled:r.cancelled};
  }
  private async run(body:Fields,dialog?:HTMLDialogElement) {
    const id=body.operationId;
    const prior=this.pending;
    const result=await this.request(body);
    const uncertain=id && (["unknown","accepted"].includes(result.state)||(result.transport&&!result.cancelled));
    this.pending=uncertain?id:prior===id && result.operationId?"":prior;
    this.message=uncertain ? "結果待核對，請用原操作編號查詢 "+id :
      [result.state && label(result.state),result.reason && label(result.reason),result.readback,result.projection==="pending"?"日曆投影待同步":"",
       result.stateMatches===false?"目前遠端狀態與要求不同":"",id].filter(Boolean).join(" · ");
    if(dialog && result.state==="failed" && !uncertain){
      let notice=dialog.querySelector<HTMLElement>("[role=alert]");
      if(!notice){notice=node("p");notice.setAttribute("role","alert");dialog.append(notice);}
      notice.textContent=this.message;
      return;
    }
    dialog?.close();
    await this.refresh();
  }
  header(s:Fields,start:string,end:string,selected=start) {
    const box=node("section");box.className="km-sync";
    const current=s.calendars?.find((c:Fields)=>c.id===s.calendarId);
    const covered=s.coverage?.some(([a,b]:string[])=>a<=start&&b>=end);
    box.append(
      node("p",[label(s.status),s.authorizationFailure?.summary||(s.authorization&&label(s.authorization)),s.syncing&&"同步中",
        s.lastSync&&"上次成功 "+new Date(s.lastSync).toLocaleString(),
        s.account&&(s.stale||!covered)&&"目前只顯示可用快取，可能不完整"].filter(Boolean).join(" · ")));
    const add=button("新增行程",()=>this.editor(s,selected));add.classList.add("km-add");box.append(add);
    const settings=node("details");settings.dataset.key="settings";
    const summary=node("summary","設定與同步");summary.setAttribute("aria-label","行事曆設定與同步");
    settings.append(summary,node("strong","Google Calendar · "+(current?.name||"未選擇日曆")));
    const actions=node("div");actions.className="schedule-toolbar";
    actions.append(button("Google 日曆設定",()=>this.settings(s)));
    if(s.account){
      actions.append(button("立即同步",()=>void this.run({action:"refresh",start,end})));
      actions.append(button("本機行程移轉",()=>void this.transfers(s)));
    }
    for(const id of new Set<string>([...(s.unresolved||[]),this.pending].filter(Boolean)))
        actions.append(button("查收據 "+id,()=>void this.run({action:"receipt",operationId:id})));
    settings.append(actions);box.append(settings);
    for(const op of s.operations||[]){
      const row=node("p",[label(op.state),op.changes?.summary,op.calendarId,op.operationId,label(op.reason)].filter(Boolean).join(" · "));
      if(op.state==="draft" && op.action==="create")row.append(button("開啟草稿",()=>this.editor(s,selected,undefined,op)));
      if(["draft","queued","retryable"].includes(op.state))row.append(button("撤回",()=>void this.run({action:"withdraw",operationId:op.operationId})));
      settings.append(row);
    }
    const pending=new Set<string>();
    if(this.pending)pending.add(label("unknown"));
    for(const op of s.operations||[]){
      pending.add(op.projection==="pending"?"日曆投影待同步":label(op.state));
    }
    if(pending.size){
      const alert=node("p",[...pending].join(" · ")+"，請展開設定與同步。");
      alert.className="km-alert";alert.setAttribute("role","status");box.append(alert);
    }
    if(this.message)box.append(node("p",this.message));
    return box;
  }
  private async transfers(s:Fields){
    const result=await this.request({action:"preview"});
    const d=this.modal("本機行程移轉");
    if(!result.items){d.append(node("p",label(result.reason)));d.showModal();return;}
    d.append(node("p","目的日曆 · "+result.calendarId+" · "+label(result.status)),
      node("p","只勾選要建立 Google 副本的行程。疑似重複請先核對，勾選仍會另建。完成、略過與原提醒紀錄留在本機。讀回成功才切換顯示。"));
    const choices:Array<[HTMLInputElement,Fields]>=[];
    const all=input("checkbox");all.onchange=()=>choices.forEach(([c])=>c.checked=all.checked);
    d.append(field("全選可移轉行程（含疑似重複）",all));
    for(const r of result.items){
      const row=node("details");
      row.append(node("summary",[r.title,label(r.state),r.reason&&label(r.reason),r.differenceDate,r.possibleDuplicates?.length?"疑似重複":""].filter(Boolean).join(" · ")),
        node("pre",JSON.stringify({source:r.source,revision:r.revision,conversion:r.changes,exceptions:r.exceptions,cutoff:r.cutoff,notification:r.notification,duplicates:r.possibleDuplicates},null,2)));
      if(r.state==="eligible"){
        const check=input("checkbox");check.checked=!r.possibleDuplicates.length;
        choices.push([check,r]);d.append(field("移轉 "+r.title,check));
      }
      if(r.active==="google")row.append(button("比對並選擇是否恢復本機顯示",async()=>{
        const diff=await this.request({action:"compare",source:r.source});
        if(!diff.remote){row.append(node("p",label(diff.reason)));return;}
        row.append(node("p",diff.changed?"遠端版本已改變":"遠端版本未變"),
          node("pre",JSON.stringify({local:diff.local,localExceptions:diff.localExceptions,remote:diff.remote,remoteExceptions:diff.remoteExceptions},null,2)),
          button("恢復本機顯示，保留 Google 原事件",()=>void this.run({action:"rollback",source:r.source},d)));
      }));
      d.append(row);
    }
    if(choices.length && s.destination?.writable)d.append(button("移轉勾選項目",()=>{
      const selected=Object.fromEntries(choices.filter(([c])=>c.checked).map(([,r])=>[r.source,r.manifest]));
      if(Object.keys(selected).length)void this.run({action:"transfer",account:result.account,calendarId:result.calendarId,selected},d);
    }));
    d.showModal();
  }
  private settings(s:Fields) {
    const d=this.modal("Google 日曆設定");
    d.append(node("p","只在你按下連線後開啟 Google 授權。請允許查看日曆清單及讀寫事件。本機待辦和行程不會自動上傳。"));
    if(!s.clientConfigured)d.append(node("p","請先將 Google 桌面應用程式的 OAuth JSON 存為 Core 資料庫旁的 google-calendar/client.json。"));
    if(s.clientSource==="mail_desktop_client")d.append(node("p","沿用郵件的桌面用戶端設定。請先確認該 Google Cloud 專案已啟用 Calendar API，日曆將單獨授權。"));
    d.append(button(s.account?"重新授權":"連線 Google",()=>void this.run({action:"connect"},d)));
    if(s.account){
      const select=node("select");
      for(const c of s.calendars){
        const opt=node("option",c.name+" · "+c.role+(c.primary?" · 主要":""));opt.value=c.id;select.append(opt);
      }
      select.value=s.calendarId;
      const minutes=input("number",String(s.intervalMinutes));minutes.min="1";minutes.max="1440";
      const notify=input("checkbox");notify.checked=s.desktopReminders;
      d.append(node("p",s.account),field("顯示與寫入日曆",select),field("同步間隔（分鐘）",minutes),
        field("一般 Google 事件另由 Kuro 桌面提醒，移轉行程沿用原設定（提前 10 分鐘，全天以 09:00 計）",notify),
        node("p","Google 與手機提醒保持原設定，開啟桌面提示可能在多端收到提醒。"),
        button("儲存設定",()=>void this.run({action:"preferences",calendarId:select.value,intervalMinutes:Number(minutes.value),desktopReminders:notify.checked},d)),
        button("中斷本機連線並清除投影",()=>void this.run({action:"disconnect"},d)));
      const receipt=input("text",this.pending);
      d.append(field("原操作 UUID",receipt),button("核對收據",()=>void this.run({action:"receipt",operationId:receipt.value},d)));
    }
    d.showModal();
  }
  actions(s:Fields,g:Fields,copy:HTMLElement,actions:HTMLElement) {
    copy.append(node("small","Google · "+g.calendarId+" · "+g.eventType));
    if(g.location)copy.append(node("span","地點 · "+g.location));
    if(g.eventType==="fromGmail")copy.append(node("small","Gmail 自動訂位，保留原事件，無法在此修改時間或標題。"));
    if(g.capabilities.removeOwnCopy)copy.append(node("small","受邀行程，移除只針對這份日曆副本。"));
    if(g.capabilities.edit && g.eventType!=="fromGmail")actions.append(button(g.seriesId?"修改這次":"編輯",()=>this.editor(s,"",g)));
    if(g.capabilities.cancel)actions.append(button(g.seriesId?"移除這次":"從日曆移除",()=>this.remove(g)));
    if(g.seriesId){
      copy.append(node("small","可操作單次或整個系列。暫不支援「這次及以後」。"));
      actions.append(button("整個系列",async()=>{
        const master=await this.request({action:"get",account:g.account,calendarId:g.calendarId,eventId:g.seriesId});
        if(!master.recurrence){window.alert(label(master.reason));return;}
        const d=this.modal("整個系列 · "+master.title);
        if(master.capabilities.edit)d.append(button("修改整系列",()=>this.editor(s,"",master)));
        if(master.capabilities.cancel)d.append(button("移除整系列",()=>this.remove(master)));
        d.showModal();
      }));
    }
    if(!actions.childElementCount)copy.append(node("small","目前僅可查看"));
  }
  private target(g:Fields) {
    return {account:g.account,calendarId:g.calendarId,eventId:g.eventId,etag:g.etag,
      scope:g.seriesId?"instance":g.recurrence?"series":"event",originalStartTime:g.originalStartTime};
  }
  private remove(g:Fields) {
    const d=this.modal("從 Google 日曆移除");
    if(g.eventType==="fromGmail")d.append(node("p","只從日曆移除，不會取消原訂位。"));
    const operationId=crypto.randomUUID();
    d.append(node("p",g.title+" · "+(g.recurrence?"整個系列":g.seriesId?"僅這次":"單一事件")+" · "+g.calendarId),
      button("確認移除",()=>void this.run({...this.target(g),action:"cancel",operationId},d)));
    d.showModal();
  }
  private editor(s:Fields,date:string,g?:Fields,draft?:Fields) {
    const seed=draft?.changes;
    const dest=s.destination||{account:s.account,calendarId:s.calendarId,writable:!!s.account};
    const d=this.modal(g?.recurrence?"修改整個 Google 系列":g?.seriesId?"修改這次 Google 行程":"Google 行程");
    const title=input("text",g?.title||seed?.summary||""),location=input("text",g?.location||seed?.location||""),notes=node("textarea");
    notes.value=g?.description||seed?.description||"";
    const originalNotes=notes.value;
    const all=input("checkbox");all.checked=!!(g?.start||seed?.start)?.date;
    const tz=input("text",g?.start?.timeZone||seed?.start?.timeZone||s.timezone||Intl.DateTimeFormat().resolvedOptions().timeZone);
    const endZone=input("text",g?.end?.timeZone||seed?.end?.timeZone||tz.value);
    const wall=(v:Fields|undefined,fallback:string,z:string)=>{
      if(!v)return date+fallback;
      if(v.date)return v.date;
      const parts=new Intl.DateTimeFormat("sv-SE",{timeZone:z,year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
      return parts.format(new Date(v.dateTime)).replace(" ","T");
    };
    const type=()=>all.checked?"date":"datetime-local";
    const start=input(type(),wall(g?.start||seed?.start,"T09:00",tz.value)),end=input(type(),wall(g?.end||seed?.end,"T10:00",endZone.value));
    start.step=end.step="1";
    const times=()=>[all.checked,start.value,end.value,tz.value,endZone.value].join("|");
    const original=times();
    all.onchange=()=>{for(const i of [start,end]){const day=i.value.slice(0,10);i.type=type();i.value=day+(all.checked?"":i===start?"T09:00":"T10:00");}
      if(all.checked && start.value && end.value<=start.value){
        const next=new Date(start.value+"T00:00:00Z");next.setUTCDate(next.getUTCDate()+1);
        end.value=next.toISOString().slice(0,10);
      }
    };
    const form=node("div");form.className="schedule-form";
    form.append(node("p","目的日曆 · "+(dest.calendarId||"待連線")+(dest.writable?"":" · 只儲存草稿")),field("標題",title),field("地點",location),field("說明",notes),
      field("全天",all),field("開始",start),field("結束（全天不含結束日）",end),field("開始時區",tz),field("結束時區",endZone));
    const rules=node("textarea");
    rules.value=(g?.recurrence||seed?.recurrence||[]).join("\n");
    const originalRules=rules.value;
    if(!g || g.recurrence){
      rules.placeholder="例如 RRULE:FREQ=WEEKLY;BYDAY=MO";
      form.append(field("Google 重複規則（每行一條，含例外日期）",rules),
        node("small",g?"修改會替換整組系列規則。清空會改成單次事件。":"留空為單次事件。"));
    }
    const submit=button(dest.writable || g?"儲存到 Google":"儲存草稿",async()=>{
      const changes:Fields={};
      if(!title.value.trim()){title.focus();return;}
      if(title.value!==g?.title)changes.summary=title.value;
      if(location.value!==(g?.location||""))changes.location=location.value;
      if(notes.value!==originalNotes || (!g && notes.value))changes.description=notes.value;
      if(!g||times()!==original){
        if(!start.value||!end.value){window.alert("請填寫開始及結束時間");return;}
        changes.start=all.checked?{date:start.value}:{local:start.value,timeZone:tz.value};
        changes.end=all.checked?{date:end.value}:{local:end.value,timeZone:endZone.value};
      }
      if(rules.value!==originalRules || (!g && rules.value))changes.recurrence=rules.value.split("\n").map(x=>x.trim()).filter(Boolean);
      if(!Object.keys(changes).length){d.close();return;}
      submit.disabled=true;
      await this.run({...(g?this.target(g):{account:dest.account??null,calendarId:dest.calendarId??null,...(draft?{draftId:draft.operationId}:{})}),action:g?"update":"create",operationId:crypto.randomUUID(),changes},d);
      if(d.open)submit.disabled=false;
    });
    form.append(submit);d.append(form);d.showModal();
  }
}
