import { formatDateLabel, levelLabel, sourceLabel, todayItems } from "./canonical-model";
import { reasonLabel, sourceCopy, sourceStatusLabel } from "./owner-presentation";
import type { BriefingData, ViewItem } from "./work-panel/types";

type Source = {
  sourceId: string; enabled?: boolean; availability?: string; connection?: string;
  freshness?: string; evidenceCount?: number | null; itemCount?: number;
  returnedCount?: number; staleItemCount?: number; limitations?: string[];
};
type TodayData = BriefingData & { transportStale?: boolean; canonical?: {
  complete: boolean; generatedAt?: string; sourceOverview?: Source[]; limitations?: string[];
} };

const preference = "kuro.work-panel.source";
const sources = ["japanese_study", "english_study", "mail", "omi", "study"];
const pageSize = 18;

function node<K extends keyof HTMLElementTagNameMap>(tag: K, className = "", text = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function button(label: string, className: string, click: () => void) {
  const b = node("button", className, label);
  b.type = "button";
  b.addEventListener("click", click);
  return b;
}

export function sourceNote(data: TodayData, sourceId: string) {
  const view = data?.canonical;
  if (!data?.ok || data.transportStale) return "讀取失敗，先前的清單尚未重新確認。";
  if (!view) return "正在取得來源狀態…";
  const rows = view.sourceOverview || [];
  if (sourceId === "all") {
    const enabled = rows.filter(r => r.enabled !== false);
    const summary = enabled.filter(r => ["auth_required","missing","offline"].includes(r.availability || "")
      || r.connection === "disconnected").map(r => sourceLabel(r.sourceId) + " " + sourceStatusLabel(r));
    const stale = enabled.reduce((count, r) => count + (r.staleItemCount || 0), 0);
    if (stale) summary.push(`${stale} 筆資料已過期`);
    const time = formatDateLabel(view.generatedAt, true);
    return [time ? `整理於 ${time}` : "", ...summary,
      view.complete ? "" : "詳見來源限制"].filter(Boolean).join(" · ");
  }
  const row = rows.find(r => r.sourceId === sourceId);
  if (!row) return "尚未取得這個來源的狀態。";
  const limits = [...new Set((row.limitations || []).map(reasonLabel))];
  const status = sourceCopy(row);
  return [status, ...limits.filter(label => !status.includes(label))].filter(Boolean).join(" ");
}

export function visibleCount(row: Source | undefined, size: number) {
  if (size) return String(size);
  if (!row || row.sourceId === "omi" || row.enabled === false || row.evidenceCount == null
      || !["available","partial"].includes(row.availability || "")) return "—";
  return "0";
}

/** Core owns membership, ordering and levels. This control only pages the result. */
export class TodaySources {
  private selected = window.localStorage.getItem(preference) || "all";
  private page = 0;

  render(data: TodayData, open: (item: ViewItem) => void) {
    const block = node("section", "sources-block");
    const heading = node("div", "block-heading");
    heading.append(node("h2", "", "來源清單"));
    const filters = node("div", "source-filters");
    const status = node("div", "source-status-line");
    const copy = node("div", "source-status-copy");
    const list = node("div", "source-list");
    const nav = node("nav", "owner-source-pages");
    nav.setAttribute("aria-label", "來源清單分頁");
    status.append(copy, nav);
    block.append(heading, filters, status, list);

    const all = todayItems(data);
    const rows = data?.canonical?.sourceOverview || [];
    const ids = new Set([...rows.map(s => s.sourceId), ...all.map(s => s.source)]);
    const keys = ["all", ...sources.filter(key => ids.has(key)),
      ...[...ids].filter(key => !sources.includes(key) && key !== "calendar" && key !== "all")];
    if (!keys.includes(this.selected)) this.selected = "all";
    const rowFor = (key: string) => rows.find(r => r.sourceId === key);
    const itemsFor = (key: string) => key === "all" ? all : all.filter(i => i.source === key);
    const announce = node("span", "owner-source-range");
    announce.setAttribute("aria-live", "polite");
    const move = (delta: number) => {
      this.page += delta;
      show();
      status.scrollIntoView({block: "nearest"});
      if (document.activeElement === document.body) (delta > 0 ? prev : next).focus({preventScroll: true});
    };
    const prev = button("上一頁", "quiet-button", () => move(-1));
    const next = button("下一頁", "quiet-button", () => move(1));
    nav.append(prev, announce, next);
    const show = () => {
      const key = this.selected;
      const items = itemsFor(key);
      const pages = Math.ceil(items.length / pageSize);
      this.page = Math.max(0, Math.min(this.page, pages - 1));
      const start = this.page * pageSize;
      const stop = Math.min(items.length, start + pageSize);
      const row = rowFor(key);
      copy.textContent = sourceNote(data, key);
      for (const child of Array.from(filters.children) as HTMLElement[]) {
        const chosen = key === child.dataset.sourceId;
        child.setAttribute("aria-pressed", String(chosen));
        child.classList.toggle("is-active", chosen);
      }
      nav.hidden = pages < 2;
      announce.textContent = items.length ? `${start + 1}–${stop} / ${items.length}` : "";
      prev.disabled = this.page === 0;
      next.disabled = this.page + 1 >= pages;
      list.replaceChildren();
      if (!items.length) {
        const empty = node("div", "empty-state");
        empty.append(node("strong", "", row ? sourceStatusLabel(row) : "尚無可顯示的工作項目"));
        list.append(empty);
      }
      for (const item of items.slice(start, stop)) {
        const b = button("", "source-item", () => open(item));
        const info = node("div");
        info.append(node("div", "source-item-title", item.title), node("div", "source-item-meta",
          [sourceLabel(item.source), item.meta || levelLabel(item.level)].join(" · ")));
        b.append(info, node("span", "source-item-arrow", "↗"));
        list.append(b);
      }
    };
    for (const key of keys) {
      const b = button(sourceLabel(key), "source-filter", () => {
        this.selected = key;
        this.page = 0;
        if (sources.includes(key) || key === "all") window.localStorage.setItem(preference, key);
        show();
      });
      b.dataset.sourceId = key;
      const count = key === "all" ? (data?.canonical ? String(all.length) : "—")
        : visibleCount(rowFor(key), itemsFor(key).length);
      b.append(node("small", "", count));
      filters.append(b);
    }
    show();
    return block;
  }
}
