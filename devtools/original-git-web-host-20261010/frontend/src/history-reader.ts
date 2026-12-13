import type { OwnerTransport } from "./owner-bridge";

type Entry = {role: string; number: number; timestamp: string; content: string; contextPage: number};
type Page = {page: number; last: number; start: number; end: number; total: number;
  revision: string; changed?: boolean; rows: Entry[]};

/** A local read of the selected conversation. Never replaces the live transcript. */
export function installHistoryReader(owner: OwnerTransport): (actor: string) => void {
  let current: HTMLDialogElement | undefined;
  owner.on("onIdentityChange", () => current?.close());
  return (actor) => {
    if (current?.open || !owner.identity?.history) return;
    const dialog = document.createElement("dialog");
    current = dialog;
    dialog.className = "history-reader";
    dialog.setAttribute("aria-labelledby", "reader-title");
    dialog.innerHTML = `
      <header><h2 id="reader-title"></h2><button data-close>關閉</button></header>
      <form><input type="search" aria-label="搜尋這段對話" placeholder="搜尋這段對話…" autofocus>
        <button type="submit">搜尋</button><button type="button" data-reset>全部訊息</button></form>
      <div class="hr-range"><span role="status" aria-live="polite"></span><button data-back hidden>返回搜尋結果</button></div>
      <section tabindex="0" aria-label="對話內容"></section>
      <footer><button data-oldest>最早</button><button data-older>較早</button>
        <button data-newer>較新</button><button data-latest>最新</button></footer>`;
    const title = dialog.querySelector("h2")!;
    title.textContent = actor + " 的對話紀錄";
    const control = (name: string) => dialog.querySelector<HTMLButtonElement>("[data-" + name + "]")!;
    const input = dialog.querySelector("input")!;
    const list = dialog.querySelector("section")!;
    const status = dialog.querySelector<HTMLElement>("[role=status]")!;
    const back = control("back");
    let revision = "", query = "", page = 0, pending = false;
    const show = async (index: number, search: string, jump = 0) => {
      if (pending) return;
      pending = true;
      status.textContent = "正在讀取…";
      list.setAttribute("aria-busy", "true");
      for (const button of dialog.querySelectorAll<HTMLButtonElement>("button:not([data-close])")) button.disabled = true;
      const result = await owner.call("historyPage", {page: index, query: search, revision});
      if (!dialog.open || current !== dialog) return;
      pending = false;
      dialog.querySelector<HTMLButtonElement>("button[type=submit]")!.disabled = false;
      control("reset").disabled = false;
      list.removeAttribute("aria-busy");
      list.replaceChildren();
      const data: Page = result.page;
      if (!result.ok || !data || data.changed) {
        status.textContent = data?.changed ? "對話已有更新，請重新搜尋或按「全部訊息」。" :
          "目前無法載入紀錄，請稍後再試。";
        back.hidden = true;
        revision = "";
        return;
      }
      revision = data.revision;
      page = data.page;
      query = search;
      status.textContent = data.total ? (search ? "搜尋結果　" : "") + data.start + "–" + data.end +
        " ／ " + data.total + " 則" : search ? "沒有符合的訊息" : "這段對話還沒有訊息";
      for (const entry of data.rows) {
        const row = document.createElement("article");
        row.dataset.entry = String(entry.number);
        const head = document.createElement("div");
        const who = document.createElement("strong");
        who.textContent = entry.role === "event" ? "紀錄" : ["human","user"].includes(entry.role) ? "你" : actor;
        const when = document.createElement("time");
        const date = new Date(entry.timestamp);
        when.textContent = Number.isFinite(date.getTime()) ? date.toLocaleString("zh-TW", {hour12:false}) : "";
        const body = document.createElement("p");
        body.textContent = entry.content;
        head.append(who, when);
        row.append(head, body);
        if (search) {
          const locate = document.createElement("button");
          locate.textContent = "前後文";
          locate.onclick = () => {
            const source = data.page;
            back.onclick = () => { input.value = search; void show(source, search, entry.number); };
            void show(entry.contextPage, "", entry.number);
          };
          head.append(locate);
        }
        list.append(row);
      }
      back.hidden = !(jump && !search);
      back.disabled = false;
      control("oldest").disabled = control("older").disabled = data.page === data.last;
      control("newer").disabled = control("latest").disabled = !data.page;
      const target = list.querySelector<HTMLElement>("[data-entry='" + jump + "']");
      if (target) {
        target.classList.add("located");
        target.scrollIntoView({block:"center"});
      } else list.scrollTop = search || index === -1 ? 0 : list.scrollHeight;
    };
    dialog.querySelector("form")!.onsubmit = event => {
      event.preventDefault();
      if (!pending) { revision = ""; void show(0, input.value.trim()); }
    };
    control("reset").onclick = () => { input.value = ""; revision = ""; void show(0, ""); };
    control("oldest").onclick = () => void show(-1, query);
    control("older").onclick = () => void show(page + 1, query);
    control("newer").onclick = () => void show(page - 1, query);
    control("latest").onclick = () => void show(0, query);
    control("close").onclick = () => dialog.close();
    dialog.onclose = () => { if (current === dialog) current = undefined; dialog.remove(); };
    document.body.append(dialog);
    dialog.showModal();
    void show(0, "");
  };
}
