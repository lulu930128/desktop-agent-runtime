"""Discovery may economize repeated work, never tool identity or admission."""
from copy import deepcopy
import gc
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from open_llm_vtuber.mcpp import tool_schema as schema
from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
from open_llm_vtuber.mcpp.tool_manager import ToolManager, ToolSelection
from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy
from open_llm_vtuber.mcpp.turn_scope import TurnScope
from open_llm_vtuber.mcpp.types import FormattedTool

WIRE = "search_reference_entries"


def definitions():
    tools = {}
    for owner, wire in (("first", WIRE), ("other", WIRE), ("first", "lookup_author")):
        name = f"{owner}::{wire}"
        tools[name] = FormattedTool(
            input_schema={"type": "object", "properties": {"query": {"type": "string"}}},
            related_server=owner, canonical_id=name, wire_name=wire, description=wire,
        )
    return tools


class DiscoveryCostTests(unittest.IsolatedAsyncioTestCase):
    def test_schema_only_provider_has_no_implicit_directory(self):
        for adapter in (SimpleNamespace(), SimpleNamespace(tools=None), SimpleNamespace(tools=["fake::a"])):
            self.assertEqual(ToolSelection(adapter, "OpenAI").directory("fake::a"), "")

    async def test_near_miss_does_not_load_a_tool_or_mix_same_named_owners(self):
        tools = definitions()
        o, c = ToolAdapter(SimpleNamespace()).format_tools_for_api(tools)
        manager = ToolManager(o, c, tools)
        current = ToolSelection(manager, "OpenAI")
        self.assertIn("other::" + WIRE, current.directory("Reference entries"))
        self.assertIn("first::" + WIRE, current.directory(WIRE))
        self.assertFalse(ToolSelection(manager, "OpenAI", TurnScope(local_only=True)).directory(WIRE))
        policy = ToolPolicy({"owner_services": ["first", "other"]})
        miss = await current.discover({"service":"first", "query":"search reference entries terminology"}, policy)
        self.assertFalse(miss["matches"])
        self.assertEqual([item["name"] for item in miss["available_on_miss"]], ["first::" + WIRE])
        self.assertFalse(current.names)
        self.assertEqual(len(current.descriptors()), 1)
        both = await current.discover({"query": WIRE}, policy)
        self.assertEqual({m["name"] for m in both["matches"]}, {"first::"+WIRE, "other::"+WIRE})
        self.assertEqual(len((await current.discover({}, policy))["matches"]), 3)
        await current.discover({"service": "other", "load": [WIRE]}, policy)
        self.assertEqual(current.names, ["other::" + WIRE])
        await current.discover({"service": "first", "load": [WIRE]}, policy)
        self.assertEqual(current.names, ["other::" + WIRE, "first::" + WIRE])
        await current.discover({"service": "other", "load": []}, policy)
        self.assertEqual(current.names, ["first::" + WIRE])
        await current.discover({"load": []}, policy)
        self.assertFalse(current.names)

    async def test_exact_read_identity_exposes_the_schema_next_round_without_dispatch(self):
        tools = definitions()
        o, c = ToolAdapter(SimpleNamespace()).format_tools_for_api(tools)
        manager = ToolManager(o, c, tools)
        policy = ToolPolicy({"owner_services": ["first", "other"]})
        inventory = manager.inventory(policy)
        for row in inventory["tools"]:
            row["operation"] = "read"
        target = "first::" + WIRE
        row = next(r for r in inventory["tools"] if r["name"] == target)
        related = next(r for r in inventory["tools"] if r["name"] == "first::lookup_author")
        with patch.object(manager, "inventory", return_value=inventory):
            for mode in ("OpenAI", "Claude"):
                selection = ToolSelection(manager, mode)
                await selection.discover({"load":["other::" + WIRE]}, policy)
                selection.descriptors()
                answer = await selection.discover({"service":"first", "query":"first " + WIRE}, policy)
                self.assertEqual(answer["loaded"], ["other::" + WIRE, target])
                self.assertNotIn(target, selection.advertised)
                self.assertEqual(len(selection.descriptors()), 3)
                self.assertIn(target, selection.advertised)
            for args in ({"query":target}, {"query":"first " + WIRE},
                         {"service":"first", "query":WIRE + " search entries"}):
                answer = await ToolSelection(manager, "OpenAI").discover(args, policy)
                self.assertEqual(answer["loaded"], [target])
            for args in ({"query":WIRE}, {"query":"search", "service":"first"},
                         {"query":"first " + WIRE + " other", "service":"first"},
                         {"query":"first " + WIRE, "service":"first", "load":[]}):
                result = await ToolSelection(manager, "OpenAI").discover(args, policy)
                self.assertEqual(result["loaded"], [])
            exact = {"service":"first", "query":WIRE}
            with patch.dict(related, description="also mentions " + WIRE):
                self.assertFalse((await ToolSelection(manager, "OpenAI").discover(exact, policy))["loaded"])
            for change in ({"operation":"write"}, {"operation":"destructive"}, {"operation":"owner_defined"},
                           {"allowed":False, "reason_code":"confirmation_required"}, {"allowed":False}):
                with patch.dict(row, change):
                    self.assertEqual((await ToolSelection(manager, "OpenAI").discover(exact, policy))["loaded"], [])
            local = ToolSelection(manager, "OpenAI", TurnScope(local_only=True))
            self.assertFalse((await local.discover(exact, policy))["loaded"])

    def test_snapshot_lifetime_revalidates_changes_and_every_argument(self):
        original = definitions()["first::"+WIRE].input_schema
        original["description"] = "fixture-for-weak-lifetime"
        check = schema.Draft202012Validator.check_schema
        with patch.object(schema.Draft202012Validator, "check_schema", side_effect=check) as checked:
            snapshot = set()
            value = schema.resolved_schema(original, snapshot=snapshot)
            value["properties"]["query"]["type"] = "integer"
            schema.validate_arguments(original, {"query": "a"})
            with self.assertRaises(schema.SchemaError):
                schema.validate_arguments(original, {"query": 3})
            self.assertEqual(checked.call_count, 1)
            invalid = deepcopy(original)
            invalid["properties"]["query"]["type"] = "unsupported"
            with self.assertRaises(schema.SchemaError):
                schema.resolved_schema(invalid, snapshot=snapshot)
            self.assertEqual(checked.call_count, 2)
            del snapshot
            gc.collect()
            schema.resolved_schema(original)
            self.assertEqual(checked.call_count, 3)
