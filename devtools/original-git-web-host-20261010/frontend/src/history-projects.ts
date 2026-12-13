import type { HistoryBridge, Identity } from "./owner-bridge";
import type { ChatHistoryPayload, HistorySummary } from "./work-panel/types";

type Folder = { id: string; name: string };
type Snapshot = { revision: number; folders: Folder[]; assignments: Record<string, string> };
type History = ChatHistoryPayload & {identity?: Identity};

function node<K extends keyof HTMLElementTagNameMap>(tag: K, style: string, label = "") {
  const el = document.createElement(tag);
  el.className = style;
  el.textContent = label;
  return el;
}

function action(label: string, title: string, click: () => void) {
  const el = node("button", "project-action", label);
  el.type = "button";
  el.title = title;
  el.setAttribute("aria-label", title);
  el.onclick = click;
  return el;
}

export function historyError(code?: string): string {
  switch (code) {
    case "project_duplicate": return "已有同名專案，請換個名稱。";
    case "invalid_project_name": return "請輸入 1 至 60 個可顯示的字元。";
    case "turn_busy": case "conversation_busy": return "對話仍在處理中，請稍後再試。";
    case "busy_or_unknown_result": return "上一個操作尚未確認，請稍後再試。若持續受阻，請重新啟動 Kuro。";
    case "conversation_not_ready": return "對話服務尚未連線，請等候連線完成。";
    case "stale_context": case "project_changed": return "對話或專案已變更，請重新開啟側欄。";
    default: return "無法確認操作結果，請重新開啟對話紀錄查看。";
  }
}

export class HistoryProjects {
  private data: Snapshot | null = null;
  private expanded = new Set<string>();
  private busy = false;
  private notice = "";

  constructor(private bridge: HistoryBridge, private identity: Identity, private redraw: () => void) {}

  static async read(bridge: HistoryBridge, history: History, redraw: () => void) {
    if (!history.ok || !history.identity) return null;
    const projects = new HistoryProjects(bridge, history.identity, redraw);
    const result = await bridge.historyProjects(history.identity, {action: "list"});
    if (result.ok) {
      projects.data = result;
      const active = result.assignments[history.identity.history];
      if (active) projects.expanded.add(active);
    }
    return projects;
  }

  async fileNew(history: History, folderId: string): Promise<boolean> {
    const next = history.identity;
    if (!this.data || !next?.history || next.history !== history.current_history_uid ||
        next.actor !== this.identity.actor || next.client !== this.identity.client || next.context !== this.identity.context) return false;
    const result = await this.bridge.historyProjects(next, {
      action: "move", revision: this.data.revision, historyUid: next.history, folderId
    });
    return result.ok === true;
  }

  private async change(command: Record<string, string>) {
    if (!this.data || this.busy) return;
    this.busy = true;
    try {
      const result = await this.bridge.historyProjects(this.identity, {...command, revision: this.data.revision});
      if (result.cancelled) return;
      if (result.ok) {
        this.data = result;
        if (result.folderId) this.expanded.add(result.folderId);
        this.notice = "";
      } else this.notice = historyError(result.error);
      this.redraw();
    } finally { this.busy = false; }
  }

  private edit(container: HTMLElement, folder?: Folder) {
    const form = node("form", "project-edit");
    const input = node("input", "history-search");
    input.placeholder = "專案名稱";
    input.setAttribute("aria-label", input.placeholder);
    input.value = folder?.name || "";
    input.maxLength = 60;
    input.required = true;
    const save = node("button", "project-action", folder ? "儲存" : "建立");
    form.append(input, save, action("取消", "取消", this.redraw));
    form.onsubmit = event => {
      event.preventDefault();
      if (!input.value.trim()) { input.focus(); return; }
      const name = input.value.trim();
      void this.change(folder ? {action: "rename", folderId: folder.id, name} : {action: "create", name});
    };
    form.onkeydown = e => { if (e.key === "Escape" && !e.isComposing) this.redraw(); };
    if (folder) form.append(action("移除", "移除專案並保留對話", () =>
      this.change({action: "remove", folderId: folder.id, name: folder.name})));
    container.replaceChildren(form);
    input.select();
  }

  private move(row: HTMLElement, record: HistorySummary, folderId: string) {
    const chooser = node("div", "project-edit");
    const select = node("select", "history-search");
    select.setAttribute("aria-label", "目的專案");
    select.add(new Option("未分類", ""));
    for (const folder of this.data!.folders) select.add(new Option(folder.name, folder.id));
    select.value = folderId;
    chooser.append(select, action("移動", "確認移動", () =>
      this.change({action: "move", historyUid: record.uid, folderId: select.value})),
      action("取消", "取消", this.redraw));
    row.replaceChildren(chooser);
    select.focus();
  }

  render(list: HTMLElement, records: HistorySummary[], query: string,
         makeRow: (record: HistorySummary) => HTMLElement, create: (id: string) => void) {
    const data = this.data;
    if (!data) {
      list.append(node("div", "project-notice", "專案讀取失敗，暫時顯示全部對話。"));
      records.forEach(record => list.append(makeRow(record)));
      return;
    }
    const header = node("div", "project-heading");
    header.append(node("strong", "", "專案"), action("＋ 新增專案", "新增專案", () => this.edit(header)));
    list.append(header);
    if (this.notice) {
      const status = node("div", "project-notice", this.notice);
      status.setAttribute("role", "alert");
      list.append(status);
    }
    const groups = new Map<string, HistorySummary[]>();
    for (const record of records) {
      const key = data.assignments[record.uid] || "";
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key)!.push(record);
    }
    const appendRow = (record: HistorySummary, key: string) => {
      const row = makeRow(record);
      if (data.folders.length) {
        const move = action("移動", "移動對話「" + record.title + "」", () => this.move(row, record, key));
        row.classList.add("project-movable");
        row.insertBefore(move, row.lastChild);
      }
      if (key) row.classList.add("project-child");
      list.append(row);
    };
    for (const folder of data.folders) {
      const rows = groups.get(folder.id) || [];
      if (query && !rows.length && !folder.name.toLowerCase().includes(query)) continue;
      const line = node("div", "project-line");
      const open = !!query || this.expanded.has(folder.id);
      const toggle = action(folder.name, folder.name, () => {
        if (open) this.expanded.delete(folder.id); else this.expanded.add(folder.id);
        this.redraw();
      });
      toggle.classList.add("project-toggle");
      toggle.setAttribute("aria-expanded", String(open));
      toggle.disabled = !!query;
      line.append(toggle, node("span", "project-count", String(rows.length)),
        action("＋", "在「" + folder.name + "」新增對話", () => create(folder.id)),
        action("編輯", "編輯專案「" + folder.name + "」", () => this.edit(line, folder)));
      list.append(line);
      if (open) rows.forEach(record => appendRow(record, folder.id));
    }
    if (data.folders.length) list.append(node("div", "project-heading", "未分類"));
    (groups.get("") || []).forEach(record => appendRow(record, ""));
  }

  matches(record: HistorySummary, query: string) {
    return this.data?.folders.some(folder => folder.id === this.data!.assignments[record.uid] &&
      folder.name.toLowerCase().includes(query));
  }
}
