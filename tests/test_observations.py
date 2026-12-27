from unittest import TestCase
from uuid import uuid4
from open_llm_vtuber.agent_workspace.receipts import Receipts, observation_plan, retire_observations


class Observations(TestCase):
    def test_protect_unknown_fault_latest_and_reference(self):
        store=Receipts(":memory:")
        self.addCleanup(store.db.close)
        def record(**extra):
            key=str(uuid4())
            store.claim(key,"a"*64,"ai.deviceAck","a","")
            device=dict(id="desktop", online=True, actual=dict(appearance=dict(agentId="a",scope="actor")),
                        desired=None,state="idle",request="")
            device.update(extra)
            store.save(key,dict(device=device))
            return key
        eligible=record()
        linked=record()
        record(request="control")
        record(state="offline", error="OFFLINE")
        record()
        plan=observation_plan(store.db,["a"],[linked])
        self.assertEqual(list(plan["candidates"]),[eligible])
        self.assertEqual(retire_observations(store.db,["a"],plan["candidates"],[eligible]),0)
        self.assertEqual(retire_observations(store.db,["a"],plan["candidates"]),1)
        self.assertEqual(retire_observations(store.db,["a"],plan["candidates"]),0)
