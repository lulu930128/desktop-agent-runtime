import "./life-panel.css";

type Data = Record<string, unknown>;
type Config = { zone:string;start:string;end:string;allDay:boolean;bases:string[];model:string;thinking:string;
  tokens:number;minutes:number;limitTokens:boolean;limitTime:boolean };
type Plan = {id:string;version:number;title:string;at:number;wake:boolean;cancelled:boolean;consumed?:string};
type Experience = {purpose:string;status:string;change?:string;similarity?:number;reflection?:string;
  questionChange?:"same"|"different"|"empty";previousJob?:string;
  categories?:string[];
  decision?:{draft?:boolean;query:boolean;offeredTools?:string[];intent?:string;event?:string;eventAt?:number;eventVersion?:number};
  companion?:string;skipped?:string;evalPerSecond?:number;actions:{tool:string;ok:boolean;reason?:string;replay?:boolean;outcome?:string}[];
  sources:{source:string}[];exchange?:{action:string;subject:string;text:string}};
type Receipt = {via:string;actor:string;job:string;action?:string};
type Thread = {subject:string;status:string;letters:{actor:string;action:string;text:string;at:number;job:string;
  cue?:string;receivedBy?:Receipt;providedTo?:Receipt;responses?:Receipt[];participation?:{tool:string;index:number}}[]};
type Period = {counts:Record<string,number>;latest:Record<string,string>;through:number;periods:number};
type Anchor = {id:string;updated:number};
type Job = {experience?:Experience;id:string;topic:string;outcome:string;state:string;updated:number;due:number;repeatDays:number;reason:string;address:string;planned:number};
type Snapshot = {
  comparison?:Record<"today"|"yesterday"|"week"|"priorWeek",Period>;
  lastActivity?:Anchor;lastSaved?:Anchor;
  pendingUsage?:{id:string;start:number;model:string;ollama_error?:string};
  actor:string;job?:string;config:Config;version:number;enabled:boolean;paused:boolean;globalPaused:boolean;reason:string;unknown?:string;
  sharedLife?:Thread[];history:Job[];missed?:{job:string;stamp:number}[];current?:Job;locked?:{version:number;config:Config};plans:Record<string,Plan>;errors:string[];
  models:{id:string;name:string;provider:string;levels:string[];selectable:boolean;reason?:string}[];
  usage:{tokens:number;spent?:number;activeMs:number;externalMs:number;unknown:number;date:string;
    recent:{tokensPerSecond?:number;model:string;reported?:string;phase:string;id:string;tokens?:number;rejected?:boolean;start:number;version:number}[]};
};
type Port = (actor:string,action:string,body:Data,write:boolean)=>Promise<Data>;
const names:Record<string,string>={kuro_01:"Kuro",yumi_01:"Yuki"};
const labels:Record<string,string>={handoff:"等待原工作完成",first:"首次活動",base:"基礎時間",event:"行事曆回訪",revisit:"自主預約",rest_until:"休息結束",
  cue_queued:"已排入提示",suppressed:"未提示",dnd:"勿擾",muted:"靜音",offline:"離線",background_disabled:"背景通知關閉",mode:"目前模式暫停通知",
  activity:"無稿活動",observe:"觀察",explore:"探索",read:"閱讀",think:"思考",research:"研究",create:"創作",experiment:"實驗",
  organize:"整理",social:"交流",companion:"陪伴",plan:"規劃",proofread:"校稿",unspecified:"活動",
  confirmed:"有行動回執",unknown:"結果未確認",partial:"部分未完成",unfinished:"未完成",idea:"僅有想法",replayed:"僅沿用舊回執",
  unchanged:"文字未變",similar:"文字高度相似",changed:"文字有變動",share:"分享",ask:"提問",invite:"邀請",reply:"回覆",
  later:"延後",accept:"已同意",decline:"婉拒",join:"參與",complete:"確認完成",completed:"雙方確認完成",
  unanswered:"尚無回覆",participating:"已參與",awaiting_confirmation:"待對方確認",purpose_unconfirmed:"目的尚未獲證實",
  draft_rejected:"稿件未通過",decision_rejected:"選擇未通過",model_connection_unavailable:"等候模型連線",
  model_catalog_unavailable:"等候模型清單",model_capability_unavailable:"等候模型能力確認",
  paused:"已暫停",rest:"休息",saved:"完成作品",source_unavailable:"來源暫不可用",context_exceeded:"輸入超限，本期未產生作品",shelve:"擱置",abandon:"放棄",cancelled:"取消",
  tokens:"今日額度已用完",time:"今日時間已用完",window:"等候開窗",catch_up:"合併錯過的時段",chat:"等候聊天結束",
  model_unavailable:"模型不可用，等待重新檢查",activity_space_unavailable:"等候角色磁碟",activity_revision_unavailable:"等候原稿",
  choose:"選擇",write:"寫作",resume:"恢復",queued:"已排程",running:"活動中",blocked:"待處理",finishing:"收尾中",
  invalid_preferences:"請確認模型、時間與額度",base_outside_window:"基礎時間必須在活動窗內",invalid_timezone:"請確認時區名稱",
  life_version_changed:"設定已變動，請更新後再試",finish_receipt_first:"請等目前工作完成回執後再交接",MODEL_UNAVAILABLE:"模型不可用",
  REJECTED:"未儲存，請確認工作進度、時間及模型權限",CONFLICT:"資料已變動，請更新後重試",INVALID:"請確認輸入格式",
  OFFLINE:"主機離線",UNKNOWN:"結果未確認，請核對原操作回執",account_unavailable:"帳戶清單無法取得",not_authorized:"帳戶未開放",
  unknown_capability:"能力未確認",invalid_time:"時間請使用 HH:mm",invalid_plan:"請輸入未來的時間與計畫名稱"};
const label=(key:string)=>labels[key]||key;
const facets:Record<string,string>={rest:"休息",wait:"等待事件",thought:"構思",exchange:"交流",edit:"改檔",
  calculation:"計算",research:"查研",creation:"創作",saved:"保存",replay:"沿用回執",duplicate:"攔截重複",unresolved:"未確認"};
export function activityText(x?:Experience) {
  if(!x)return "";
  const settled=x.actions.filter(a=>!a.replay&&(!a.outcome||["succeeded","failed"].includes(a.outcome)));
  const duplicates=x.actions.filter(a=>a.outcome==="duplicate_stopped").length;
  const facts=x.categories?.map(k=>facets[k]).filter(Boolean).join("、");
  return [(x.categories?"意向 · ":"")+label(x.purpose),x.status===x.purpose?"":label(x.status),
    facts?"紀錄 · "+facts:"",
    settled.length?"工具成功 "+settled.filter(a=>a.ok).length+"/"+settled.length:"",
    duplicates?"攔截重複 "+duplicates+" 次":"",
    x.sources.length?"取得 "+x.sources.length+" 筆來源":"",x.skipped?label(x.skipped):"",
    x.change?label(x.change)+" · 相似度 "+x.similarity+"%":"",
    x.companion?"桌寵提示 "+(x.companion==="queued"?"已排入":label(x.companion)):""].filter(Boolean).join(" · ");
}
const time=(at:number,zone:string)=>new Date(at).toLocaleString("zh-TW",{timeZone:zone,month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
export function waitText(s:Snapshot,x?:Experience){
  const d=x?.decision;
  if(d?.intent!=="wait_event")return "";
  const plan=d.event?s.plans?.[d.event]:undefined;
  const stamp=(at:number)=>time(at,s.config.zone);
  const status=!plan?"計畫未確認":plan.cancelled?"已取消":plan.consumed?"已進入回訪時段":!plan.wake?"不再喚醒":
    d.eventAt!=null&&d.eventAt!==plan.at?"已改期 "+stamp(plan.at):"計畫 "+stamp(plan.at);
  const next=s.enabled&&s.current?.state==="queued"?
    "下次排程 "+stamp(s.current.due)+"（"+label(s.reason)+"）":"";
  return ["等待意向"+(plan?"「"+plan.title+"」":"")+(d.eventAt!=null?" "+stamp(d.eventAt):""),status,next].filter(Boolean).join(" · ");
}
function node<K extends keyof HTMLElementTagNameMap>(tag:K,text="",cls=""){
  const e=document.createElement(tag);e.className=cls;e.textContent=text;return e;
}
function btn(text:string,click:()=>unknown,cls=""){
  const e=node("button",text,cls);e.type="button";e.onclick=()=>void click();return e;
}
function row(...items:(HTMLElement|string)[]){
  const e=node("div","","lf-row");e.append(...items);return e;
}
function field(text:string,input:HTMLElement){
  const e=node("label",text);e.append(input);return e;
}
function input(type:string,value:string|boolean|number){
  const e=node("input");e.type=type;
  if(typeof value==="boolean")e.checked=value;else e.value=String(value);
  return e;
}
function select(items:string[][],value:string){
  const e=node("select");for(const [id,title] of items)e.add(new Option(title,id));e.value=value;return e;
}
function dial(c:Config){
  const box=node("div","","lf-day");
  const pos=(t:string)=>Number(t.slice(0,2))*60+Number(t.slice(3));
  const start=pos(c.start),end=pos(c.end);
  for(let i=0;i<96;i++){
    const minute=i*15;
    const inside=c.allDay||(start<end?minute>=start&&minute<end:minute>=start||minute<end);
    const mark=node("i","",inside?"lf-lit":"");
    const ticks=c.bases.filter(t=>Math.floor(pos(t)/15)===i);
    if(ticks.length){mark.className="lf-tick";mark.title=ticks.join(" · ");}
    box.append(mark);
  }
  const scale=node("div","","lf-scale");
  for(const h of ["00","06","12","18","24"])scale.append(node("span",h));
  const wrap=node("div");wrap.append(box,scale);return wrap;
}

export function lifePanel(host:HTMLElement,call:Port,visit:(actor:string,id?:string)=>void){
  const root=node("section","","lf"),message=node("div","","lf-status"),body=node("div","","lf-body");
  message.setAttribute("role","status");
  host.replaceChildren(root);
  let data:Snapshot[]=[],busy=false,revision=0,filter="",period=7,anchor=new Date();
  const tabs=row(btn("自主生活",overview),btn("角色行事曆",calendar),btn("原有工作",()=>original()),btn("更新",()=>load()));
  root.append(tabs,message,body);
  function original(){
    body.replaceChildren(node("h3","原有工作"),node("p","管理單次、每日或每週自主活動，以及固定研究和討論。"));
    for(const s of data)body.append(row(btn(names[s.actor]+" · 工作清單",()=>visit(s.actor)),node("small",s.enabled?"自主生活已啟用，請先停用再新增自主活動。":"可沿用原有工作")));
  }
  function error(e:unknown){message.textContent=label(e instanceof Error?e.message:"UNKNOWN");}
  async function request(actor:string,action:string,args:Data={},write=false){
    const r=await call(actor,action,args,write);
    if(!r?.ok||r.actor&&r.actor!==actor)throw Error(String(r?.error||"UNKNOWN"));
    return r;
  }
  async function load(after=overview,notice=""){
    const version=++revision;
    message.textContent="正在讀取角色排程…";
    const rows:Snapshot[]=[],errors:string[]=[];
    for(const actor of Object.keys(names)){
      try{const result=await request(actor,"life");
        if(result.actor!==actor)throw Error("IDENTITY");
        rows.push(result as unknown as Snapshot);
      }catch(e){errors.push(names[actor]+" · "+label(e instanceof Error?e.message:"UNKNOWN"));}
      if(version!==revision||!root.parentNode)return;
    }
    data=rows;message.textContent=[notice,...errors].filter(Boolean).join("　");after();
  }
  async function write(s:Snapshot,action:string,args:Data,after=overview){
    if(busy)return;
    busy=true;body.inert=true;tabs.inert=true;message.textContent="等待主機回執…";
    try{
      await request(s.actor,action,args,true);
      await load(after,action==="lifeExport"?"已匯出至角色 Calendar 目錄":"已儲存，已重新讀取排程");
    }catch(e){error(e);}
    finally{busy=false;body.inert=false;tabs.inert=false;}
  }
  function confirmAction(text:string,act:()=>unknown){
    const box=row(node("strong",text),btn("確認",act,"lf-primary"),btn("返回",overview));
    body.replaceChildren(box);
  }
  function overview(){
    const grid=node("div","","lf-grid"),sum=data.reduce((v,s)=>v+s.usage.tokens,0);
    body.replaceChildren(row(node("h3","今日節奏"),node("small",data.length+" 位角色 · 已知用量 "+sum.toLocaleString()+" tokens")),grid);
    for(const s of data){
      const c=s.config,u=s.usage,j=s.current,latest=s.history[0],card=node("section","","lf-card");
      card.dataset.actor=s.actor;
      const status=s.globalPaused?"角色已暫停":s.paused?"生活已暫停":!s.enabled?(s.job?"收尾中":j?"原排程":"未啟用"):s.unknown?"用量待核對":label(j?.state||"");
      const control=(control:string)=>write(s,"lifeControl",{expected:s.version,control,...(control==="acknowledge"?{request:s.unknown}:{})});
      const heading=row(node("h2",names[s.actor]),node("strong",status,"lf-tag"),btn("設定",()=>settings(s),"lf-settings"));
      card.append(heading,node("small",c.zone+"　"+(c.allDay?"全天":c.start+" – "+c.end)),dial(c),node("div",c.bases.join("　"),"lf-bases"));
      if(j)card.append(btn((s.enabled?label(s.reason):"原工作")+"　"+time(j.due,c.zone)+"  ›",()=>visit(s.actor,j.id),"lf-next"));
      else card.append(node("p","尚未安排下一次活動"));
      if(s.lastActivity)card.append(btn("最近活動 · "+time(s.lastActivity.updated,c.zone),()=>visit(s.actor,s.lastActivity!.id)));
      else if(latest)card.append(node("div","上次 · "+time(latest.updated,c.zone)+"　"+label(latest.outcome||latest.state)));
      if(latest?.experience)card.append(node("small",activityText(latest.experience)));
      if(latest?.experience?.decision?.intent==="wait_event")card.append(node("small",waitText(s,latest.experience)));
      const topics=[...new Set(s.history.filter(r=>r.topic&&r.outcome).map(r=>r.topic))].slice(0,2);
      if(topics.length)card.append(node("small","近期關注 · "+topics.reverse().join(" → ")));
      const thread=s.sharedLife?.[0];
      if(thread)card.append(node("small","交流 · "+thread.subject+" · "+label(thread.status)));
      const work=s.history.find(r=>r.address);
      if(s.lastSaved)card.append(btn("最近保存 · "+time(s.lastSaved.updated,c.zone)+(work?.id===s.lastSaved.id?"　"+work.topic:""),()=>visit(s.actor,s.lastSaved!.id)));
      else if(work)card.append(btn("最近作品 · "+work.topic,()=>visit(s.actor,work.id)));
      if(s.comparison)card.append(btn("活動比較 · 今日 "+s.comparison.today.periods+" 輪",()=>compare(s)));
      const bar=node("progress");bar.max=c.tokens;bar.value=u.tokens;bar.setAttribute("aria-label","今日已知用量");
      card.append(row(node("b",u.tokens.toLocaleString()+" / "+c.tokens.toLocaleString()),node("small",c.limitTokens?"軟額度":"僅觀察")),bar,
        node("small","執行 "+(u.activeMs/1000).toFixed(1)+" 秒 · 來源等待 "+(u.externalMs/1000).toFixed(1)+" 秒 · 規劃 "+c.minutes+" 分"),
        node("small","已選　"+(c.model||"尚未選擇")+"　· v"+s.version),
        node("small","實際使用　"+(u.recent[0]?.reported||u.recent[0]?.model||"今日尚無請求")),
        node("small","下次生效　"+(s.enabled?(s.locked?s.locked.config.model+"（本期鎖定）":c.model):"未啟用")));
      if(s.enabled&&!s.models.some(m=>m.id===c.model&&m.selectable)){
        const reason=s.models.find(m=>m.id===c.model)?.reason;
        card.append(node("strong",reason?label(reason):"找不到已選模型，請核對供應商與本機服務。"));
      }
      if(s.errors.length)card.append(node("strong",s.errors.map(label).join(" · ")));
      if(u.unknown)card.append(node("strong",u.unknown+" 筆用量不明，合計未包含這些請求"));
      if(s.unknown&&s.pendingUsage)card.append(node("small","待核對 · "+time(s.pendingUsage.start,c.zone)+" · "+s.pendingUsage.model+" · "+(s.pendingUsage.ollama_error||s.pendingUsage.id)));
      if(s.unknown)card.append(btn("核對用量",()=>confirmAction("請先核對 "+s.unknown+"。允許繼續後，此筆仍標為未知，可能超額。",()=>control("acknowledge"))));
      const actions=row(btn("活動回執",()=>history(s)));
      if(s.enabled)actions.append(btn(s.paused?"恢復":"暫停",()=>control(s.paused?"resume":"pause")),btn("停用",()=>confirmAction("停用 "+names[s.actor]+" 的後續活動，保留作品與紀錄。",()=>control("disable"))));
      if(s.enabled)actions.append(btn("重設額度",()=>confirmAction("從現在重新計算今日可用時間與 tokens，保留原用量。這會增加今天可能使用的額度。",()=>control("reset"))));
      if(u.spent!==undefined&&u.spent!==u.tokens)card.append(node("small","重設後用量 "+u.spent.toLocaleString()+" tokens"));
      card.append(actions);grid.append(card);
    }
  }
  function compare(s:Snapshot){
    const c=s.comparison!;
    body.replaceChildren(row(node("h3",names[s.actor]+" · 活動比較"),btn("返回",overview),btn("活動回執",()=>history(s))),
      node("small","截至 "+time(c.today.through,s.config.zone)+"（今日未完）。各欄比較同期，同一輪可有多種行動。點選數字查看該類最近一筆回執。"));
    const table=node("table");
    const head=node("tr");
    for(const title of ["紀錄","今日","昨日","近七日","前七日"])head.append(node("th",title));
    table.append(head);
    for(const [key,title] of Object.entries(facets)){
      const line=node("tr");line.append(node("th",title));
      for(const period of [c.today,c.yesterday,c.week,c.priorWeek]){
        const cell=node("td"),job=period.latest[key];
        if(job)cell.append(btn(String(period.counts[key]),()=>visit(s.actor,job)));
        else cell.textContent="0";
        line.append(cell);
      }
      table.append(line);
    }
    const scroll=node("div","","lf-comparison");scroll.append(table);
    body.append(scroll,node("small","查研含讀取、搜尋、實驗或文獻回執。計算與改檔分列。創作依已保存的創作稿或已驗證的實驗產物計算。沿用舊回執不計為新行動。"));
  }
  function history(s:Snapshot){
    body.replaceChildren(row(node("h3",names[s.actor]+" · 活動時間軸"),btn("返回",overview)));
    for(const j of s.history){
      const x=j.experience,d=x?.decision;
      const outcome=j.outcome==="saved"&&x?.categories&&!x.categories.includes("saved")?"保存未確認":label(j.outcome||j.state);
      const line=row(btn(time(j.updated,s.config.zone)+"　"+outcome,()=>visit(s.actor,j.id)),
        node("span",j.topic||j.reason||""),node("small",activityText(x)),node("small",j.address||""),node("small",j.planned?j.planned+" 分鐘計畫":""));
      if(d)line.append(node("small",[d.draft===false?"未選寫稿":d.draft?"選擇寫稿":"",
        d.query?"有文獻查詢詞":"無文獻查詢詞",d.offeredTools?"當期可用工具 "+d.offeredTools.length:"工具清單未記錄"].filter(Boolean).join(" · ")));
      if(d?.intent==="wait_event")line.append(node("small",waitText(s,x)));
      if(x?.previousJob&&x.questionChange)line.append(btn(({same:"問題文字相同",different:"問題文字不同",empty:"未留問題"})[x.questionChange]+" · 上次同題",()=>visit(s.actor,x.previousJob)));
      body.append(line);
    }
    for(const thread of s.sharedLife||[]){
      body.append(node("h3",thread.subject+" · "+label(thread.status)));
      for(const m of thread.letters){
        const line=row(node("b",names[m.actor]+" · "+label(m.action)),node("small",time(m.at,s.config.zone)),node("span",m.text));
        if(m.cue)line.append(node("small","提示 · "+(m.cue==="queued"?"已排入":label(m.cue))));
        const context=m.providedTo??(m.receivedBy?.via==="context"?m.receivedBy:undefined);
        const replies=m.responses??(m.receivedBy?.via==="response"?[m.receivedBy]:[]);
        if(context)line.append(btn(names[context.actor]+" · 已提供給本輪，未推定採用",()=>visit(context.actor,context.job)));
        for(const r of replies)line.append(btn(names[r.actor]+" · 有回應"+(r.action?" · "+label(r.action):""),()=>visit(r.actor,r.job)));
        if(m.cue&&!context&&!replies.length)line.append(node("small","本頁尚無收件證據"));
        if(m.participation)line.append(btn("參與回執 · "+m.participation.tool+" #"+(m.participation.index+1),()=>visit(m.actor,m.job)));
        body.append(line);
      }
    }
    body.append(node("h3","今日模型請求"));
    for(const u of s.usage.recent)body.append(row(node("b",time(u.start,s.config.zone)+"　"+label(u.phase)),node("span",u.model+" · v"+u.version+"　"+(u.rejected?"請求遭拒":(u.tokens??"未知")+" tokens")),node("small",u.tokensPerSecond!=null?u.tokensPerSecond+" tokens/s":""),node("small",u.id)));
  }
  function settings(s:Snapshot){
    const c=s.config,form=node("form","","lf-card"),legacy=!s.enabled&&s.current;
    const model=select([["","請選擇模型"],...s.models.map(m=>[m.id,m.provider+" / "+m.name+(m.selectable?"":" · "+label(m.reason||"不可用"))])],c.model);
    for(const [i,m] of s.models.entries())model.options[i+1].disabled=!m.selectable;
    const effort=node("select"),zone=input("text",c.zone),start=input("time",c.start),end=input("time",c.end),all=input("checkbox",c.allDay),
      bases=input("text",c.bases.join(", ")),minutes=input("number",c.minutes),tokens=input("number",c.tokens),
      limitTime=input("checkbox",c.limitTime),limitTokens=input("checkbox",c.limitTokens),first=input("checkbox",false);
    const preview=node("output"),save=btn(legacy?"轉入自主生活":s.enabled?"儲存設定":"儲存並啟用",()=>form.requestSubmit(),"lf-primary");
    const labNote=node("small");
    function levels(){
      const local=model.value.startsWith("ollama:");
      labNote.textContent=local
        ?"地端自主探索 · 推理只用本機 Ollama，離線時等待。可查公開資料，檔案限自己的空間。搜尋詞會送往外部網站。"
        :"選擇 Ollama 可使用地端自主探索。進行中的工作仍沿用原設定。";
      effort.replaceChildren(new Option("模型預設","default"));
      for(const l of s.models.find(m=>m.id===model.value)?.levels||[])effort.add(new Option(l,l));
      if(model.value!==c.model&&model.value.startsWith("ollama:")&&[...effort.options].some(o=>o.value==="off"))effort.value="off";
      if(model.value===c.model&&[...effort.options].some(o=>o.value===c.thinking))effort.value=c.thinking;
    }
    if(!c.model&&s.models.some(m=>m.selectable&&m.id==="ollama:qwen3.5:9b-q4_K_M")){
      model.value="ollama:qwen3.5:9b-q4_K_M";
    }
    levels();model.onchange=levels;
    function config():Config{return {model:model.value,thinking:effort.value,zone:zone.value.trim(),start:start.value,end:end.value,
      allDay:all.checked,bases:bases.value.trim().split(/[,，、\s]+/),minutes:Number(minutes.value),tokens:Number(tokens.value),
      limitTokens:limitTokens.checked,limitTime:limitTime.checked};}
    let count=0;
    async function update(){
      clearTimeout(timer);const gen=++count;save.disabled=true;
      if(!model.value){preview.textContent=s.models.some(m=>m.selectable)?"請先選擇可用模型":"無可用模型，請核對角色權限及提供服務的連線。";return;}
      try{
        const r=await request(s.actor,"lifePreview",{config:config(),first:first.checked});
        if(gen===count){preview.textContent=(s.locked?"目前工作維持原模型 · 新時段參考 ":"下次 ")+time(Number(r.due),zone.value.trim())+" · "+label(String(r.reason));save.disabled=false;}
      }catch(e){if(gen===count)preview.textContent=label(e instanceof Error?e.message:"UNKNOWN");}
    }
    form.onchange=()=>void update();
    let timer=0;
    form.oninput=()=>{save.disabled=true;count++;clearTimeout(timer);timer=window.setTimeout(()=>void update(),300);};
    form.onsubmit=e=>{e.preventDefault();if(!save.disabled)void write(s,"lifeSave",{config:config(),expected:s.version,first:first.checked,...(legacy?{transfer:legacy.id}:{})});};
    form.append(row(node("h3",names[s.actor]+" · 自主生活設定"),btn("返回",overview)),
      node("small","已選 "+(c.model||"尚無")+"　·　"+(s.reason==="model_unavailable"?"更換後從未送出的步驟續接。":"進行中的工作沿用原版本。")),
      row(field("模型",model),field("推理強度",effort)),labNote,node("h4","每日活動窗"),
      row(field("時區",zone),field("開始",start),field("結束（不含）",end),field("全天",all)),
      field("基礎喚醒時間，以逗號分隔",bases),node("h4","時間與用量"),
      row(field("每日規劃（分鐘）",minutes),field("限制實際執行時間",limitTime)),
      row(field("每日 tokens",tokens),field("啟用軟額度",limitTokens)),
      node("small","單段可規劃 15–30 分鐘。軟額度達標後停止新請求，最後一筆可能超額。這不是金額上限。"));
    if(!s.enabled)form.append(field("現在首次活動（窗外等到開窗）",first));
    if(legacy)form.append(node("strong","轉入後將停止原追蹤 · "+time(legacy.due,c.zone)+"　"+(legacy.repeatDays?"每 "+legacy.repeatDays+" 天":"一次")));
    form.append(preview,row(save,btn(legacy?"沿用原排程":"取消",overview)));body.replaceChildren(form);void update();
  }
  function calendar(){
    const zone=Intl.DateTimeFormat().resolvedOptions().timeZone;
    const from=new Date(anchor);from.setHours(0,0,0,0);
    if(period===7)from.setDate(from.getDate()-(from.getDay()+6)%7);
    if(period===30)from.setDate(1);
    const shift=(v:number)=>{const d=new Date(from);if(period===30)d.setMonth(d.getMonth()+v);else d.setDate(d.getDate()+period*v);return d;};
    const until=shift(1),list:{at:number;el:HTMLElement}[]=[];
    const who=select([["","合併檢視"],...data.map(s=>[s.actor,names[s.actor]])],filter);
    who.onchange=()=>{filter=who.value;calendar();};
    body.replaceChildren(row(who,...[1,7,30].map((v,i)=>btn(["日","週","月"][i],()=>{period=v;calendar();},period===v?"lf-primary":""))),
      row(btn("上一期",()=>{anchor=shift(-1);calendar();}),btn("今天",()=>{anchor=new Date();calendar();}),btn("下一期",()=>{anchor=until;calendar();}),
        node("small",from.toLocaleDateString()+" – "+new Date(+until-1).toLocaleDateString()+" · "+zone)));
    for(const s of data.filter(s=>!filter||s.actor===filter)){
      const add=(at:number,text:string,...buttons:HTMLElement[])=>{if(at>=+from&&at<+until)list.push({at,el:row(node("b",time(at,zone)),node("strong",names[s.actor]),node("span",text),...buttons)});};
      const edit=(p?:Plan)=>{
        const title=input("text",p?.title||""),when=input("datetime-local",""),wake=input("checkbox",p?.wake||false);
        if(p){const d=new Date(p.at);when.value=new Date(+d-d.getTimezoneOffset()*60000).toISOString().slice(0,16);}
        const save=()=>{if(!when.value||!title.value.trim()){message.textContent="請輸入計畫及時間";return;}
          void write(s,"lifePlan",{plan:{title:title.value,when:new Date(when.value).toISOString(),wake:wake.checked,...(p?{id:p.id,expected:p.version}:{})}},calendar);};
        body.replaceChildren(node("h3",names[s.actor]+" · 個人計畫"),field("名稱",title),field(zone,when),field("需要喚醒回訪",wake),row(btn("儲存計畫",save,"lf-primary"),btn("返回",calendar)));
      };
      body.append(row(btn("＋ "+names[s.actor]+" 計畫",()=>edit()),btn("匯出 .ics",()=>write(s,"lifeExport",{},calendar))));
      for(const p of Object.values(s.plans)){
        if(p.cancelled){add(p.at,"已取消 · "+p.title);continue;}
        add(p.at,(p.wake?"回訪":"計畫")+" · "+p.title,btn("改期",()=>edit(p)),btn("取消計畫",()=>confirmAction("取消「"+p.title+"」？",()=>write(s,"lifePlan",{plan:{id:p.id,expected:p.version,cancel:true}},calendar))));
      }
      for(const m of s.missed||[])add(m.stamp,"錯過時段 · 合併喚醒",btn("詳情",()=>visit(s.actor,m.job)));
      if(s.current)add(s.current.due,"喚醒 · "+label(s.reason||s.current.state));
      for(const j of s.history)add(j.updated,"實際 · "+label(j.outcome||j.state)+" "+j.topic,btn("詳情",()=>visit(s.actor,j.id)));
    }
    if(!list.length)body.append(node("p","這段時間沒有計畫或活動。"));
    for(const r of list.sort((a,b)=>a.at-b.at))body.append(r.el);
  }
  void load();
}

