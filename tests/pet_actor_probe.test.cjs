const test = require("node:test");
const assert = require("node:assert/strict");
const {once} = require("node:events");
const {startControlServer} = require("../pet-electron/src/main-process/control-server");

test("focused status includes the other hidden actor and bounds a stalled renderer", async t => {
  const actors = new Map();
  let slow = false;
  for (const id of ["a", "b"]) {
    actors.set(id, {
      getShellStatus: () => ({agentId:id, presentationInstance:id, instanceId:"test",
        appearance:{scale:100}, petWindowPolicy:{visible:false}}),
      readRendererStatus: async () => {
        if (slow && id === "b") return new Promise(() => {});
        return {available:true, wsConnected:id==="a", currentOutfitId:id,
          currentExpressionId:"smile", playback:{applied:true, confUid:id, volume:id==="a"?10:75},
          privateText:"never export"};
      }
    });
  }
  const server = startControlServer({host:"127.0.0.1", port:0, log:()=>{},
    resolveAgent:id=>actors.get(id), agentSummary:()=>Array.from(actors.keys(),agentId=>
      ({agentId,presentationInstance:agentId,visible:false}))});
  t.after(()=>{server.closeAllConnections();server.close()});
  await once(server,"listening");
  const read = async () => (await fetch("http://127.0.0.1:"+server.address().port+"/status?agent_id=a",
    {signal:AbortSignal.timeout(800)})).json();
  const {agents} = await read();
  assert.equal(agents[1].renderer.currentOutfitId,"b");
  assert.equal(agents[1].renderer.playback.volume,75);
  assert.equal(agents[1].renderer.wsConnected,false);
  assert(!JSON.stringify(agents).includes("never export"));
  slow = true;
  const result = await read();
  assert.equal(result.agents[1].renderer.available,false);
  assert.equal(result.agents[0].renderer.available,true);
});
