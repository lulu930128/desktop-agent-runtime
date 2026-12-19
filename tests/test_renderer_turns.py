import unittest
from kuro_launcher.tool_policy_settings import tool_action
from open_llm_vtuber.agent_workspace.turns import capture

class RendererEvents(unittest.TestCase):
    def test_project_labels_and_parallel_status(self):
        for tool,action in {"list_projects":"列出專案資料夾","search_text":"搜尋專案文字","read_files":"批次讀取專案檔案"}.items():
            self.assertEqual(tool_action("project-workspace::"+tool),action)
        row={"text":"第一段🌿","tools":[]}
        def update(key,state):
            capture(row,dict(type="tool_call_status",tool_id=key,tool_name="project-workspace::search_text",status=state))
        update("a","running")
        update("b","running")
        update("a","failed")
        self.assertEqual(row["progress"],"tool")
        update("b","completed")
        self.assertEqual(row["progress"],"generating")
        self.assertEqual([x["id"] for x in row["tools"]],["a","b"])
        self.assertEqual(row["tools"][0]["offset"],5)
        self.assertTrue(all(x["started"] and "?" not in x["label"] for x in row["tools"]))

    def test_archived_tools_use_one_history_scoped_query(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from open_llm_vtuber.agent_workspace.receipts import Receipts
        import uuid
        with TemporaryDirectory() as root:
            store = Receipts(Path(root)/"test.db")
            try:
                for i in range(65):
                    request=str(uuid.uuid4())
                    history="here" if i<64 else "elsewhere"
                    store.claim(request,"s","ai.send","actor",history)
                    store.save(request,{"request":request,"history":history,"progress":"finished",
                        "tools":[{"name":"project-workspace::search_text"}]},"finished")
                statements=[]
                store.db.set_trace_callback(statements.append)
                result=store.turn_metadata("actor","here")
                self.assertEqual(len(statements),1)
                self.assertEqual(len(result),64)
                self.assertTrue(all(v[1][0]["name"]=="project-workspace::search_text" for v in result.values()))
            finally:
                store.db.close()


class RendererPrompt(unittest.IsolatedAsyncioTestCase):
    async def test_size_hint_reaches_only_negotiated_web_provider(self):
        from test_lululab_runtime import WorkspaceTest, uid

        # Use the integration suite's synthetic provider and isolated native Qt host.
        workspace = WorkspaceTest()
        workspace.addCleanup = self.addCleanup
        workspace.addAsyncCleanup = self.addAsyncCleanup
        await workspace.asyncSetUp()
        example = '```agent-html {"display":"expanded","title":"…"}'
        for options in ({"renderer": "web-v1"}, {}):
            receipt = await workspace.api("send", dict(actor="kuro", message="sample", **options), write=True)
            await workspace.finish(receipt)
            prompt = workspace.calls[-1][1]
            self.assertEqual(example in prompt, bool(options))
            if options:
                self.assertIn('width/height "auto" or positive pixels', prompt)
        request = uid()
        await workspace.host._route_message(workspace.qt, "qt", dict(type="text-input",
            client_uid="qt", conf_uid="kuro", context_id=workspace.kuro.qt_history_context_id,
            history_uid=workspace.kuro.history_uid, request_id=request, text="sample"))
        await workspace.finish(dict(id=request, actor="kuro"))
        self.assertNotIn(example, workspace.calls[-1][1])
        self.assertEqual(len(workspace.calls), 3)
