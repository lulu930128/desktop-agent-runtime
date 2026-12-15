import type { OwnerTransport } from "./owner-bridge";
import { ResearchDesk } from "./research-desk";
import { installHistoryReader } from "./history-reader";

export interface Actor {
  id: string; name: string; active: boolean; ready: boolean; paused: boolean; state: string;
  reasoning?: import("./reasoning").Capability;
  model: string; headless: boolean; local: boolean; presentation?: string; visible?: boolean;
  unread: boolean; project: string; working?: number; issue?: string;
}

export function statusOf(agent: Actor): string {
  if (!agent.ready) {
    if (agent.state !== "unavailable") return "連線中";
    switch (agent.issue) {
      case "missing_profile": return "找不到設定";
      case "ambiguous_profile": return "角色 ID 重複";
      case "invalid_persona": return "人格設定錯誤";
      case "invalid_profile": return "角色設定錯誤";
      case "invalid_local_provider": return "本機模型設定錯誤";
      default: return "啟動失敗";
    }
  }
  if (agent.paused) return "已暫停";
  if (["loading", "thinking"].includes(agent.state)) return "思考中";
  if (agent.state === "processing") return "語音處理中";
  if (agent.state === "speaking") return "說話中";
  if (agent.working) return "工作中";
  return agent.unread ? "有新回覆" : "在線";
}

function makeButton(className: string, action: () => void): HTMLButtonElement {
  const node = document.createElement("button");
  node.type = "button";
  node.className = className;
  node.onclick = action;
  return node;
}

const eye = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><path d="M2 12Q12 -2 22 12Q12 26 2 12Z"/><circle cx="12" cy="12" r="3"/><path class="eye-slash" d="m3 3 18 18"/></svg>';

export function installAgentDesk(transport: OwnerTransport): void {
  let agents: Actor[] = [];
  const research = new ResearchDesk(transport, () => agents, statusOf);
  let pending = false;
  let reading = false;
  let queued = false;
  let last: string;
  const browse = installHistoryReader(transport);
  let desk: HTMLDivElement | undefined;
  let nav: HTMLElement;
  let reader: HTMLButtonElement;
  const note = document.createElement("div");
  note.className = "agent-note";
  note.setAttribute("role", "status");
  function render(): void {
    const header = document.querySelector(".chat-header");
    if (!header || !agents.length) return;
    if (!desk || !header.contains(desk)) {
      // Qt WebEngine can retain a detached accessibility subtree when the
      // previous page's controls are reparented into a new chat header.
      desk = document.createElement("div");
      desk.className = "agent-desk";
      nav = document.createElement("nav");
      nav.setAttribute("aria-label", "個別對話與桌面顯示");
      reader = makeButton("open-log", () => {
        const actor = agents.find(item => item.id === transport.identity?.actor);
        if (actor) browse(actor.name);
      });
      reader.dataset.openLog = "";
      reader.setAttribute("aria-haspopup", "dialog");
      reader.textContent = "查閱對話";
      const together = makeButton("open-log", () => research.together());
      together.dataset.groupChat="";
      together.setAttribute("aria-haspopup","dialog");
      together.textContent="一起聊";
      desk.append(nav, together, reader, note);
      header.prepend(desk);
      research.attach(desk);
      last = "";
    }
    reader.disabled = pending || !transport.identity?.history;
    const key = JSON.stringify([agents, pending]);
    if (last === key) return;
    last = key;
    const focused = nav.contains(document.activeElement) ? (document.activeElement as HTMLElement).dataset.action : undefined;
    nav.replaceChildren();
    for (const agent of agents) {
      const row = document.createElement("span");
      row.className = "agent-pair";
      row.classList.toggle("current", agent.active);
      row.classList.toggle("unread", agent.unread);
      row.classList.toggle("offline", !agent.ready || agent.paused);
      const focus = makeButton("agent-focus", () => {
        if (!agent.active) void command("focusAgent", {actor:agent.id});
      });
      focus.dataset.agent = agent.id;
      focus.dataset.action = "focus-" + agent.id;
      focus.setAttribute("aria-pressed", String(agent.active));
      focus.disabled = pending || !agent.ready;
      focus.title = [agent.name, agent.model, agent.local ? "本機模型" : "", agent.project, agent.issue ? statusOf(agent) : ""].filter(Boolean).join(" · ");
      const name = document.createElement("strong");
      name.textContent = agent.name;
      const status = document.createElement("span");
      status.textContent = statusOf(agent);
      focus.append(name, status);
      row.append(focus);
      if (!agent.headless) {
        const visible = Boolean(agent.visible);
        const toggle = makeButton("agent-eye", () => void command("presentAgent", {
          actor:agent.id, visible:!visible, instance:agent.presentation
        }));
        toggle.dataset.showAgent = agent.id;
        toggle.dataset.action = "pet-" + agent.id;
        toggle.disabled = pending || !agent.presentation || agent.visible == null;
        toggle.setAttribute("aria-pressed", String(visible));
        toggle.title = toggle.disabled && !pending ? agent.name + " 的桌面視窗未連線"
          : (visible ? "隱藏 " : "顯示 ") + agent.name + " 的桌寵";
        toggle.setAttribute("aria-label", toggle.title);
        toggle.innerHTML = eye;
        row.append(toggle);
      }
      nav.append(row);
    }
    if (focused) Array.from(nav.querySelectorAll("button")).find(node => node.dataset.action === focused)?.focus({preventScroll:true});
  }

  async function command(method: string, payload: Record<string,unknown>): Promise<void> {
    if (pending) return;
    pending = true;
    note.textContent = "";
    render();
    try {
      const result = await transport.call(method, payload);
      if (!result.ok) {
        note.textContent = result.unknownResult ? "操作結果尚未確認，請先檢查狀態。" :
          ["busy_or_unknown_result","agent_operation_pending","lifecycle_busy"].includes(result.error)
            ? "還有操作在進行，完成後就能切換。"
            : method === "presentAgent" ? "目前無法調整這個桌寵，正在更新狀態。" : "目前無法切換對話，正在更新連線。";
      } else if (Array.isArray(result.agents)) agents = result.agents;
      if (result.ok && method === "focusAgent") document.querySelector<HTMLTextAreaElement>("[data-composer-input]")?.focus();
    } finally {
      pending = false;
      render();
      void read();
    }
  }

  async function read(): Promise<void> {
    if (reading || pending) { queued = true; return; }
    reading = true;
    const result = await transport.call("getAgents");
    if (result.ok && Array.isArray(result.agents) && !pending) {
      agents = result.agents;
      research.count(result.workUnread || 0);
      render();
    }
    reading = false;
    if (queued && !pending) { queued = false; void read(); }
  }

  new MutationObserver(render).observe(document.querySelector("[data-view-root]")!, {childList:true});
  transport.on("onIdentityChange", read);
  transport.on("onAgentStatus", read);
  transport.on("onAgentWork", value => { void read(); research.changed(value); });
  transport.on("onState", read);
  // Active and background turns can change state between host health polls.
  let observed = "";
  transport.on("onChatState", state => {
    const key = JSON.stringify([state.confUid, state.wsConnected, state.aiState]);
    if (key !== observed) { observed = key; void read(); }
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) void read(); });
  void read();
}
