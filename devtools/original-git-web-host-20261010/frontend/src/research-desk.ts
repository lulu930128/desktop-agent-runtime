import {actorEfforts,usageText} from "./reasoning";
import { el, button, choice, tick, date } from "./desk-controls";
import { GroupDialogue } from "./group-dialogue";
import { WorkCommands } from "./work-commands";
import type { Actor } from "./agent-desk";
import type { OwnerTransport } from "./owner-bridge";
import "./research-desk.css";
import { activityText, lifePanel } from "./life-panel";

type Data = Record<string, any>;
const state: Record<string, string> = {queued:"等待開始", running:"進行中", completed:"已完成", blocked:"待處理", paused:"已暫停", cancelled:"已取消",
  done:"完成", failed:"未完成", unknown:"結果不明", skipped:"無更新", interrupted:"已中斷", unavailable:"無法朗讀", partial:"部分播完"};
const phases: Record<string,string> = {choose:"選擇活動", save:"保存作品", plan:"選題", read:"查詢論文", write:"個別意見", synthesis:"共同結論", speak:"朗讀"};
const activities:Record<string,string> = {new:"開新題",continue:"續作",shelve:"擱置",abandon:"放棄",rest:"休息"};
const outcomes:Record<string,string> = {activity:"本期無稿活動",draft_rejected:"稿件未通過",decision_rejected:"選擇未通過",saved:"作品已保存",source_unavailable:"來源查無資料或暫不可用，本期沒有作品",
  context_exceeded:"本機模型輸入超限，本期沒有作品，保留下期排程",
  rest:"本期休息",shelve:"題目已擱置",abandon:"已放棄此題"};
const sources: Record<string,string> = {auto:"自動分配來源", arxiv:"arXiv", openalex:"OpenAlex", crossref:"Crossref"};
const styles: Record<string,string> = {concise:"簡潔直接", reflective:"比較不同解釋", example:"用例子說明", conversational:"自然對話", analytical:"拆開證據與推論"};
const problems: Record<string,string> = {
  activity_space_unavailable:"個人空間無法讀取。接回原磁碟後可從原進度繼續。",
  activity_space_conflict:"個人空間的角色標記或路徑不符。",
  activity_already_scheduled:"這個角色已有自主活動。請開啟原工作調整。",
  activity_revision_conflict:"作品版本與回執不符，請核對原檔。",
  workspace_offline:"對話服務還在連線，請稍候。", workspace_unavailable:"研究紀錄尚未就緒，請查看啟動狀態。",
  group_members_changed:"成員已變更，請另開群組。", group_continued:"這輪已有新的追問，請開啟下一輪。",
  agent_restart_failed:"該角色仍在使用中或無法載入，請查看角色狀態。", agent_unavailable:"角色尚未連線。",
  growth_base_changed:"原人格已更新，無法套用舊版筆記。", growth_version_changed:"筆記版本剛更新，請重新讀取。",
  invalid_work_json:"模型傳回的格式無法解析。", invalid_public_keywords:"未取得合適的公開檢索詞。",
  work_data_invalid:"部分工作紀錄無法核對。原始紀錄已保留，請從備份比對或還原。",
  read_interrupted:"查詢曾中斷，沒有收到完整資料。", playback_unconfirmed:"無法確認是否已播完，沒有自動重播。",
  model_local_unverified:"本機模型清單無法核對。請確認已安裝指定的本機模型，再繼續工作。",
  model_local_input_too_long:"本機模型拒絕過長的輸入，本期未產生作品。",
  model_local_context:"研究資料超過本機模型可處理的長度。請核對模型支援範圍與角色的 work_num_ctx 設定，再繼續原工作。",
  model_local_response:"本機模型未回傳完整的結構化結果。請核對 Ollama 服務與模型狀態。",
  model_result_unknown:"模型的結果尚未收到。重新請求可能再次計入用量。",
  paper_no_matches:"查詢沒有找到相符的論文。", paper_read_failed:"論文來源讀取失敗。",
  paper_http_429:"來源暫時限制查詢。", paper_source_cooling:"等候來源重新開放。",
  paper_handoff_invalid:"上一份成果的引文編號無法核對。",
  paper_citations_missing:"沒有附上可核對的文獻。", paper_citations_invalid:"無法核對文獻編號。",
  voice_unavailable:"沒有可播放的聲線或桌面視窗。", work_final:"這份工作已結束。"
};

function describe(error:string) { return problems[error] || "未完成（" + (error || "連線中斷") + "）"; }
function titleOf(job:Data) { return job.topic || (job.mode==="explore" ? "自主活動" : "由角色自選研究題目"); }
function when(job:Data) {
  if (job.problem) return "紀錄待核對";
  if (job.mode==="explore" && outcomes[job.outcome]) return outcomes[job.outcome];
  if (job.state==="queued" && job.due>Date.now()) return "預定 "+date(job.due);
  return job.outcome==="unchanged" ? "沒有新文獻" : state[job.state];
}

// Notes arrive from a model and may contain untrusted paper excerpts.
// Only text and fixed structural elements. No HTML or model-supplied links.
function renderNotes(block: HTMLElement, body: string, reference: (label:string)=>HTMLElement) {
  const append = (node: HTMLElement, value: string) => {
    for (const part of value.split(/(\[(?:P\.)?S\d+\.\d+\])/g)) {
      if (/^\[(?:P\.)?S\d+\.\d+\]$/.test(part)) node.append(reference(part));
      else node.append(document.createTextNode(part));
    }
  };
  let list: HTMLUListElement | HTMLOListElement | undefined;
  for (const row of body.split(/\r?\n/)) {
    const line = row.trim();
    if (!line) { list=undefined; continue; }
    const bullet = /^(?:[-*+]|\d+[.)、])\s+/.exec(line);
    const heading = /^#{1,6}\s+/.exec(line);
    const node = el(bullet ? "li" : heading ? "h4" : "p");
    const content = line.slice((bullet || heading)?.[0].length || 0);
    for (const token of content.split(/(\*\*[^*]+\*\*|__[^_]+__)/g)) {
      if (token.startsWith("**") && token.endsWith("**") || token.startsWith("__") && token.endsWith("__")) {
        const emphasis = el("strong");
        append(emphasis, token.slice(2,-2));
        node.append(emphasis);
      } else append(node,token);
    }
    if (bullet) {
      const kind = /^\d/.test(bullet[0]) ? "ol" : "ul";
      if (list?.localName !== kind) {
        list = el(kind);
        if (list instanceof HTMLOListElement) list.start = parseInt(bullet[0],10);
        block.append(list);
      }
      list.append(node);
    } else {
      list = undefined;
      block.append(node);
    }
  }
}

export class ResearchDesk {
  private dialog = el("dialog","", "research-desk");
  private group:GroupDialogue;
  private lastGroup="";
  private list = el("div","", "rd-list");
  private main = el("article","", "rd-main");
  private note = el("div","", "rd-notice");
  private badge = el("span","", "rd-count");
  private rail = button("", () => this.open(), "rail-button");
  private selected = "";
  private filter = "";
  private search = el("input");
  private preview?:HTMLElement;
  private previewRevision = 0;
  private unread = 0;
  private dismissed = "";
  private cursors: number[] = [];
  private fetching = 0;
  private detailGeneration = 0;
  private detailState = "";
  private receipts=el("div","","rd-notice rd-receipts");
  private commands=new WorkCommands((action,body)=>this.get(action,body),()=>this.pendingNotice());
  private refreshPending = false;
  private focusProfile = "";
  private actorFilter = choice("工作成員", {"":"全部角色"}, "");
  private previous = button("上一頁", () => { this.cursors.pop(); void this.refresh(); });
  private next = button("下一頁", () => undefined);
  constructor(private port:OwnerTransport, private roster:()=>Actor[], private status:(a:Actor)=>string) {
    this.group=new GroupDialogue({
      roster:this.roster, name:id=>this.name(id), select:id=>this.select(id),
      change:(action,args)=>this.change(action,args), describe, handoff:job=>this.newJob(job),
    });
    this.rail.dataset.research = "true";
    this.rail.setAttribute("aria-label","研究室");
    this.rail.title = "研究室";
    this.rail.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 3h12a3 3 0 0 1 3 3v15H6a2 2 0 0 1-2-2Zm0 16a2 2 0 0 1 2-2h13M8 8h7M8 12h4"/></svg><span class="rail-label">研究室</span>';
    this.rail.append(this.badge);
    document.querySelector(".rail-nav")?.append(this.rail);
    this.dialog.setAttribute("aria-label","研究室");
    const header = el("header");
    header.append(el("h1","研究室"),button("自主生活",()=>{
      this.selected=this.focusProfile="";
      this.detailGeneration++;
      delete this.main.dataset.job;
      lifePanel(this.main,(actor,action,args,write)=>write?
        this.commands.issue(action,{actor,...args}):this.get(action,{actor,...args}),
        (actor,id)=>{this.actorFilter.value=this.filter=actor;this.cursors=[];
          if(id)void this.select(id);else{this.newJob();void this.refresh();}});
    }),button("角色與成長",()=>this.profiles()),button("關閉",()=>this.dialog.close(),"rd-close"));
    const columns = el("div","","rd-body");
    const sidebar = el("aside");
    const start = button("＋ 新工作",()=>this.newJob(),"rd-primary"); start.dataset.newWork="true";
    this.actorFilter.onchange = () => { this.filter=this.actorFilter.value; this.cursors=[]; void this.refresh(); };
    this.search.type="search";
    this.search.placeholder="搜尋工作題目";
    this.search.setAttribute("aria-label","搜尋工作題目");
    this.search.oninput = () => { this.cursors=[]; this.queueRefresh(); };
    const paging = el("footer"); paging.append(this.previous,this.next);
    const startGroup=button("新群聊",()=>this.newGroup());
    startGroup.dataset.newGroup="";
    const startRow=el("div","","rd-start");
    startRow.append(start,startGroup);
    sidebar.append(startRow,this.actorFilter,this.search,this.list,paging);
    columns.append(sidebar,this.main);
    this.note.setAttribute("role","status");
    this.receipts.setAttribute("role","status");
    this.dialog.append(header,this.note,this.receipts,columns);
    document.body.append(this.dialog);
    this.dialog.onclose = () => { this.rail.focus(); void this.readPreview(); };
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) void this.readPreview();
    });
  }

  attach(parent:HTMLElement) {
    this.preview = el("div","","rd-preview");
    this.preview.setAttribute("aria-live","polite");
    parent.append(this.preview);
    void this.readPreview();
  }

  private async readPreview() {
    const rev=++this.previewRevision;
    const preview=this.preview;
    if (!preview?.isConnected) return;
    if (!this.unread) { preview.replaceChildren(); return; }
    if (document.hidden || this.dialog.open) return;
    // Only the signed Qt owner requests text. Status and Pet packets carry counts.
    const response=await this.get("highlight");
    if (rev!==this.previewRevision || this.dialog.open || !preview.isConnected) return;
    const entry=response.highlight;
    if (!response.ok || !entry || entry.id===this.dismissed) {
      preview.replaceChildren();
      return;
    }
    if (preview.firstElementChild?.getAttribute("data-publication")===entry.id) return;
    const open=button("",()=>{
      this.selected=entry.id; this.focusProfile="";
      this.cursors=[]; this.filter=this.search.value="";
      this.open();
    },"rd-open-result");
    open.dataset.publication=entry.id;
    const name=this.name(entry.actor);
    const origin=entry.mode==="group" ? name+" 在群組的回覆" :
      entry.phase==="synthesis" ? name+" 的共同研究摘要" : name+" 的研究筆記";
    open.title=titleOf(entry);
    open.append(el("strong",origin),el("span",entry.takeaway || titleOf(entry)),el("span","查看成果"));
    const hide=button("稍後再看",()=>{
      this.dismissed=entry.id;
      preview.replaceChildren();
    },"rd-snooze");
    preview.replaceChildren(open,hide);
  }

  count(n:number) {
    if (n!==this.unread) { this.unread=n; void this.readPreview(); }
    this.badge.textContent = n ? String(n) : "";
    this.rail.setAttribute("aria-label", n ? "研究室，" + n + " 份新成果" : "研究室");
  }

  changed(event:Data) {
    const same=event.unread===this.unread;
    this.count(event.unread);
    if (!this.dialog.open) {
      if (same && event.changed?.length) void this.readPreview();
      return;
    }
    this.queueRefresh();
  }

  private queueRefresh() {
    if (this.refreshPending) return;
    this.refreshPending=true;
    setTimeout(() => {
      this.refreshPending=false;
      if (this.dialog.open) void this.refresh();
    }, 120);
  }

  together() {
    this.cursors=[]; this.filter=this.search.value="";
    this.selected=this.lastGroup;
    this.focusProfile="";
    this.open();
    if (!this.selected) this.newGroup();
    else requestAnimationFrame(()=>{
      const draft=this.main.querySelector<HTMLTextAreaElement>(".group-composer textarea");
      if (draft && this.dialog.open) {
        const log=this.main.querySelector<HTMLElement>(".group-log");
        if (log) log.scrollTop=log.scrollHeight;
        draft.focus({preventScroll:true});
      }
    });
  }

  private newGroup() {
    this.selected=this.focusProfile=this.lastGroup="";
    delete this.main.dataset.job;
    this.detailGeneration++;
    for (const row of this.list.querySelectorAll("[data-work]")) row.setAttribute("aria-current","false");
    this.group.start(this.main);
  }

  private open() {
    if (!this.dialog.open) this.dialog.showModal();
    for (const row of this.commands.outstanding) void this.commands.check(row.operation);
    this.actorFilter.replaceChildren(new Option("全部角色",""),...this.roster().map(a=>new Option(a.name,a.id)));
    this.actorFilter.value = this.filter;
    if (!this.main.childElementCount && !this.selected) this.newJob();
    void this.refresh();
  }

  private get(action:string, body:Data={}) { return this.port.call("agentWork",{action,...body}); }
  private name(id:string) { return this.roster().find(a=>a.id===id)?.name || id; }

  private async change(action:string, args:Data) {
    const prior=this.selected;
    const source=this.main.firstElementChild;
    if (action!=="seen") this.note.textContent="";
    const result=await this.commands.issue(action,args);
    if (!result.ok) {
      this.note.textContent=describe(result.error);
      return;
    }
    if (action!=="seen") {
      // An unrelated operation may finish while the user is composing elsewhere.
      if (result.job && this.selected===prior && (prior || this.main.firstElementChild===source)) {
        this.selected=result.job; this.focusProfile="";
        if (action==="create") { this.cursors=[]; this.search.value=""; this.filter=this.actorFilter.value=""; }
      }
      this.queueRefresh();
    }
    return result;
  }

  private pendingNotice() {
    const labels:Record<string,string>={
      create:"建立工作", seen:"已讀", restartAgent:"重新載入角色", restore:"還原成長筆記",
      pauseAgent:"更改角色狀態", readAloud:"朗讀", cancel:"取消工作", pause:"暫停工作", resume:"繼續工作",
    };
    this.receipts.replaceChildren();
    for (const row of this.commands.outstanding) {
      const line=el("div","","rd-inline");
      const reason=row.phase==="missing"?"尚無回執，已保留原操作。":row.phase==="checking"?"正在核對回執…":
        row.phase==="pending"?"服務已收到，尚未完成。":"暫時無法核對。";
      line.append(el("span",(labels[row.action]||"工作")+" · "+row.operation.slice(0,8)+"　"+reason));
      if (row.phase!=="checking") line.append(button("查原回執",()=>this.commands.check(row.operation)));
      if (row.phase==="missing") line.append(button("按原編號重送",()=>this.commands.check(row.operation,true)));
      this.receipts.append(line);
    }
  }

  private async refresh() {
    const generation = ++this.fetching;
    const page = await this.get("overview",{
      ...(this.filter ? {actor:this.filter} : {}),
      ...(this.search.value.trim() ? {query:this.search.value.trim()} : {}),
      ...(this.cursors.length ? {before:this.cursors[this.cursors.length-1]} : {})
    });
    if (generation!==this.fetching || !this.dialog.open) return;
    if (!page.ok) { this.note.textContent=describe(page.error); return; }
    this.count(page.unread);
    const scroll=this.list.scrollTop;
    const focus=(document.activeElement as HTMLElement)?.dataset.work;
    this.list.replaceChildren();
    for (const job of page.jobs) {
      const row=button("",()=>this.select(job.id),"rd-row");
      row.dataset.work=job.id;
      row.setAttribute("aria-current",String(job.id===this.selected));
      const who=(job.mode==="group" ? "群聊　" : "")+job.actors.map((id:string)=>this.name(id)).join(" · ");
      row.append(el("span",titleOf(job)),el("small",who),el("small",when(job)+"   "+date(job.updated)));
      row.classList.toggle("unread",!!job.unread);
      this.list.append(row);
      if (focus===job.id) row.focus({preventScroll:true});
    }
    if (!page.jobs.length) this.list.append(el("p",this.search.value.trim() ? "找不到相符的題目。" : this.filter ? "這個角色還沒有工作。" : "尚無工作。"));
    this.list.scrollTop=scroll;
    this.previous.disabled=!this.cursors.length;
    this.next.disabled=!page.more;
    this.next.onclick=()=>{ if (page.more) { this.cursors.push(page.jobs.at(-1).cursor); void this.refresh(); } };
    if (this.selected) await this.detail(this.selected);
    else if (this.focusProfile) await this.profiles(this.focusProfile);
  }

  private select(id:string) {
    this.selected=id;
    this.focusProfile="";
    return this.refresh();
  }

  private newJob(parent?:Data) {
    this.selected=this.focusProfile="";
    delete this.main.dataset.job;
    this.detailGeneration++;
    for (const row of this.list.querySelectorAll("[data-work]")) row.setAttribute("aria-current","false");
    const form=el("form","","rd-form");
    const legend=el("h2",parent ? "接續這份工作" : "新的工作");
    form.append(legend);
    if (parent) form.append(el("p","將分享「"+titleOf(parent)+"」的具名成果與文獻，不帶入私人對話。"));
    const modes:Record<string,string>={research:"查詢公開論文",discuss:"討論與分工"};
    if (!parent) modes.explore="自主活動";
    const kind=choice("工作方式",modes,parent?"discuss":"research");
    const source=choice("論文來源",sources,"auto");
    const opts=el("div","","rd-inline"); opts.append(kind,source); form.append(opts);
    const topic=el("textarea");
    topic.setAttribute("aria-label","工作題目"); topic.rows=4; topic.name="topic";
    const hint=el("small"); form.append(topic,hint);
    const people=el("fieldset");
    people.append(el("legend","成員"));
    const choices=this.roster().map(a=>{
      const member=tick(a.name, !this.filter || this.filter===a.id);
      member.input.dataset.member=a.id;
      people.append(member.node);
      return {id:a.id, name:a.name, input:member.input};
    });
    const efforts=actorEfforts(this.roster());
    const leader=choice("主責角色",{},"");
    const order=el("label","主責角色 ","rd-field"); order.append(leader);
    const arrange=()=>{
      const selected=leader.value || this.roster().find(a=>a.active)?.id;
      leader.replaceChildren(...choices.filter(a=>a.input.checked).map(a=>new Option(a.name,a.id)));
      if (choices.some(a=>a.id===selected && a.input.checked)) leader.value=selected!;
      efforts.show(choices.filter(a=>a.input.checked).map(a=>a.id));
      order.hidden=leader.options.length<2;
    };
    choices.forEach(a=>{ a.input.onchange=arrange; }); arrange();
    form.append(people,order,efforts.node);
    const timing=el("div","","rd-inline");
    const schedule=choice("開始時間",{now:"立即開始",later:"指定時間"},"now");
    const dateInput=el("input"); dateInput.type="datetime-local"; dateInput.setAttribute("aria-label","開始日期與時間");
    const cadence=choice("追蹤頻率",{"0":"執行一次","1":"每日追蹤","7":"每週追蹤"},"0");
    timing.append(schedule,dateInput,cadence); form.append(timing);
    const speak=tick("完成後按順序朗讀各人的摘要");
    const grow=tick("允許參與者依這次研究更新自己的興趣、觀點與表達偏好");
    const action=button("開始研究",()=>undefined,"rd-primary"); action.type="submit"; action.dataset.startWork="true";
    const sync=()=>{
      const research=kind.value==="research";
      const explore=kind.value==="explore";
      if (!research && !explore) cadence.value="0";
      for (const member of choices) {
        member.input.disabled=explore && !["kuro_01","yumi_01"].includes(member.id);
        if (member.input.disabled) member.input.checked=false;
        member.input.type=explore?"radio":"checkbox";
        member.input.name=explore?"activity-actor":"";
      }
      if (explore && !choices.some(a=>a.input.checked)) {
        const first=choices.find(a=>!a.input.disabled);
        if (first) first.input.checked=true;
      }
      arrange();
      topic.hidden=explore;
      topic.placeholder=research?"想研究什麼？留白讓主責角色自己選題。":"要一起討論什麼？可以指定各自的分工。";
      topic.required=!research && !explore;
      source.hidden=cadence.hidden=!research && !explore;
      dateInput.required=schedule.value==="later";
      dateInput.hidden=!dateInput.required;
      speak.node.hidden=explore || dateInput.required || cadence.value!=="0";
      grow.node.hidden=explore;
      if (explore) grow.input.checked=false;
      if (speak.node.hidden) speak.input.checked=false;
      hint.textContent=explore?"每期由一位角色自選、續作或休息。選讀文獻時會送出公開關鍵詞。每次選擇與寫作會使用該角色的模型。":research?"成員會將學術關鍵字送到公開論文來源，閱讀摘要並附上出處。多人研究由主責角色彙整。"
        :"各自提出意見，主責角色會讀取同伴的發言後作結。本次不查詢外部來源。";
      grow.node.lastChild!.textContent=cadence.value==="0" ? "允許成員更新自己的興趣、觀點與表達偏好" :
        "允許成員在每次追蹤後更新自己的興趣、觀點與表達偏好";
      action.textContent=dateInput.required?"安排工作":explore?"開始自主活動":research?"開始研究":"開始討論";
    };
    schedule.onchange=cadence.onchange=kind.onchange=sync; sync();
    form.append(speak.node,grow.node,action);
    form.onsubmit=async e=>{
      e.preventDefault();
      if (!leader.value) { this.note.textContent="請至少選一位成員。"; return; }
      const ids=choices.filter(a=>a.input.checked && a.id!==leader.value).map(a=>a.id);
      const startAt=dateInput.required?Math.floor(new Date(dateInput.value).getTime()/1000):0;
      if (dateInput.required && !(startAt>Date.now()/1000)) { this.note.textContent="請選未來的時間。"; return; }
      action.disabled=true;
      const res=await this.change("create",{actors:[leader.value,...ids],reasoning_effort:efforts.values([leader.value,...ids]),topic:kind.value==="explore"?"":topic.value.trim(),mode:kind.value,
        source:kind.value==="discuss"?"auto":source.value, speak:speak.input.checked, evolve:grow.input.checked,
        repeatDays:Number(cadence.value),startAt,...(parent ? {parent:parent.id}:{})});
      if (!res) action.disabled=false;
    };
    this.main.replaceChildren(form); this.main.scrollTop=0; topic.focus();
  }

  private async showReference(job:Data, label:string, ordinal:number, credit=false) {
    const prior=label.startsWith("[P.");
    const target=prior ? job.parent : job.id;
    if (!target) return;
    if (prior) await this.select(target);
    if (!this.dialog.open || this.selected!==target || this.main.dataset.job!==target) return;
    const id=label.slice(prior?3:1,-1);
    const source=this.main.querySelector<HTMLElement>('[data-paper="'+id+'"]');
    if (!source) { this.note.textContent="這則引文的來源無法讀取。"; return; }
    this.main.querySelector(".rd-back")?.remove();
    const panel=source.closest("details") as HTMLDetailsElement;
    const opened=panel.open;
    panel.open=true;
    const back=button("回到引用處",async ()=>{
      if (prior) await this.select(job.id);
      if (this.main.dataset.job!==job.id) return;
      if (!prior) panel.open=opened;
      back.remove();
      const link=this.main.querySelectorAll<HTMLButtonElement>(credit?".rd-credit-ref":".rd-ref")[ordinal];
      link?.focus({preventScroll:true});
      link?.scrollIntoView({block:"center"});
    },"rd-back");
    source.prepend(back);
    source.focus({preventScroll:true});
    source.scrollIntoView({block:"start"});
  }

  private async detail(id:string) {
    const generation=++this.detailGeneration;
    const reply=await this.get("detail",{job:id});
    if (!this.dialog.open || this.selected!==id || generation!==this.detailGeneration) return;
    if (!reply.ok) { this.note.textContent=describe(reply.error); return; }
    const job=reply.job;
    const same=this.main.dataset.job===id;
    const detailState=JSON.stringify([{...job,unread:false},this.roster().map(a=>[a.name,a.paused])]);
    if (same && !job.unread && this.detailState===detailState) return;
    this.detailState=detailState;
    if (job.problem) {
      this.main.dataset.job=id;
      this.main.replaceChildren(el("h2",titleOf(job)),el("p",describe(job.problem),"rd-warning"),
        el("small","工作編號　"+id));
      if (!["completed","cancelled"].includes(job.state))
        this.main.append(button("取消工作",()=>this.change("cancel",{job:id}),"rd-danger"));
      if (job.unread) await this.recordSeen(job);
      return;
    }
    if (job.mode==="group") {
      this.lastGroup=job.id;
      this.main.dataset.job=job.id;
      this.group.render(this.main,job,same);
      await this.recordSeen(job);
      return;
    }
    const y=same?this.main.scrollTop:0;
    const open=same?Array.from(this.main.querySelectorAll<HTMLDetailsElement>("details[open]")).map(d=>d.dataset.section):[];
    const heading=el("header","","rd-heading");
    const meta=[job.mode==="explore"?"自主活動":job.mode==="research"?"公開論文":"討論", date(job.created), when(job)];
    if (job.repeatDays) meta.push(job.repeatDays===1?"每天":"每週");
    if (job.evolve) meta.push("記錄成長");
    heading.append(el("small",meta.join("  ·  ")),el("h2",titleOf(job)));
    const actions=el("div","","rd-inline");
    const change=(action:string, extra:Data={})=>this.change(action,{job:id,...extra});
    if (job.parent) actions.append(button("上次成果",()=>this.select(job.parent)));
    if (job.nextJob) actions.append(button("下次追蹤",()=>this.select(job.nextJob)));
    if (job.state==="completed") {
      if (job.mode!=="explore") actions.append(button("交接或繼續討論",()=>this.newJob(job),"rd-primary"));
    } else if (job.state!=="cancelled") {
      if (["paused","blocked"].includes(job.state)) {
        const unknown=job.steps.some((s:Data)=>s.state==="unknown");
        actions.append(button(unknown?"重新請求未收到的結果":"從上次進度繼續",()=>change("resume",{retryUnknown:unknown}),"rd-primary"));
      } else actions.append(button("暫停後續步驟",()=>change("pause")));
      if(job.autonomous)actions.append(el("small","請到自主生活頁籤停用後續喚醒。"));
      else actions.append(button(job.repeatDays?"取消後續追蹤":"取消工作",()=>change("cancel"),"rd-danger"));
    }
    heading.append(actions);
    this.main.dataset.job=id;
    this.main.replaceChildren(heading);
    if (job.mode==="explore") {
      const pick=job.steps.find((s:Data)=>s.phase==="choose" && s.state==="done")?.result;
      if (pick) this.main.append(el("p",activities[pick.choice]+" · "+pick.reason));
      const x=job.experience;
      if (x) {
        this.main.append(el("p",activityText(x)));
        for (const a of x.actions) this.main.append(el("small",a.tool+" · "+(a.ok?"成功":[a.outcome,a.reason].filter(Boolean).join(" · ")||"未完成")+(a.replay?"（原回執）":"")));
        if (x.evalPerSecond!=null) this.main.append(el("small","生成速度 "+x.evalPerSecond+" tokens/s"));
        if (x.exchange) this.main.append(el("p",x.exchange.subject+" · "+x.exchange.text));
      }
      if (pick?.reflection) this.main.append(el("p","回顧 · "+pick.reflection));
      if (pick?.question) this.main.append(el("p","待探索 · "+pick.question));
      const saved=job.steps.find((s:Data)=>s.phase==="save" && s.state==="done")?.result;
      if (saved) this.main.append(el("small","作品位置 · "+saved.address));
    }
    if (job.outcome==="unchanged") this.main.append(el("p","這次沒有新的文獻，已保留查詢時間與來源。"));
    if (job.state==="paused") this.main.append(el("p","已在進行的請求會先保存結果。"));
    const waiting=job.actors.filter((id:string)=>this.roster().some(a=>a.id===id && a.paused));
    if (waiting.length && !["completed","cancelled"].includes(job.state))
      this.main.append(el("p", waiting.map((id:string)=>this.name(id)).join("、")+" 已暫停。可從「角色與成長」恢復。"));
    const roles=el("div","","rd-progress");
    for (const actor of job.actors) {
      const line=el("div");
      line.append(el("strong",this.name(actor)));
      const steps=job.steps.filter((s:Data)=>s.actor===actor);
      for (const step of steps) if (step.result?.reasoning) {
        line.append(el("small",usageText(step.result.reasoning)));
      }
      for (const s of steps) {
        const progress=s.phase==="speak" && s.state==="running" ? (s.playing?"播放中":"準備中") : state[s.result?.status] || state[s.state];
        const stage=el("span", phases[s.phase]+" · "+progress);
        stage.dataset.phase=s.state;
        line.append(stage);
      }
      roles.append(line);
    }
    this.main.append(roles);
    for (const step of job.steps.filter((s:Data)=>s.error)) {
      const due=step.state==="queued" && step.result?.deferUntil;
      this.main.append(el("p",this.name(step.actor)+" · "+describe(step.error)+
        (due ? " 預計於 "+date(due)+" 接續查詢。" : ""),"rd-warning"));
    }
    if (job.sourceCredits?.length) {
      const credits=el("details","","rd-credits");
      credits.dataset.section="source-credits";
      credits.open=open.includes("source-credits");
      const shared=job.sourceCredits.filter((s:Data)=>s.citedBy.length>1).length;
      credits.append(el("summary",`本期個人稿共引用 ${job.sourceCredits.length} 份來源，其中 ${shared} 份由多位作者引用`));
      let ordinal=0;
      for (const source of job.sourceCredits) {
        const item=el("section");
        item.append(el("h4",source.title));
        const authors=el("div","","rd-inline");
        for (const writer of source.citedBy) {
          const member=el("span",this.name(writer.actor));
          for (const key of writer.labels) {
            const index=ordinal++, label="["+key+"]";
            const link=button(label,()=>this.showReference(job,label,index,true),"rd-credit-ref");
            link.setAttribute("aria-label",this.name(writer.actor)+" 引用 "+label+" "+source.title);
            member.append(link);
          }
          authors.append(member);
        }
        item.append(authors);
        credits.append(item);
      }
      this.main.append(credits);
    }
    const records=job.steps.filter((s:Data)=>s.phase==="read");
    const writings=job.steps.filter((s:Data)=>["write","synthesis"].includes(s.phase) && s.result.text)
      .sort((a:Data,b:Data)=>Number(b.phase==="synthesis")-Number(a.phase==="synthesis"));
    let citation=0;
    for (const step of writings) {
      const block=el("section","","rd-writing");
      const head=el("div","","rd-inline");
      const author=this.name(step.actor);
      head.append(el("h3",step.phase==="synthesis" ? "彙整 · "+author : author));
      if (job.mode==="explore" && !job.steps.some((s:Data)=>s.phase==="save" && s.state==="done"))
        head.append(el("small","草稿 · 尚未存入個人空間"));
      if (job.state==="completed" && step.result.speech) {
        const play=button("朗讀摘要",()=>change("readAloud",{step:step.seq}));
        play.setAttribute("aria-label","朗讀 "+author+" 的"+(step.phase==="synthesis"?"彙整":"個人")+"摘要");
        head.append(play);
      }
      block.append(head);
      if (step.citationCounts) {
        const {mentions,labels,sources}=step.citationCounts;
        block.append(el("small",`引用 ${mentions} 次 · ${labels} 個作者標記 · ${sources} 個不同來源`, "rd-evidence"));
      }
      if (step.result.takeaway) block.append(el("p", step.result.takeaway, "rd-takeaway"));
      renderNotes(block,step.result.text,label=>{
        const ordinal=citation++;
        const link=button(label,()=>this.showReference(job,label,ordinal),"rd-ref");
        link.title=label.startsWith("[P.") ? "查看上次成果的論文來源" : "查看論文來源";
        return link;
      });
      const model=step.result.model;
      if (model) block.append(el("small",model+"  ·  "+date(step.finished)));
      this.main.append(block);
    }
    for (const step of records) {
      const plan=job.steps.find((s:Data)=>["plan","choose"].includes(s.phase) && s.actor===step.actor)?.result;
      const query=plan?.publicQuery || plan?.query;
      if (!query) continue;
      const sourcesPanel=el("details");
      sourcesPanel.dataset.section="papers-"+step.actor;
      const data=step.result;
      sourcesPanel.open=open.includes(sourcesPanel.dataset.section);
      sourcesPanel.append(el("summary",this.name(step.actor)+" 的檢索紀錄  ·  "+(data.items||[]).length+" 筆"),
        el("p",[plan.question,plan.angle].filter(Boolean).join("\n")),el("code",query+(plan.focus ? "  ·  "+plan.focus : "")));
      for (const attempt of data.attempts || []) {
        sourcesPanel.append(el("p",sources[attempt.source]+" · "+date(attempt.started)+" · "+
          (attempt.error?describe(attempt.error):attempt.count+" 筆")+
          (attempt.retryAt ? "  ·  "+date(attempt.retryAt)+" 後可再試" : "")+
          (plan.focus && !attempt.focus ? "  ·  已放寬檢索詞" : "")));
      }
      for (const item of data.items || []) {
        const entry=el("section","","rd-paper"); entry.dataset.paper=item.label; entry.tabIndex=-1;
        entry.append(el("h4","["+item.label+"] "+item.title),el("small",[
          item.authors.join(", ") || "未提供作者",item.date || "未提供日期",
          item.level==="abstract"?"已取得摘要":"僅有書目"
        ].join("  ·  ")));
        if (item.abstract) entry.append(el("p",item.abstract));
        const url = el("input"); url.readOnly=true; url.value=item.url;
        url.setAttribute("aria-label","論文網址，選取後按 Ctrl+C 複製");
        url.title="按 Ctrl+C 複製論文網址";
        url.onfocus=url.onclick=()=>url.select();
        entry.append(url);
        sourcesPanel.append(entry);
      }
      this.main.append(sourcesPanel);
    }
    const log=el("details"); log.dataset.section="events"; log.open=open.includes("events");
    log.append(el("summary","工作紀錄  ·  "+job.events.length));
    const labels:Record<string,string>={assigned:"指派",accepted:"接受",started:"開始",published:"完成",handoff:"交接",
      read_deferred:"延後查詢",unchanged:"沒有新資料",pause:"暫停",cancel:"取消",resume:"恢復",growth_stale:"保留較新的成長筆記",playback_settled:"朗讀結束",readAloud:"請求朗讀"};
    for (const event of job.events) {
      const stage=job.steps[event.step]?.phase;
      log.append(el("p",[date(event.stamp),event.actor?this.name(event.actor):"",phases[stage],
        labels[event.kind] || state[event.kind] || event.kind, event.attempt?.slice(0,8)].filter(Boolean).join("  ·  ")));
    }
    log.append(el("code", "ID  "+id));
    this.main.append(log);
    this.main.scrollTop=y;
    await this.recordSeen(job);
  }

  private async recordSeen(job:Data) {
    const id=job.id;
    if (job.unread && this.dialog.open && this.selected===id) {
      const result=await this.change("seen",{job:id});
      if (result?.ok) this.list.querySelector('[data-work="'+id+'"]')?.classList.remove("unread");
    }
  }

  private async profiles(selected?:string, before?:number) {
    this.selected="";
    const people=this.roster();
    const actor=this.focusProfile=selected || people.find(a=>a.active)?.id || people[0]?.id;
    if (!actor) return;
    const generation=++this.detailGeneration;
    const reply=await this.get("profile",{actor,...(before ? {before}:{})});
    if (generation!==this.detailGeneration) return;
    if (!reply.ok) { this.note.textContent=describe(reply.error); return; }
    const tabs=el("div","","rd-inline");
    for (const a of people) tabs.append(button(a.name,()=>this.profiles(a.id),a.id===actor?"rd-primary":""));
    this.main.replaceChildren(el("h2","角色與成長"),tabs); delete this.main.dataset.job;
    const person=people.find(a=>a.id===actor);
    if (person) {
      const settings=el("div","","rd-inline");
      settings.append(el("strong",[person.name,this.status(person),person.model,person.local?"僅本機推理":""].filter(Boolean).join(" · ")),
        button(person.paused?"恢復角色":"暫停角色",()=>this.change("pauseAgent",{actor,paused:!person.paused})),
        button("重新載入",()=>this.change("restartAgent",{actor})));
      this.main.append(settings,el("p","暫停會保留目前進度，停止接收新對話與後續工作。顯示或隱藏桌寵不會影響工作。"));
    }
    const active=reply.current.version;
    const applied=reply.current.base===reply.base && !!reply.current.traits.interest;
    const current=applied ? reply.current.traits : {};
    const baseline=el("section","","rd-writing");
    baseline.append(el("h3","原始人格"+(!applied?"  ·  使用中":"")),el("small","由使用者設定  ·  "+String(reply.base||"").slice(0,12)));
    const restore=(version:number)=>this.change("restore",{actor,version,expected:active});
    if (applied)
      baseline.append(button("還原原始人格",()=>restore(0)));
    this.main.append(baseline);
    if (reply.growthStatus?.detail) this.main.append(el("p",reply.growthStatus.detail));
    if (!reply.versions.length) this.main.append(el("p","建立研究或討論時，可允許成員更新自己的興趣、觀點與表達偏好。"));
    for (const row of reply.versions) {
      const block=el("section","","rd-writing");
      block.append(el("h3","第 "+row.version+" 版"+(row.version===active && applied?"  ·  使用中":"")),
        el("small",date(row.stamp)+"  ·  "+row.reason+(row.restored ? "至第 "+row.restored+" 版" : "")));
      if (row.traits.interest) block.append(el("p","研究興趣　"+row.traits.interest+"\n觀點　"+row.traits.view+"\n表達　"+styles[row.traits.style]));
      else block.append(el("p","使用原始人格。"));
      if (row.version!==active || row.base!==reply.base) {
        const compare=el("details");
        compare.append(el("summary",applied?"與使用中的第 "+active+" 版比較":"與原始人格比較"));
        const labels:Record<string,string>={interest:"研究興趣",view:"觀點",style:"表達"};
        for (const [field,label] of Object.entries(labels)) {
          if (row.traits[field]===current[field]) continue;
          const describe=(value:string)=>!value ? "沿用原始人格" : field==="style" ? styles[value] || value : value;
          compare.append(el("h4",label),el("p","這一版　"+describe(row.traits[field])),
            el("p","使用中　"+describe(current[field])));
        }
        if (compare.childElementCount===1) compare.append(el("p","興趣、觀點和表達設定相同。"));
        block.append(compare);
      }
      if (row.job) block.append(button("查看相關研究",()=>this.select(row.job)));
      if (row.version!==active && row.base===reply.base) block.append(button("還原這一版",()=>restore(row.version)));
      if (row.base!==reply.base) block.append(el("small","原始人格已變更，此版未套用。"));
      this.main.append(block);
    }
    if (reply.more) this.main.append(button("較早的版本",()=>this.profiles(actor,reply.versions.at(-1).version)));
    if (before) this.main.append(button("最新版本",()=>this.profiles(actor)));
    this.main.scrollTop=0;
  }
}
