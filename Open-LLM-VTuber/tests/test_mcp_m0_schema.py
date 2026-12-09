import copy
import unittest
from unittest.mock import AsyncMock
from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
from open_llm_vtuber.mcpp.types import FormattedTool
from open_llm_vtuber.mcpp.tool_schema import provider_schema, validate_arguments, schema_digest, SchemaError


class WorkspaceSpawnTests(unittest.TestCase):
    def test_owner_scope_reloaded_without_merging_legacy_or_http_settings(self):
        import json
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from open_llm_vtuber.mcpp.mcp_client import stdio_environment
        from open_llm_vtuber.mcpp.types import MCPServer

        base = Path.cwd()
        config = {"workspace_owner_settings": str(base / "settings.json")}
        registry = SimpleNamespace(config={"mcp_servers": {"project-workspace": config}})
        server = MCPServer("project-workspace", "node", env={"WORKSPACE_MCP_WRITE_POLICY": "old"})
        settings = dict(workspaceRoots="a=one", workspaceRootDenyDirs="a=private",
                        writePolicyPath=str(base / "policy.json"), writeStateDirectory=str(base / "state"),
                        httpTokenFile="unused", unrelated="ignored")
        with patch.object(Path, "read_text", return_value=json.dumps(settings)) as read:
            env = stdio_environment(registry, server)
            self.assertEqual(env, {"WORKSPACE_MCP_ROOTS": "a=one", "WORKSPACE_MCP_DEFAULT_ROOT": "projects",
                                   "WORKSPACE_MCP_ROOT_DENY_DIRS": "a=private",
                                   "WORKSPACE_MCP_WRITE_POLICY": settings["writePolicyPath"],
                                   "WORKSPACE_MCP_WRITE_STATE_DIR": settings["writeStateDirectory"]})
            read.return_value = json.dumps(dict(settings, workspaceRoots="b=two", writePolicyPath=""))
            refreshed = stdio_environment(registry, server)
            self.assertEqual(refreshed["WORKSPACE_MCP_ROOTS"], "b=two")
            self.assertNotIn("WORKSPACE_MCP_WRITE_POLICY", refreshed)
            read.return_value = json.dumps(dict(workspaceRoot="one", workspaceRoots=" ",
                                                defaultWorkspaceRoot="unused", workspaceRootDenyDirs="unused"))
            self.assertEqual(stdio_environment(registry, server), {"WORKSPACE_MCP_ROOT": "one"})
            read.return_value = "{}"
            self.assertEqual(stdio_environment(registry, server), {})
            read.return_value = json.dumps(dict(workspaceRoot=" ", workspaceRoots=None,
                                                workspaceRootDenyDirs="unused", defaultWorkspaceRoot="unused"))
            self.assertEqual(stdio_environment(registry, server), {})
            read.return_value = json.dumps(dict(workspaceRoot="unused", workspaceRoots="b=two",
                                                defaultWorkspaceRoot="b"))
            self.assertEqual(stdio_environment(registry, server),
                             {"WORKSPACE_MCP_ROOTS": "b=two", "WORKSPACE_MCP_DEFAULT_ROOT": "b"})
            config["env"] = {"WORKSPACE_MCP_ROOT": "fixture"}
            with self.assertRaises(ValueError):
                stdio_environment(registry, server)
            del config["env"]
            for invalid in ("{", "[]", json.dumps(dict(settings, workspaceRootDenyDirs=42))):
                read.return_value = invalid
                with self.assertRaisesRegex(ValueError, "^workspace_owner_settings_invalid$"):
                    stdio_environment(registry, server)
            read.side_effect = PermissionError
            with self.assertRaisesRegex(ValueError, "^workspace_owner_settings_invalid$"):
                stdio_environment(registry, server)
        config.clear()
        self.assertEqual(stdio_environment(registry, server), server.env)


class SchemaTests(unittest.TestCase):
    def test_duplicate_union_members_only_in_schema_positions(self):
        schema = {"type": "object", "properties": {
            "value": {"type": ["null", "null"]},
            "other": {"type": ["integer", "null", "integer"],
                      "examples": [{"type": ["null", "null"]}]},
        }}
        projected = provider_schema(schema)["properties"]
        self.assertEqual(projected["value"]["type"], "null")
        self.assertEqual(projected["other"]["type"], ["integer", "null"])
        self.assertEqual(projected["other"]["examples"], schema["properties"]["other"]["examples"])
        self.assertEqual(schema["properties"]["value"]["type"], ["null", "null"])
        validate_arguments(schema, {"value": None})
        with self.assertRaises(SchemaError):
            validate_arguments(schema, {"value": 0})
        for invalid in ([], ["bogus", "bogus"], ["null", {}]):
            with self.assertRaises(SchemaError):
                provider_schema({"type": "object", "properties": {"x": {"type": invalid}}})

    def test_nested_bounds_nullable_union_array_and_local_ref(self):
        schema = {"type":"object", "$defs":{"n":{"type":"integer","minimum":1,"maximum":4}},
                  "properties":{"options":{"type":"object","required":["count"],"properties":{"count":{"$ref":"#/$defs/n"}}},
                                "values":{"type":"array","items":{"anyOf":[{"type":"string"},{"type":"null"}]}}}, "required":["options"]}
        original = copy.deepcopy(schema)
        validate_arguments(schema, {"options":{"count":2},"values":[None,"x"]})
        for args in ({}, {"options":{}}, {"options":{"count":5}}, {"options":{"count":2},"values":[1]}):
            with self.assertRaises(SchemaError):
                validate_arguments(schema, args)
        for profile in ('openai_non_strict','claude','prompt'):
            projection = provider_schema(schema,profile)
            self.assertNotIn('additionalProperties',projection)
            self.assertEqual(projection['required'],['options'])
        self.assertEqual(schema,original)
        self.assertEqual(schema_digest(schema),schema_digest(copy.deepcopy(schema)))

    def test_strict_rejects_semantic_changes(self):
        schema = {"type":"object","properties":{"value":{"type":"string"}}}
        with self.assertRaises(SchemaError):
            provider_schema(schema,'openai_strict')
        schema.update(required=['value'],additionalProperties=False)
        self.assertEqual(provider_schema(schema,'openai_strict'),schema)
        with self.assertRaises(SchemaError):
            provider_schema(schema,'unreviewed-provider')

    def test_remote_cyclic_large_and_deep_schema_refused(self):
        for schema in (
            {"type":"object","properties":{"x":{"$ref":"https://example.invalid/schema"}}},
            {"type":"object","$defs":{"x":{"$ref":"#/$defs/x"}}},
            {"type":"object","description":"x"*(256*1024)},
        ):
            with self.assertRaises(SchemaError):
                provider_schema(schema)
        schema = {"type":"object"}
        child = schema
        for _ in range(40):
            child['properties']={'x':{'type':'object'}}
            child=child['properties']['x']
        with self.assertRaises(SchemaError):
            provider_schema(schema)

    def test_non_json_args_refused(self):
        for args in ([], {'value':float('nan')}, {'value':float('inf')}):
            with self.assertRaises(SchemaError):
                validate_arguments({'type':'object'},args)

    def test_reference_shaped_values_are_data_and_other_dialects_rejected(self):
        schema={'type':'object','properties':{'x':{'const':{'$ref':'an ordinary data value'}}}}
        validate_arguments(schema,{'x':{'$ref':'an ordinary data value'}})
        self.assertEqual(provider_schema(schema),schema)
        with self.assertRaises(SchemaError):
            provider_schema({'type':'object','$schema':'https://example.invalid/custom-dialect'})

    def test_draft7_local_refs_preserve_sibling_semantics(self):
        schema={'$schema':'http://json-schema.org/draft-07/schema#','type':'object',
                'definitions':{'n':{'type':'integer','minimum':1}},
                'properties':{'n':{'$ref':'#/definitions/n','maximum':0}}}
        validate_arguments(schema,{'n':2})
        with self.assertRaises(SchemaError):
            validate_arguments(schema,{'n':0})
        self.assertEqual(provider_schema(schema)['properties']['n'],{'type':'integer','minimum':1})


class SchemaExposureTests(unittest.IsolatedAsyncioTestCase):
    async def test_sdk_pagination_forwarded_without_rewriting_arguments(self):
        from unittest.mock import patch
        from mcp import ClientSession
        from mcp.types import ListToolsResult, PaginatedRequestParams
        from open_llm_vtuber.mcpp.mcp_client import ValidatedClientSession

        session = object.__new__(ValidatedClientSession)
        page = ListToolsResult(tools=[], nextCursor="following")
        with patch.object(ClientSession, "list_tools", new_callable=AsyncMock, return_value=page) as native:
            self.assertIs(await session.list_tools("first"), page)
            native.assert_awaited_with("first")
            params = PaginatedRequestParams(cursor=page.nextCursor)
            self.assertIs(await session.list_tools(params=params), page)
            native.assert_awaited_with(params=params)

    async def test_sdk_validates_copy_and_retains_wire_digest(self):
        from mcp.types import CallToolResult, ListToolsResult, Tool
        from open_llm_vtuber.mcpp.mcp_client import ValidatedClientSession, OutputValidationFailure

        schema = {"$schema": "http://json-schema.org/draft-07/schema#", "type": "object",
                  "properties": {"value": {"type": ["null", "null"]}}, "required": ["value"]}
        digest = schema_digest(schema)
        tool = Tool(name="status", inputSchema={"type": "object"}, outputSchema=schema)
        session = object.__new__(ValidatedClientSession)
        session._tool_output_schemas = {}
        session.send_request = AsyncMock(return_value=ListToolsResult(tools=[tool]))
        page = await session.list_tools()
        self.assertEqual(schema_digest(page.tools[0].outputSchema), digest)
        await session._validate_tool_result("status", CallToolResult(content=[], structuredContent={"value": None}))
        bad = CallToolResult(content=[], structuredContent={"value": 0})
        with self.assertRaises(OutputValidationFailure) as failure:
            await session._validate_tool_result("status", bad)
        self.assertIs(failure.exception.result, bad)

    async def test_invalid_tool_excluded_from_native_and_prompt(self):
        adapter = object.__new__(ToolAdapter)
        adapter.schema_profile = 'openai_non_strict'
        adapter.get_server_and_tool_info = AsyncMock(return_value=({}, {
            'a::good':FormattedTool({'type':'object','properties':{'n':{'type':'integer','minimum':2}}},'a'),
            'a::invalid':FormattedTool({'type':'invalid'},'a'),
        }))
        prompt, openai, claude = await adapter.get_tools(['a'])
        self.assertNotIn('a::invalid',prompt)
        self.assertEqual(len(openai),1)
        self.assertEqual(len(claude),1)
        self.assertNotIn('minimum',prompt)
        self.assertIn('kuro_discover', prompt)
        self.assertEqual(openai[0]['function']['parameters']['properties']['n']['minimum'], 2)
        self.assertEqual(list(adapter.get_last_formatted_tools_dict()),['a::good'])
