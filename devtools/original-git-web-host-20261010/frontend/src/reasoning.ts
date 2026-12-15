import type {OwnerTransport} from "./owner-bridge";
import type {Actor} from "./agent-desk";
import {el, choice} from "./desk-controls";

export type Capability = {
  auto_policy?:string; status:string; levels:string[]; model:string; default?:string; provider_default?:string;
  preference?:string; revision?:string;
};

function options(cap?:Capability, label="角色預設") {
  const entries:Record<string,string> = {"":cap?.status==="supported" ? label :
    cap?.status==="unsupported" ? "不支援" : "能力未知"};
  if (cap?.auto_policy) entries.auto="Auto（策略）";
  for (const level of cap?.levels || []) {
    entries[level] = level==="on" ? "Thinking 開" : level==="off" ? "Thinking 關" : level;
  }
  return entries;
}

export function usageText(receipt:any) {
  const show=(v:unknown)=>v??"未知";
  if (!receipt?.requests?.length) return "";
  const summary=[receipt.status, show(receipt.elapsed_ms)+" ms", ...(receipt.tools || [])].join(" · ");
  return summary+" / "+receipt.requests.map((r:any)=>
    [r.model, r.status, "要求 "+show(r.requested??r.source), "送出 "+show(r.sent),
     "回報 "+show(r.effective), "輸入 "+show(r.input_tokens), "快取 "+show(r.cached_tokens),
     "輸出 "+show(r.output_tokens), "推理 "+show(r.reasoning_tokens),
     "首字 "+show(r.first_text_ms)+" ms", show(r.elapsed_ms)+" ms",
     "估計 USD "+show(r.estimated_usd)].join(" · ")).join(" / ");
}

export function actorEfforts(actors:Actor[]) {
  const node=el("div","","rd-inline");
  const selects=actors.map(actor=>{
    const label=el("label",actor.name+" 原生推理 ","rd-field");
    const control=choice(actor.name+" 原生推理",options(actor.reasoning),"");
    control.disabled=!actor.reasoning?.levels?.length;
    label.append(control); node.append(label);
    return {id:actor.id, control, label};
  });
  const selected=(ids:string[])=>selects.filter(s=>ids.includes(s.id));
  return {node, show(ids:string[]) { for (const s of selects) s.label.hidden=!ids.includes(s.id); },
    values(ids:string[]) {
      return Object.fromEntries(selected(ids).filter(s=>s.control.value).map(s=>[s.id,s.control.value]));
    }};
}

export function installReasoning(t: OwnerTransport) {
  let cap:Capability|undefined, receipt="", generation=0;
  let root:HTMLElement|undefined;
  const refresh=async()=>{
    const request=++generation;
    cap=undefined;
    receipt="";
    root?.remove();
    const profile=await t.call("getProfile");
    if (request!==generation) return;
    cap=profile.ok ? profile.reasoning : undefined;
    root?.remove(); project();
  };
  function project() {
    const controls=document.querySelector<HTMLElement>(".conversation-controls");
    if (!controls || root?.isConnected) return;
    const label=controls.querySelector("[data-thinking-select]")?.parentElement?.querySelector("span");
    if (label && label.textContent!=="策略") label.textContent="策略";
    const panel=root=el("div","","native-reasoning");
    const defaultLevel=cap?.default ?? cap?.provider_default ?? "未知";
    const role=choice("此角色與模型預設",options(cap,"原設定 · "+defaultLevel),cap?.preference||"");
    const once=choice("本回合原生推理",options(cap),t.effort);
    if (cap?.preference && role.selectedIndex===-1) {
      role.add(new Option("已儲存的選項不可用",cap.preference,false,true));
    }
    const status=el("small",receipt);
    const save=el("button","儲存預設");
    save.type="button";
    once.disabled=!cap?.levels?.length;
    save.disabled=role.disabled=once.disabled && !cap?.preference;
    once.onchange=()=>{ t.effort=once.value; };
    save.onclick=async()=>{
      if (!cap || save.disabled) return;
      const current=cap;
      save.disabled=role.disabled=true;
      const result=await t.call("updateReasoning",{model:current.model,level:role.value,expectedRevision:current.revision});
      if (current!==cap) return;
      if (result.ok) {
        Object.assign(current,result);
        save.disabled=role.disabled=false;
        status.textContent="已儲存，下一回合生效";
      } else {
        status.textContent="設定未確認，請重新讀取";
        const reload=el("button","重新讀取");
        reload.type="button"; reload.onclick=()=>void refresh();
        panel.append(reload);
      }
    };
    const a=el("label","原生推理 · 角色 "); a.append(role);
    const b=el("label","本回合 "); b.append(once);
    panel.append(a,save,b,status);
    controls.after(panel);
  }
  t.on("onIdentityChange",refresh);
  t.on("onEffortReset",()=>{ root?.remove(); project(); });
  t.on("onChatState",state=>{
    const text=usageText(state.modelUsage);
    if (text!==receipt) {
      receipt=text;
      const status=root?.querySelector("small");
      if (status) status.textContent=receipt;
    }
  });
  void refresh();
  return project;
}
