// Calendar dates are civil days. Timed intervals are half-open instants in the view zone.
export function plus(day:string,n:number) {
  const d=new Date(day+"T12:00:00Z");
  d.setUTCDate(d.getUTCDate()+n);
  return d.toISOString().slice(0,10);
}
export function monthStart(day:string,delta=0) {
  const d=new Date(day.slice(0,7)+"-01T12:00:00Z");
  d.setUTCMonth(d.getUTCMonth()+delta);
  return d.toISOString().slice(0,10);
}
export function grid(month:string) {
  const first=monthStart(month), next=monthStart(first,1);
  const start=plus(first,-new Date(first).getUTCDay());
  const end=plus(next,(7-new Date(next).getUTCDay())%7);
  return {start,end:end<plus(start,35)?plus(start,35):end};
}

type Page<T>={ok:boolean;items?:T[];version?:string;instanceId?:string;startDate?:string;
  endDateExclusive?:string;timezone?:string;hasMore?:boolean;nextOffset?:number|null;total?:number;
  coverage?:string;pageIssue?:string};

// Publish only rows from one query and snapshot. On sustained churn leave a visible
// incomplete result and let normal polling continue, without a total row ceiling.
export async function readMonth<T>(query:{start:string;end:string;timezone:string},
  read:(offset:number)=>Promise<Page<T>>,current:()=>boolean):Promise<Page<T>> {
  let retried=false;
  for (;;) {
    const items:T[]=[];
    let first:Page<T>|undefined;
    const partial=(pageIssue:string):Page<T>=>({...first,ok:!!first,items,coverage:"incomplete",pageIssue});
    for (;;) {
      const page=await read(items.length);
      if(!current()) return {ok:false};
      if(!page.ok || !Array.isArray(page.items) || !page.version ||
         page.startDate!==query.start || page.endDateExclusive!==query.end || page.timezone!==query.timezone)
        return partial("讀取中斷，部分日期尚未確認");
      if(first && (first.version!==page.version || first.instanceId!==page.instanceId ||
          first.total!==page.total || first.coverage!==page.coverage)){
        if(retried)return partial("讀取期間資料持續更新，稍後自動重讀");
        retried=true;
        break;
      }
      first ??= page;
      items.push(...page.items);
      if(page.hasMore===false){
        if(page.total!==items.length)return partial("筆數尚未核對完成");
        return {...page,items};
      }
      if(!page.hasMore || !page.items.length || page.nextOffset!==items.length)
        return partial("分頁尚未完成，稍後自動重讀");
    }
  }
}

type EventRow={id:string;state:string;item:{kind:string;title:string;allDay:boolean;
  start?:string;end?:string;due?:string;google?:unknown}};
export type Slot<T>={entry:T;first:string;last:string;time:string;band:boolean};
export function partition<T extends EventRow>(items:T[],zone:string,start:string,end:string){
  const fmt=new Intl.DateTimeFormat("sv-SE",{timeZone:zone,year:"numeric",month:"2-digit",
    day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
  const slots:Slot<T>[]=[],tasks:T[]=[],outside:T[]=[];
  let invalid=false;
  for(const entry of items){
    const i=entry.item, deadline=i.kind==="deadline", value=deadline?i.due:i.start;
    if(deadline && (!value || i.allDay)){tasks.push(entry);continue;}
    if(!value || !Number.isFinite(Date.parse(value))){outside.push(entry);invalid=true;continue;}
    const at=Date.parse(value),finish=Date.parse(i.end||value);
    const wall=i.allDay?value:fmt.format(at);
    const first=wall.slice(0,10);
    const last=deadline || !(finish>at)?first:i.allDay?plus(i.end!,-1):fmt.format(finish-1).slice(0,10);
    if(last<start || first>=end){outside.push(entry);continue;}
    slots.push({entry,first,last,time:i.allDay?"全天":wall.slice(11,16),band:i.allDay||first!==last});
  }
  slots.sort((a,b)=>Number(b.band)-Number(a.band)||a.first.localeCompare(b.first)||a.time.localeCompare(b.time));
  return {slots,tasks,outside,invalid};
}

function button(text:string,cls:string,label:string){
  const b=document.createElement("button");
  b.type="button";b.className=cls;b.textContent=text;b.setAttribute("aria-label",label);
  return b;
}
export function monthGrid<T extends EventRow>(month:string,today:string,selected:string,
  slots:Slot<T>[],complete:boolean,select:(date:string,id?:string)=>void){
  const root=document.createElement("div");root.className="km-grid";
  const labels=document.createElement("div");labels.className="km-labels";
  for(const day of "日一二三四五六"){
    const node=document.createElement("span");node.textContent=day;labels.append(node);
  }
  root.append(labels);
  const {start,end}=grid(month);
  for(let week=start;week<end;week=plus(week,7)){
    const row=document.createElement("div");row.className="km-week";
    const dates=Array.from({length:7},(_,i)=>plus(week,i));
    const hidden=dates.map(()=>0),counts=dates.map(()=>0);
    const lanes=[0,0];
    for(const slot of slots){
      if(slot.last<week || slot.first>dates[6])continue;
      const from=slot.first<week?0:dates.indexOf(slot.first);
      const to=slot.last>dates[6]?6:dates.indexOf(slot.last);
      // Bands have priority, but only reserve columns they actually occupy.
      const mask=((1<<(to-from+1))-1)<<from;
      const lane=lanes.findIndex(used=>(used&mask)===0);
      for(let i=from;i<=to;i++){counts[i]++;if(lane<0)hidden[i]++;}
      if(lane<0)continue;
      lanes[lane]|=mask;
      const {entry}=slot;
      const text=(slot.first<week?"續 · ":slot.time+" ")+entry.item.title;
      const b=button(text,"km-slot",dates[from]+" "+text);
      const clock=document.createElement("span"),title=document.createElement("span");
      clock.textContent=slot.first<week?"續":slot.time;title.textContent=entry.item.title;
      b.replaceChildren(clock," ",title);
      b.title=text;b.dataset.key="event:"+week+":"+entry.id;
      b.classList.toggle("band",slot.band);
      b.classList.toggle("local",!entry.item.google);
      b.classList.toggle("done",entry.state!=="pending");
      b.classList.toggle("before",slot.first<week);b.classList.toggle("after",slot.last>dates[6]);
      b.style.gridArea=(lane+2)+" / "+(from+1)+" / auto / "+(to+2);
      b.onclick=e=>{
        const rect=b.getBoundingClientRect();
        const col=e.detail?Math.max(from,Math.min(to,from+Math.floor((e.clientX-rect.left)*(to-from+1)/rect.width))):
          selected>=dates[from]&&selected<=dates[to]?dates.indexOf(selected):from;
        select(dates[col],entry.id);
      };
      row.append(b);
    }
    const days=document.createDocumentFragment();
    dates.forEach((day,i)=>{
      const b=button(String(+day.slice(-2)),"km-day",day+"，"+counts[i]+" 筆"+(complete?"":"，資料待確認"));
      b.dataset.day=day;b.dataset.key="day:"+day;
      b.classList.toggle("adjacent",day.slice(0,7)!==month.slice(0,7));
      b.setAttribute("aria-pressed",String(day===selected));
      if(day===today)b.setAttribute("aria-current","date");
      const number=document.createElement("span");number.textContent=b.textContent;b.replaceChildren(number);
      b.style.gridArea="1 / "+(i+1)+" / 5 / "+(i+2);
      b.onclick=()=>select(day);
      b.onkeydown=e=>{
        const delta:Record<string,number>={ArrowLeft:-1,ArrowRight:1,ArrowUp:-7,ArrowDown:7};
        if(e.key in delta){
          const target=root.querySelector<HTMLElement>('[data-day="'+plus(day,delta[e.key])+'"]');
          if(target){e.preventDefault();target.focus();}
        }
      };
      days.append(b);
      if(hidden[i]){
        const more=button("還有 "+hidden[i]+" 筆","km-more",day+" 還有 "+hidden[i]+" 筆，查看全部");
        const compact=document.createElement("span");compact.textContent="+"+hidden[i];
        const full=document.createElement("span");full.textContent=more.textContent;more.replaceChildren(full,compact);
        more.dataset.key="more:"+day;
        more.style.gridArea="4 / "+(i+1);more.onclick=()=>select(day);row.append(more);
      }
    });
    row.prepend(days);
    root.append(row);
  }
  return root;
}

/** Compact display only. Preserve provider values in the editor and expanded details. */
export function displayTime(item:EventRow["item"],zone:string,selected?:string){
  const due=item.kind==="deadline",start=due?item.due:item.start;
  if(!start)return "未指定時間";
  if(item.allDay){
    if(due)return "期限 "+start;
    const last=item.end&&item.end>start?plus(item.end,-1):start;
    if(start!==last)return start+" 至 "+last+" · 全天";
    return start===selected?"全天":start+" · 全天";
  }
  const fmt=new Intl.DateTimeFormat("sv-SE",{timeZone:zone,year:"numeric",month:"2-digit",day:"2-digit",
    hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
  const wall=(value:string)=>Number.isFinite(Date.parse(value))?fmt.format(Date.parse(value)):value;
  const a=wall(start),b=item.end?wall(item.end):"";
  const date=a.slice(0,10),short=date===selected?a.slice(11):a;
  if(due)return "期限 "+short;
  if(!b)return short;
  return date===b.slice(0,10)?short+"–"+b.slice(11):a+" 至 "+b;
}
