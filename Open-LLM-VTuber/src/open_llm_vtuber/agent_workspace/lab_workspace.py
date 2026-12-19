"""Bind a single personal Workspace and read-only providers to a local author."""
from __future__ import annotations

import json
import os
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

from kuro_launcher import split_services
from ..mcpp.server_registry import HTTP_READ_TOOLS, tool_operation
from ..mcpp.tool_policy_manager import ToolPolicy
from ..mcpp.types import MCPServer
from ..mcpp.privacy import safe_text
from . import space_files

PERSONAL = "personal-workspace"
FILES = "kuro-filesystem"
SERVICE = split_services.SERVICE_ROOT / "personal_workspace"
WIRE = dict(list_personal_files="list_dir", read_personal_file="read_file",
            save_personal_file="create_text_file", create_personal_folder="make_directory",
            move_personal_file="move_item", search_text="search_text",
            append_text_file="append_text_file", patch_text_file="patch_text_file")
EXTRA = dict(search_text=("path", "query"), append_text_file=("path", "text", "expected_sha256"),
             patch_text_file=("path", "old", "new", "expected_sha256"))
GRANTS = dict(search_text="read_personal_file", append_text_file="save_personal_file",
              patch_text_file="save_personal_file")
PRIVATE = {
    **HTTP_READ_TOOLS,
    FILES: ("search_past_conversations",),
    "kuro-mail": ("mail.auth_status", "mail.list_unread", "mail.search_recent",
                  "mail.get_message_summary", "mail.get_message_detail", "mail.daily_brief"),
    "kuro-schedule": ("schedule_status", "schedule_list", "google_event", "calendar_receipt"),
    "document-parser": ("parse_document",), "media-parser": ("parse_media",),
}
PARSERS = {"document-parser", "media-parser"}


def bind(registry, actor, enabled, scope, names):
    """Only modify copies. HTTP and calendar transports retain their pinned envelopes."""
    root = Path(__file__).resolve().parents[3]
    servers = {}
    private = {}
    for key, original in registry.servers.items():
        if key not in enabled or key not in {*PRIVATE, "kuro-web"}:
            continue
        server = replace(original)
        if server.transport == "stdio" and key != "kuro-schedule":
            env = {"SystemDrive": "C:", "ProgramData": "C:/ProgramData"}
            if key == "kuro-web":
                env["KURO_WEB_BRAVE_ENABLED"] = "0"
            if key == "kuro-mail" and original.env:
                env.update({k:v for k,v in original.env.items() if k == "KURO_GMAIL_PRIVATE_DIR"})
            if key in PARSERS:
                try:
                    env["MCP_PARSER_ROOTS"] = str(space_files.actor_folder(actor))
                except (ValueError, OSError):
                    continue
            server.env = env
            if not Path(server.command).is_absolute():
                server.command = str((root / server.command).resolve())
            server.cwd = server.cwd or str(root)
        if key in PRIVATE:
            allowed = []
            for tool in PRIVATE[key]:
                identity = key + "::" + tool
                if original.allowed_tools is not None and tool not in original.allowed_tools:
                    continue
                if permitted(scope, identity, {}):
                    allowed.append(tool)
                    private[identity] = (key,tool)
            server.allowed_tools = allowed
            server.require_read_only = True
        else:
            server.allowed_tools = [name for name in names if name in WEB_NAMES]
        servers[key] = server
    if FILES in servers:
        for tool, grant in GRANTS.items():
            if grant in names and (tool == "search_text" or "read_personal_file" in names):
                names.append(tool)
        tools = [WIRE[n] for n in names if n in WIRE]
        if tools:
            servers[PERSONAL] = MCPServer(name=PERSONAL, expected_name=PERSONAL,
                command=str(SERVICE / ".venv/Scripts/python.exe"), args=["-B", str(SERVICE / "server.py")],
                cwd=str(SERVICE), allowed_tools=tools,
                env=dict(SystemDrive="C:", ProgramData="C:/ProgramData", KURO_HISTORY_ACTOR=actor,
                         KURO_AGENT_SPACES_ROOT=os.environ.get("KURO_AGENT_SPACES_ROOT","")))
    registry.servers = servers
    registry.config = {"mcp_servers": {}}
    return private


WEB_NAMES = {"get_current_time", "search_web", "advanced_search_web", "smart_search_web", "fetch_content"}


def permitted(scope, identity, args):
    result = ToolPolicy.load_default().check(identity, args)
    return result.allowed and result.reason_code == "read_only" and scope.allows(identity,args)


def pinned_file(stack, actor, address):
    parts = space_files._parts(address)
    folder = space_files.actor_address(actor)
    for parent in (*reversed(folder.parents), folder):
        stack.enter_context(space_files._pin(parent))
    stack.enter_context(space_files._pin(folder / ".actor-id"))
    space_files._regular(folder / ".actor-id")
    space_files.actor_folder(actor)
    path = space_files._walk(stack, folder, parts[:-1]) / parts[-1]
    stack.enter_context(space_files._pin(path))
    space_files._regular(path)
    return str(path)


async def read(turn, client, args, describe, guard):
    identity = args["tool"]
    if identity not in turn.private:
        return dict(ok=False, reason="tool_unavailable")
    owner, tool = turn.private[identity]
    try:
        values = {} if describe else json.loads(args["arguments"])
        if not isinstance(values, dict) or not permitted(turn.scope, identity, values):
            return dict(ok=False, reason="tool_disabled")
        discovery = await client.discover_tools(owner)
        definition = next((x for x in discovery.tools if x.name == tool), None)
        if not discovery.complete or not definition or tool_operation(definition) != "read":
            return dict(ok=False, reason="read_unavailable")
        if describe:
            return dict(ok=True, result=definition.inputSchema)
        if ToolPolicy.load_default().check_defaults(identity, values, definition.inputSchema):
            return dict(ok=False, reason="invalid_arguments")
        if owner == FILES and set(values) - {"query", "max_results"}:
            return dict(ok=False, reason="invalid_arguments")
        with ExitStack() as stack:
            if owner in PARSERS:
                values["path"] = pinned_file(stack, turn.step["actor"], values["path"])
            def check():
                return guard() or ("" if permitted(turn.scope,identity,values) else "tool_disabled")
            result = await client.call_tool(owner, tool, values, expected_read_only=True, dispatch_guard=check)
        if result.status != "succeeded" or not result.result_received or result.is_error:
            return dict(ok=False, reason=result.reason_code or "read_failed")
        turn.private_seen = True
        return dict(ok=True, result=safe_text(result.model_text(),limit=4500))
    except (ValueError, TypeError, KeyError, OSError, AttributeError, RecursionError):
        return dict(ok=False, reason="invalid_private_read")
