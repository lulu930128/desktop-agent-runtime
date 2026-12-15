import {actorEfforts,usageText} from "./reasoning";
import type { Actor } from "./agent-desk";
import { button, choice, date, el, tick } from "./desk-controls";
import "./group-dialogue.css";

type Data = Record<string, any>;
type Channel = {
  roster():Actor[];
  name(id:string):string;
  select(id:string):unknown;
  handoff(job:Data):unknown;
  change(action:string, args:Data):Promise<Data|undefined>;
  describe(error:string):string;
};

// The existing signed workspace owns each round and its acknowledgement.
// This view owns only unsubmitted drafts and the visible membership choice.
export class GroupDialogue {
  private drafts = new Map<string,string>();
  private speaking = new Map<string,boolean>();
  private selection?:Set<string>;
  private first = new Map<string,string>();
  private editor?:{node:HTMLFormElement; status:(ready:boolean)=>void};
  private sizeObserver?:ResizeObserver;

  constructor(private desk:Channel) {}

  start(main:HTMLElement) {
    this.sizeObserver?.disconnect();
    const header=el("div","","rd-heading");
    header.append(el("h2","一起聊"),el("p","每人依序回覆一次。成員會看到這個群組的訊息，個別對話保持獨立。"));
    main.replaceChildren(header,this.composer());
    main.scrollTop=0;
    main.querySelector("textarea")?.focus();
  }

  private composer(job?:Data) {
    const key=job?.id || "";
    const form=el("form","",job ? "group-composer" : "group-composer group-new");
    const actors=this.desk.roster();
    const efforts=actorEfforts(actors);
    const lead=choice("先發言的角色",{},"");
    const members=el("fieldset");
    const order=el("label","先發言 ","rd-field");
    order.append(lead);
    const send=button(job?"送出追問":"開始群聊",()=>sendMessage(),"rd-primary");
    send.dataset.groupSend="";
    const text=el("textarea");
    text.value=this.drafts.get(key) || "";
    text.rows=job ? 2 : 4;
    text.setAttribute("aria-label","群組訊息");
    const audio=tick("輪流朗讀",this.speaking.get(key) ?? !!job?.speak);
    audio.input.onchange=()=>{ this.speaking.set(key,audio.input.checked); };
    const initial=actors.find(a=>a.active)?.id;
    const choices=actors.map(a=>{
      const checked=job ? job.actors.includes(a.id) : this.selection?.has(a.id) ?? (actors.length===2 || a.active);
      const option=tick(a.name+(a.paused?"（已暫停）":!a.ready?"（未連線）":""), checked);
      option.input.dataset.groupMember=a.id;
      return {person:a,...option};
    });
    const selected=():string[] => job ? job.actors : choices.filter(c=>c.input.checked).map(c=>c.person.id);
    const enable=()=>{
      send.disabled=!!form.dataset.waiting || selected().length<2 || !text.value.trim() || !!form.dataset.submitting;
    };
    const status=(ready:boolean)=>{
      if (ready) delete form.dataset.waiting;
      else form.dataset.waiting="true";
      send.textContent=!job ? "開始群聊" : ready ? "送出追問" : "等待本輪結束";
      text.placeholder=!job ? "想和大家聊什麼？" : ready ? "接著問大家…" : "可以先寫下一句，這輪結束後再送出…";
      enable();
    };
    const update=()=>{
      const ids=selected();
      efforts.show(ids);
      const preferred=lead.value || this.first.get(key) || (job ? job.actors[0] : initial);
      lead.replaceChildren(...ids.map(id=>new Option(this.desk.name(id),id)));
      if (preferred && ids.includes(preferred)) lead.value=preferred;
      lead.disabled=ids.length<2;
      enable();
    };
    if (!job) {
      members.append(el("legend","選擇至少兩位成員"));
      for (const c of choices) {
        members.append(c.node);
        c.input.onchange=()=>{ this.selection=new Set(selected()); update(); };
      }
      form.append(members);
    }
    lead.onchange=()=>{ this.first.set(key,lead.value); };
    const tools=el("div","","rd-inline");
    tools.append(order,audio.node,send);
    form.append(efforts.node,text,tools);
    const sendMessage=async()=>{
      if (send.disabled || !text.value.trim()) return;
      form.dataset.submitting="true";
      text.readOnly=true;
      send.disabled=true;
      const ids=[lead.value,...selected().filter(id=>id!==lead.value)];
      const result=await this.desk.change("create",{actors:ids,reasoning_effort:efforts.values(ids),mode:"group",topic:text.value.trim(),
        speak:audio.input.checked,...(job ? {parent:job.id}:{})});
      if (result?.ok) {
        this.drafts.delete(key);
        this.speaking.delete(key);
        this.first.delete(key);
        if (!job) this.selection=undefined;
      } else {
        delete form.dataset.submitting;
        text.readOnly=false;
        update();
      }
    };
    text.oninput=()=>{ this.drafts.set(key,text.value); enable(); };
    text.onkeydown=e=>{
      if (e.key==="Enter" && !e.isComposing && !e.shiftKey) {
        e.preventDefault();
        void sendMessage();
      }
    };
    form.onsubmit=e=>{ e.preventDefault(); void sendMessage(); };
    this.editor={node:form,status};
    update();
    status(!job || job.state==="completed");
    return form;
  }

  render(main:HTMLElement, job:Data, same:boolean) {
    this.sizeObserver?.disconnect();
    const prior=main.querySelector<HTMLElement>(".group-log");
    const previous=prior?.scrollTop || 0;
    const atEnd=!prior || prior.scrollHeight-prior.clientHeight-previous<3;
    const current=job.id;
    const change=(action:string, args:Data={})=>this.desk.change(action,{job:current,...args});
    const head=el("header","","rd-heading group-heading");
    const caption=el("h2",job.actors.map((a:string)=>this.desk.name(a)).join("、"));
    const buttons=el("div","","rd-inline");
    const hasError=job.state==="blocked";
    if (job.state==="completed") {
      buttons.append(button("交接成果",()=>this.desk.handoff(job)));
    } else if (job.state!=="cancelled") {
      const unknown=job.steps.some((s:Data)=>s.state==="unknown");
      if (job.state==="paused" || hasError)
        buttons.append(button(unknown?"重新請求未收到的回覆":"繼續",()=>change("resume",{retryUnknown:unknown}),"rd-primary"));
      else buttons.append(button("暫停",()=>change("pause")));
      buttons.append(button("取消本輪",()=>change("cancel"),"rd-danger"));
    }
    head.append(caption,buttons);
    const log=el("section","","group-log");
    log.setAttribute("aria-label","群組對話");
    const say=(name:string, text:string, own=false)=>{
      const block=el("section","",own?"group-self":"group-answer");
      const speaker=el("div","","rd-inline");
      speaker.append(el("strong",name));
      block.append(speaker,el("p",text));
      log.append(block);
      return {block,speaker};
    };
    const dialog=job.dialogue;
    if (dialog.older) log.append(button("查看更早的訊息",()=>this.desk.select(dialog.older)));
    for (const turn of dialog.turns) {
      const user=say("你",turn.question,true);
      user.speaker.append(button("查看這一輪",()=>this.desk.select(turn.id),"group-link"));
      for (const reply of turn.replies) say(this.desk.name(reply.actor),reply.text);
    }
    const user=say("你",job.topic,true);
    user.speaker.append(el("small",date(job.created)));
    const roster=this.desk.roster();
    for (const step of job.steps.filter((s:Data)=>s.phase==="write")) {
      const name=this.desk.name(step.actor);
      const paused=roster.find(a=>a.id===step.actor)?.paused;
      const pending=paused ? "角色已暫停" : step.state==="running" ? "正在想…" : "等待發言";
      const message=step.result.text || (step.error ? this.desk.describe(step.error) :
        job.state==="cancelled" ? "已取消" : job.state==="paused" ? "已暫停" : pending);
      const {block,speaker}=say(name,message);
      block.dataset.author=step.actor;
      if (step.result.reasoning) block.append(el("small",usageText(step.result.reasoning)));
      if (!step.result.text) block.classList.add("pending");
      if (step.result.earlierOmitted) speaker.append(el("small","依最近幾輪對話回答"));
      const playing=job.steps.filter((s:Data)=>s.phase==="speak" && s.actor===step.actor).at(-1);
      if (playing?.state==="running") {
        const badge=el("small",playing.playing?"朗讀中":"準備語音");
        badge.dataset.playback=playing.playing?"playing":"preparing";
        speaker.append(badge);
      }
      if (playing?.error) speaker.append(el("small",this.desk.describe(playing.error)));
      if (job.state==="completed" && step.result.speech) {
        const replay=button("朗讀",()=>change("readAloud",{step:step.seq}),"group-link");
        replay.setAttribute("aria-label","朗讀 "+name+" 的回覆");
        speaker.append(replay);
      }
    }
    if (hasError) log.append(el("p","有成員無法完成回覆。已保存其他人的進度。","rd-warning"));
    // Keep the focused textarea, IME composition, cursor and speaker choice
    // attached when a model response or a renderer receipt arrives.
    const editable=!job.nextJob && job.state!=="cancelled";
    if (same && editable && prior && this.editor && main.contains(this.editor.node)) {
      main.firstElementChild?.replaceWith(head);
      prior.replaceWith(log);
      this.editor.status(job.state==="completed");
    } else {
      const bottom=el("div","","group-footer");
      if (job.nextJob) bottom.append(button("下一輪",()=>this.desk.select(job.nextJob),"rd-primary"));
      else if (editable) bottom.append(this.composer(job));
      else if (job.parent) bottom.append(button("回到上一輪",()=>this.desk.select(job.parent)));
      else bottom.append(el("small","本次群組對話已取消。"));
      main.replaceChildren(head,log,bottom);
    }
    let follow=!same || atEnd;
    log.scrollTop=follow ? log.scrollHeight : previous;
    log.onscroll=()=>{ follow=log.scrollHeight-log.scrollTop-log.clientHeight<3; };
    this.sizeObserver=new ResizeObserver(()=>{ if (follow) log.scrollTop=log.scrollHeight; });
    this.sizeObserver.observe(log);
  }
}
