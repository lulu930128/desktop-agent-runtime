// A workspace command lives until its own signed operation has a known
// outcome. An interrupted bridge reply must not mint a second operation.
type Data = Record<string,any>;
type Phase = "sending" | "checking" | "missing" | "pending" | "offline";
type Entry = {
  action:string; body:Data; phase:Phase; promise:Promise<Data>; resolve:(result:Data)=>void;
};
type Send = (action:string,body:Data)=>Promise<Data>;
const ambiguous = new Set([
  "stale_response", "stale_context", "stale_completion", "bridge_timeout_no_retry",
  "invalid_owner_result", "owner_result_too_large", "read_timeout", "timeout_result_unknown",
]);

export class WorkCommands {
  private requests=new Map<string,Entry>();

  constructor(private send:Send, private changed:()=>void) {}

  get outstanding() {
    return [...this.requests.values()].filter(r=>r.phase!=="sending").map(r=>({
      action:r.action, operation:String(r.body.operation), phase:r.phase,
    }));
  }

  issue(action:string, args:Data):Promise<Data> {
    const key=JSON.stringify([action,args]);
    const active=this.requests.get(key);
    if (active) return active.promise;
    const body={...JSON.parse(key)[1],operation:crypto.randomUUID().replace(/-/g,"")};
    let resolve!:(reply:Data)=>void;
    const promise=new Promise<Data>(done=>{ resolve=done; });
    const entry:Entry={action,body,phase:"sending",promise,resolve};
    this.requests.set(key,entry);
    void this.submit(key,entry);
    return promise;
  }

  private async call(action:string, body:Data) {
    try { return await this.send(action,body); }
    catch { return {ok:false,unknownResult:true} as Data; }
  }

  private settle(key:string, entry:Entry, result:Data) {
    this.requests.delete(key);
    entry.resolve(result);
    this.changed();
  }

  private async submit(key:string, entry:Entry):Promise<void> {
    const result=await this.call(entry.action,entry.body);
    if (result.unknownResult || result.pending || ambiguous.has(result.error)) {
      await this.lookup(key,entry,false);
    } else this.settle(key,entry,result);
  }

  async check(operation:string, resend=false) {
    for (const [key,entry] of this.requests) {
      if (entry.body.operation!==operation || ["checking","sending"].includes(entry.phase)) continue;
      return this.lookup(key,entry,resend && entry.phase==="missing");
    }
  }

  private async lookup(key:string, entry:Entry, resend:boolean):Promise<void> {
    entry.phase="checking";
    this.changed();
    const found=await this.call("receipt",{operation:entry.body.operation});
    if (found.ok && found.found && found.receipt && typeof found.receipt.ok==="boolean") {
      if (!found.receipt.pending) return this.settle(key,entry,found.receipt);
      entry.phase="pending";
    } else if (found.ok && found.found===false) {
      // Only a deliberate retry following an authoritative miss can send
      // again. Re-check, then reuse *both* the exact command and original ID.
      if (resend) {
        entry.phase="sending";
        this.changed();
        return this.submit(key,entry);
      }
      entry.phase="missing";
    } else entry.phase="offline";
    this.changed();
  }
}
