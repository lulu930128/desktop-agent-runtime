"""One fixed, permission-checked cache read for the Core integration worker."""
import json
from pathlib import Path

from .mcp_client import MCPClient
from .server_registry import ServerRegistry, validate_http_server
from .tool_policy_manager import ToolPolicy
from .tool_schema import schema_digest
from .turn_scope import TurnScope

OWNER = "omi-search"
WIRE = "omi_read_market_overview"
TOOL = f"{OWNER}::{WIRE}"


async def read_market_cache(admitted):
    # OMI marks the general-purpose shortcut open-world because it *can* refresh.
    # Its mapping freezes LLM/writes off. Only literal true enables external fetch.
    arguments = {
        "question": "僅讀取台股既有快取，核對資料時間、廣度及涵蓋狀況。",
        "market": "tw",
        "realtime_policy": "cache_only",
        "refresh_if_missing": False,
        "refresh_policy": {"mode": "off", "before_answer": False},
        "include_intraday": False,
    }
    registry_path = Path(__file__).resolve().parents[3] / "mcp_servers.json"
    registry = ServerRegistry(registry_path)
    server = registry.get_server(OWNER)
    if not server:
        raise LookupError("omi_unconfigured")
    validate_http_server(server)

    def guard():
        if not admitted():
            return "observation_cancelled"
        policy = ToolPolicy.load_default().check(TOOL, arguments)
        if not policy.allowed or not TurnScope(omi_only=True, cached=True).allows(TOOL, arguments):
            return "observation_denied"
        return ""

    if guard():
        raise PermissionError("observation_denied")
    async with MCPClient(registry) as client:
        discovery = await client.discover_tools(OWNER)
        tool = next((item for item in discovery.tools if item.name == WIRE), None)
        if not discovery.complete or tool is None:
            raise LookupError("omi_unavailable")
        if tool.annotations and tool.annotations.destructiveHint is True:
            raise PermissionError("observation_denied")
        result = await client.call_tool(
            OWNER, WIRE, arguments, dispatch_guard=guard,
            expected_schema_digest=schema_digest(tool.inputSchema),
            expected_output_digest=schema_digest(tool.outputSchema),
        )
        if result.reason_code == "observation_denied":
            raise PermissionError("observation_denied")
        if result.status != "succeeded" or not result.result_received:
            raise ConnectionError("omi_cache_call_failed")
        value = result.structured_content
        if value is None and len(result.text_blocks) == 1:
            value = json.loads(result.text_blocks[0])
        return value, result.execution_id
