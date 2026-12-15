import type { OwnerTransport } from "./owner-bridge";

const titles = {
  preset:"預設組合", reference_id:"參考音檔", speed_factor:"語速倍率", fragment_interval:"片段尾端靜音（秒）",
  text_split_method:"句子切分", top_k:"候選數量", top_p:"累積機率", temperature:"取樣溫度",
  repetition_penalty:"重複懲罰", seed:"隨機種子（−1 隨機）"
};
const cuts = ["不切分","四片段","約 50 字","句號","英文句號","標點"];
const origins = {engine:"引擎", model:"模型", preset:"組合", caller:"指定"};
const errors = {
  "preview-busy":"對話或播放中，暫時不能試聽。", "preview-unavailable":"桌寵未就緒，無法試聽。",
  voice_busy:"中央服務忙碌，本次未合成。", voice_revision_changed:"設定已變更，請重新讀取。",
  voice_actor_unavailable:"此角色沒有可用的中央聲線。", voice_controls_unavailable:"服務未支援 voice-controls-v1。",
  voice_unavailable:"中央服務或能力資料無法使用。", unknown_voice:"聲線尚未登錄。"
};

export function sameSettings(a:any,b:any) {
  return a === b || (a != null && b != null && Object.keys(a).length === Object.keys(b).length &&
    Object.keys(a).every(key => a[key] === b[key]));
}

export function installVoiceControls(transport: Pick<OwnerTransport,"call"|"on">) {
  const panel = document.createElement("section");
  panel.className = "settings-group voice-controls";
  panel.dataset.ownerVoiceControls = "true";
  function append<K extends keyof HTMLElementTagNameMap>(parent:HTMLElement, tag:K, text="", cls="") {
    const node = document.createElement(tag);
    node.textContent = text; node.className = cls; parent.appendChild(node); return node;
  }
  const heading = append(panel,"h2","角色聲線");
  append(panel,"p","切換對話角色可分別設定。空白欄位沿用組合或模型，試聽不會儲存。儲存後下回合生效。","settings-note");
  const fields = append(panel,"div","","voice-fields");
  const details = append(panel,"details");
  append(details,"summary","固定值與不支援項目");
  const limits = append(details,"p","","settings-note");
  const info = append(panel,"p","","settings-note");
  info.dataset.voiceReceipt = "true";
  const status = append(panel,"p","","settings-note");
  status.dataset.voiceStatus = "true"; status.setAttribute("role","status");
  const actions = append(panel,"div","","playback-actions");
  const buttons:Record<string,HTMLButtonElement> = {};
  const inputs:Record<string,HTMLInputElement|HTMLSelectElement> = {};
  const outputs:Record<string,HTMLElement> = {};
  let generation=0, snapshot:any=null, busy=false, legacy=false, playback:any=null;

  function read() {
    if (legacy) return null;
    const settings = {};
    for (const [key,input] of Object.entries(inputs)) {
      if (!input.validity.valid) throw new Error(key);
      if (input.value !== "") settings[key] = input instanceof HTMLSelectElement ? input.value : input.valueAsNumber;
    }
    return settings;
  }
  function render(message:string) {
    status.textContent = message;
    let valid = !!snapshot, dirty = false;
    try { dirty = valid && !sameSettings(snapshot.settings,read()); } catch { valid=false; }
    for (const input of Object.values(inputs)) input.disabled = busy || !snapshot;
    for (const [key,b] of Object.entries(buttons)) {
      b.disabled = busy || (key !== "reload" && !snapshot) || (key==="save" && !dirty) ||
        (["resolve","preview"].includes(key) && !valid) || (!!playback && key!=="stop");
    }
    buttons.stop.hidden = !playback;
  }
  function receipt(r:any) {
    for (const [key,output] of Object.entries(outputs)) {
      const value = key==="preset" ? r?.preset ?? (r?"無":"未知") :
        key==="reference_id" ? r?.identity?.reference?.id : r?.effective?.[key];
      output.textContent = "有效值 " + (value ?? "未知") + (r?.sources?.[key] ? " · "+origins[r.sources[key]] : "");
    }
    info.textContent = r ? [r.identity.voice, r.language, r.identity.service_version, r.decoder,
      r.actual_seed != null ? "實際種子 "+r.actual_seed+" · 尾端 "+r.tail_frames+" 樣本" : ""].filter(Boolean).join(" · ")
      : "有效值未知，請查詢或試聽。";
  }
  function populate(settings:any) {
    legacy = settings === null;
    for (const [key,input] of Object.entries(inputs)) {
      input.value = String(settings?.[key] ?? "");
      if (key==="speed_factor" && input instanceof HTMLInputElement)
        input.placeholder = legacy ? "舊語速 "+snapshot.legacySpeed : "沿用預設";
    }
    receipt(null);
  }
  function build(s:any) {
    fields.replaceChildren();
    for (const k of Object.keys(inputs)) { delete inputs[k]; delete outputs[k]; }
    const caps = s.capabilities;
    heading.textContent = "角色聲線 · "+s.voice+"（"+s.actor+"）";
    for (const [key,title] of Object.entries(titles)) {
      const spec = key==="preset" ? {enum:Object.keys(caps.presets)} :
        key==="reference_id" ? {enum:[caps.reference]} : caps.fields[key];
      const row = append(fields,"label");
      append(row,"span",title);
      if (!spec) { append(row,"small",key+" · 不支援或未知"); continue; }
      const range = spec.enum ? "" : " · "+spec.minimum+"–"+spec.maximum;
      append(row,"small",key+range+(key in caps.defaults ? " · 模型 "+caps.defaults[key] : ""));
      if (spec.enum) {
        const select = append(row,"select");
        append(select,"option",key==="reference_id" ? "沿用 "+caps.reference : "沿用預設").value="";
        for (const v of spec.enum) append(select,"option",key==="text_split_method"?v+" · "+cuts[Number(v.slice(3))]:v).value=v;
        inputs[key] = select;
      } else {
        const input = append(row,"input");
        input.type="number"; input.step=spec.type==="integer"?"1":"any";
        input.min=String(spec.minimum); input.max=String(spec.maximum); input.placeholder="沿用預設";
        inputs[key]=input;
      }
      const input=inputs[key];
      input.name=key; input.setAttribute("aria-label",title);
      input.oninput=()=>{
        if (legacy && inputs.speed_factor instanceof HTMLInputElement) inputs.speed_factor.placeholder="沿用預設";
        legacy=false; receipt(null);
        render(Object.values(inputs).some(i=>!i.validity.valid)?"請依欄位範圍輸入。":"草稿尚未儲存。");
      };
      outputs[key] = append(row,"small");
    }
    limits.textContent = "固定 · "+Object.entries(caps.fixed).map(([k,v])=>k+"="+v).join("、")+
      "。不支援手動指定 · "+Object.entries(caps.unsupported).map(([k,v])=>k+"（"+v+"）").join("、");
    populate(s.settings); receipt(s.receipt);
  }
  function observe(id:number) {
    setTimeout(async()=>{
      if (id!==generation || !playback) return;
      const p = await transport.call("getPlayback").catch(()=>null);
      if (id!==generation || !playback) return;
      if (p?.ok && p.instanceId===playback.instanceId && p.confUid===snapshot.actor) {
        playback=p;
        if (["starting","playing"].includes(p.preview)) {
          render(p.preview==="starting"?"合成完成，準備播放。":p.volume?"試聽中。":"試聽中，已靜音。");
          observe(id); return;
        }
        playback=null;
        render(({ended:"試聽播放結束。",failed:"試聽播放失敗。",stopped:"已停止試聽。"})[p.preview] || "試聽狀態未知。");
      } else { playback=null; render("無法確認播放結果。"); }
    },250);
  }
  async function run(action:string) {
    const id=++generation;
    busy=true; render(action==="preview"?"正在合成試聽，未儲存。":"處理中…");
    try {
      const method = {save:"updateVoiceControls",resolve:"resolveVoiceControls",preview:"previewVoiceControls",
        stop:"changePlayback",reload:"getVoiceControls"}[action];
      const payload = action==="reload" ? {} : action==="stop" ?
        {action:"stop-preview",revision:playback.revision,instanceId:playback.instanceId} :
        {settings:read(),expectedRevision:snapshot.revision,actor:snapshot.actor};
      const result = await transport.call(method,payload);
      if (id!==generation) return;
      busy=false;
      if (action==="stop") { playback=null; render(result?.ok ? "已停止試聽。" : "無法確認停止結果。"); return; }
      if (!result?.ok || (action!=="reload" && result.actor!==snapshot.actor)) {
        if (action==="reload") {
          snapshot=null; heading.textContent="角色聲線 · "+(result?.voice || "未知");
          fields.replaceChildren(); limits.textContent="未知";
        }
        receipt(result?.receipt);
        render(result?.unknownResult?"結果未知，請重新讀取，不會自動重送。":errors[result?.error] || "無法完成操作，請重新讀取。");
        return;
      }
      if (action==="reload") {
        snapshot=result; build(result);
        render(legacy?"沿用舊設定語速。":Object.keys(result.settings).length?"已讀回角色設定。":"使用中央預設。"); return;
      }
      receipt(result.receipt);
      if (action==="save") {
        if (!result.persisted || !sameSettings(result.settings,payload.settings)) throw new Error();
        snapshot={...snapshot,...result}; render("已儲存並讀回，下回合生效。");
      } else if (action==="preview") {
        playback=result.playback; render("合成完成，確認播放中…"); observe(id);
      } else render("已查詢中央有效值，未儲存。");
    } catch {
      if (id!==generation) return;
      busy=false; playback=null; snapshot=null; receipt(null); render("結果未知，請重新讀取，不會自動重送。");
    }
  }
  for (const [key,label] of Object.entries({resolve:"查詢有效值",preview:"試聽草稿",stop:"停止試聽",save:"儲存聲線",
    reset:"回中央預設",legacy:"沿用舊語速",reload:"重新讀取"})) {
    const button=append(actions,"button",label,"quiet-button");
    buttons[key]=button; button.type="button"; button.dataset.voiceAction=key;
    button.onclick=()=>{
      if (key==="reset" || key==="legacy") {
        populate(key==="reset"?{}:null); render("已重設草稿，儲存後下回合生效。");
      } else void run(key);
    };
  }
  transport.on("onIdentityChange",()=>{
    generation++; busy=false; snapshot=null; playback=null;
    heading.textContent="角色聲線"; fields.replaceChildren(); limits.textContent="";
    receipt(null); render("角色已變更。");
    if (panel.isConnected) void run("reload");
  });
  return ()=>{
    if (document.querySelector(".settings-nav-item.is-active strong")?.textContent!=="語音與感知") return;
    const content=document.querySelector<HTMLElement>(".settings-content");
    if (!content || content.contains(panel)) return;
    content.appendChild(panel);
    if (!snapshot && !busy) void run("reload");
  };
}
