import type { WorkPanelBridge } from "./work-panel/types";

export type Identity = {client: string; actor: string; history: string; context: string; revision: number};
type RecordValue = Record<string, unknown>;
export type Port = {submit(raw: string): void; response: {connect(cb: (raw: string) => void): void}; event: {connect(cb: (raw: string) => void): void}};
const contract = "kuro.qt.work.v1";
const failure = (error: string, unknownResult = false) => ({ok: false, error, unknownResult, retry: false});
const same = (a: Identity | null, b: Identity | null) => !!a && !!b && ["client", "actor", "history", "context", "revision"].every(k => a[k as keyof Identity] === b[k as keyof Identity]);
function validIdentity(v: unknown): v is Identity {
  if (!v || typeof v !== "object") return false;
  const row = v as RecordValue;
  return ["client", "actor", "history", "context"].every(k => typeof row[k] === "string") && Number.isSafeInteger(row.revision);
}

export class OwnerTransport {
  identity: Identity | null = null;
  effort = "";
  workspaceRequest = "";
  private sequence = 0;
  private session = crypto.randomUUID();
  private pending = new Map<string, {expected: Identity | null; method: string; done(value: RecordValue): void; timer: ReturnType<typeof setTimeout>}>();
  private listeners = new Map<string, Set<(v: any) => void>>();
  private lastData: RecordValue | null = null;
  constructor(private port: Port, private timeout = 25000) {
    port.response.connect(raw => this.response(raw));
    port.event.connect(raw => this.event(raw));
  }
  on(name: string, callback: (v: any) => void): () => void {
    const set = this.listeners.get(name) || new Set(); set.add(callback); this.listeners.set(name, set);
    return () => { set.delete(callback); };
  }
  notify(name: string, value: unknown): void {
    for (const callback of this.listeners.get(name) || []) callback(value);
  }
  private adoptIdentity(identity: Identity): void {
    const changed = !same(this.identity, identity);
    this.identity = identity;
    if (changed) {
      this.lastData = null;
      this.effort = "";
      this.workspaceRequest = "";
      this.notify("onIdentityChange", identity);
    }
  }
  async hello(): Promise<void> {
    const result = await this.call("hello");
    if (!result.ok || !this.identity) throw new Error("Qt owner handshake failed");
  }
  call(method: string, payload: RecordValue = {}): Promise<any> {
    if (!this.identity && method !== "hello") return Promise.resolve(failure("owner_not_ready"));
    const id = `web-${this.session}-${++this.sequence}`;
    const expected = this.identity ? {...this.identity} : null;
    return new Promise(done => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        done(failure("bridge_timeout_no_retry", !method.startsWith("get") && method !== "hello"));
      }, method === "previewVoiceControls" ? 210000 : method === "applyProfile" ? 100000 : method === "schedule" && payload.action === "calendar" ? 95000 : this.timeout);
      this.pending.set(id, {expected, method, done, timer});
      this.port.submit(JSON.stringify({contract, id, expected, method, payload}));
    });
  }
  private response(raw: string): void {
    let reply: any;
    try { reply = JSON.parse(raw); } catch { return; }
    const item = this.pending.get(reply?.id);
    if (!item || reply.contract !== contract || !validIdentity(reply.identity)) return;
    if (item.method !== "hello" && !same(reply.expected, item.expected)) return;
    clearTimeout(item.timer); this.pending.delete(reply.id);
    // A late reply cannot roll the identity backward after an event changed it.
    if (this.identity && reply.identity.revision < this.identity.revision) {
      item.done(failure("stale_response", reply.result?.unknownResult === true)); return;
    }
    const transitions = ["hello", "selectHistory", "createHistory", "deleteHistory", "applyProfile", "focusAgent"];
    if (item.method === "sendText" && !item.expected?.history && reply.result?.createdHistory === true &&
        ["actor", "client", "context"].every(key => reply.identity[key] === item.expected?.[key as keyof Identity])) transitions.push("sendText");
    if (item.method === "getHistories" && !item.expected?.history && reply.result?.historyUid === reply.identity.history &&
        ["actor", "client", "context"].every(key => reply.identity[key] === item.expected?.[key as keyof Identity])) transitions.push("getHistories");
    if (!transitions.includes(item.method) && !same(reply.identity, item.expected)) {
      item.done(failure("stale_context", reply.result?.unknownResult === true)); return;
    }
    let result = reply.result;
    if (!result || typeof result !== "object" || typeof result.ok !== "boolean") {
      item.done(failure("invalid_owner_result")); return;
    }
    try {
      this.adoptIdentity(reply.identity);
      if (item.method === "getData") {
        if (result.ok) this.lastData = result;
        else if (this.lastData) result = {...this.lastData, ...result, transportStale: true};
        for (const callback of this.listeners.get("onData") || []) callback(result);
      }
      if (item.method === "getState") {
        for (const callback of this.listeners.get("onState") || []) callback(result);
      }
    } finally {
      // A presentation exception remains observable, but cannot orphan a
      // validated owner reply after its timeout and pending entry were removed.
      item.done(result);
    }
  }
  private event(raw: string): void {
    let event: any;
    try { event = JSON.parse(raw); } catch { return; }
    if (event?.contract !== contract || !validIdentity(event.identity) || !["onState", "onData", "onChatState", "onWindowState", "onAgentWork", "onAgentStatus", "onWorkspaceChange"].includes(event.name)) return;
    if (this.identity && event.identity.revision < this.identity.revision) return;
    this.adoptIdentity(event.identity);
    if (event.name === "onData") {
      if (event.value?.ok) this.lastData = event.value;
      else if (this.lastData) event.value = {...this.lastData, ...event.value, transportStale: true};
    }
    for (const callback of this.listeners.get(event.name) || []) callback(event.value);
  }
}

export function attachmentError(values: any[]): string | null {
  if (!Array.isArray(values) || values.length > 6) return "attachments_limit";
  const kinds: Record<string, string> = {"image/png":"image", "image/jpeg":"image", "image/webp":"image",
    "text/plain":"text", "application/pdf":"binary", "audio/wav":"audio", "audio/x-wav":"audio"};
  let total = 0;
  for (const item of values) {
    if (!item || kinds[item.mime_type] !== item.kind) return "attachment_type_unsupported";
    if (!Number.isSafeInteger(item.size) || item.size <= 0 || item.size > 4 * 1024 * 1024) return "attachment_size";
    if (typeof item.data !== "string" || !item.data.startsWith(`data:${item.mime_type};base64,`)) return "attachment_data_url";
    total += item.size;
  }
  return total > 8 * 1024 * 1024 ? "attachments_total_limit" : null;
}

export function presentationControl(action: string, payload: RecordValue): RecordValue | null {
  // The immutable renderer sends presentation hints. Only IDs cross to the
  // canonical owner, which regenerates outfit parameters and expression presets.
  const keys = Object.keys(payload);
  if (action === "set-outfit") {
    if (keys.some(key => !["outfitId", "parameterId", "value"].includes(key))) return null;
    if (keys.length === 1 && typeof payload.outfitId === "string" && payload.outfitId) return {outfitId: payload.outfitId};
    if (!["normal", "hoodie"].includes(String(payload.outfitId))) return null;
    if (payload.parameterId !== undefined && payload.parameterId !== "Param10") return null;
    if (payload.value !== undefined && payload.value !== (payload.outfitId === "hoodie" ? 1 : 0)) return null;
    return {outfitId: payload.outfitId};
  }
  if (action === "set-expression") {
    if (keys.some(key => !["expressionId", "expressionLabel", "parameters"].includes(key))) return null;
    if (typeof payload.expressionId !== "string" || !payload.expressionId) return null;
    return {expressionId: payload.expressionId};
  }
  return payload;
}

export function createHistoryListReader(t: OwnerTransport, readyTimeout = 30000): (historyUid?: string) => Promise<any> {
  let inflight: Promise<any> | null = null;
  let generation = 0;
  let readiness = "";
  let wake: (() => void) | null = null;
  const changed = () => { generation++; wake?.(); };
  t.on("onIdentityChange", changed);
  t.on("onChatState", state => {
    const next = JSON.stringify([state.wsConnected, state.historyReady]);
    if (next !== readiness) { readiness = next; changed(); }
  });
  return (historyUid = "") => {
    if (inflight) return inflight;
    const deadline = Date.now() + readyTimeout;
    t.notify("onHistoryReadState", {state: "loading"});
    inflight = (async () => {
      for (;;) {
        const expected = generation;
        const result = await t.call("getHistories", {historyUid});
        // A context/readiness event can precede completion of an older read.
        // Serialize the next read; never publish the older list or its error.
        if (expected !== generation) {
          if (Date.now() >= deadline) throw new Error("history_ready_timeout");
          continue;
        }
        if (result?.ok === true) {
          if (!Array.isArray(result.histories)) throw new Error("history_list_invalid");
          t.notify("onHistoryReadState", {state: "ready"});
          return result;
        }
        if (!["conversation_not_ready", "owner_not_ready"].includes(result?.error))
          throw new Error(result?.error || "history_list_failed");
        await new Promise<void>((resolve, reject) => {
          const remaining = deadline - Date.now();
          if (remaining <= 0) { reject(new Error("history_ready_timeout")); return; }
          const timer = setTimeout(() => { wake = null; reject(new Error("history_ready_timeout")); }, remaining);
          wake = () => { clearTimeout(timer); wake = null; resolve(); };
          if (expected !== generation) wake();
        });
      }
    })().catch(error => {
      t.notify("onHistoryReadState", {state: "failed"});
      // The immutable renderer falls back to getChatHistory on ok:false.
      // Reject instead: a current transcript is never an authoritative list.
      throw error;
    }).finally(() => { inflight = null; });
    return inflight;
  };
}

export type HistoryBridge = WorkPanelBridge & {
  historyProjects(expected: Identity, payload: RecordValue): Promise<any>;
  onWorkspaceHistory(callback: (value: any) => void): void;
  readAloud(messageId: string): void;
};

export function makeOwnerBridge(t: OwnerTransport): HistoryBridge {
  const call = (method: string, payload: RecordValue = {}) => t.call(method, payload);
  const getHistories = createHistoryListReader(t);
  async function submit(method:string, payload:RecordValue) {
    const level = t.effort;
    const scope = t.identity;
    const result = await call(method, level ? {...payload, reasoning_effort:level} : payload);
    if (result.ok && result.request && (same(scope,t.identity) || result.createdHistory))
      t.notify("onWorkspaceSubmitted",result.request);
    if (level && (result.ok || result.unknownResult) && same(scope,t.identity) && level === t.effort) {
      t.effort = "";
      t.notify("onEffortReset", null);
    }
    return result;
  }
  let notifications: any = null;
  let noticeRead = 0;
  t.on("onIdentityChange", () => {
    noticeRead++;
    notifications = null;
    t.notify("onNotificationCapability", null);
  });
  return {
    schedule: async (action, payload = {}) => {
      if (action === "notification-action") {
        if (notifications?.consumerWriteContract !== "kuro.core.notification-command.v1")
          return failure("notification_write_contract_unavailable");
        const expectedRevision = payload.action === "preferences" ? notifications.preferencesRevision
          : notifications.items?.find((row: any) => row.id === payload.id)?.revision;
        if (typeof expectedRevision !== "string") return failure("read_notification_before_confirming");
        payload = {...payload, expectedRevision, idempotencyKey: crypto.randomUUID()};
      }
      if (action === "notifications") {
        const {noticePages = 1, ...query} = payload;
        const generation = ++noticeRead;
        let page = await call("schedule", {action, payload:query});
        const rows = new Map<string, any>();
        for (let n=1; page.ok && generation === noticeRead; n++) {
          for (const row of page.items || []) if (!rows.has(row.id)) rows.set(row.id,row);
          if (!page.hasMore || n >= Number(noticePages)) break;
          if (!page.nextCursor || !page.items?.length) {page = failure("notification_page_incomplete"); break;}
          page = await call("schedule", {action,payload:{cursor:page.nextCursor}});
        }
        if (generation !== noticeRead) return failure("stale_context");
        notifications = page.ok ? {...page,items:[...rows.values()]} : null;
        t.notify("onNotificationCapability", notifications);
        return notifications || page;
      }
      const result = await call("schedule", {action, payload});
      if (action === "notification-action") { noticeRead++; notifications = null; } // Re-read; never retry unknown.
      return result;
    },
    getState: () => call("getState"), getData: () => call("getData"),
    getChatState: () => call("getChatState"), getChatHistory: () => call("getChatHistory"),
    getProfile: () => call("getProfile"), applyProfile: payload => call("applyProfile", payload),
    getHistories,
    onWorkspaceHistory: cb => { t.on("onWorkspaceHistory", cb); },
    readAloud: messageId => t.notify("onReadAloud", messageId),
    historyProjects: (expected, payload) => same(expected, t.identity)
      ? call("historyProjects", payload) : Promise.resolve(failure("stale_context")),
    createHistory: () => call("createHistory"), selectHistory: historyUid => call("selectHistory", {historyUid}),
    deleteHistory: (historyUid, historyTitle = "") => call("deleteHistory", {historyUid, historyTitle}),
    getMemories: () => call("getMemories"), memoryAction: (action, payload = {}) => call("memoryAction", {action, payload}),
    getTools: () => call("getTools"), sendText: (text, attachments) => {
      if (t.workspaceRequest) return Promise.resolve(failure("這段對話仍有工作進行中，請等候回執。"));
      const rejected = attachmentError(attachments);
      return rejected ? Promise.resolve(failure(rejected)) : submit("sendText", {text, attachments});
    },
    refreshMail: () => call("refreshMail"), getMailMessage: messageId => call("getMailMessage", {messageId}),
    control: (action, payload = {}) => {
      if (action==="interrupt" && t.workspaceRequest) {
        return call("workspace",{op:"stop",id:crypto.randomUUID(),
          args:{actor:t.identity.actor,request:t.workspaceRequest}});
      }
      const prepared = presentationControl(action, payload);
      return prepared === null ? Promise.resolve(failure("presentation_payload_invalid")) : (action === "mic-submit" ? submit : call)("control", {action, payload: prepared});
    },
    closeWindow: () => { void call("closeWindow"); }, minimizeWindow: () => { void call("minimizeWindow"); },
    toggleMaximizeWindow: () => { void call("toggleMaximizeWindow"); },
    onState: cb => t.on("onState", cb), onData: cb => t.on("onData", cb), onChatState: cb => t.on("onChatState", cb)
  };
}
