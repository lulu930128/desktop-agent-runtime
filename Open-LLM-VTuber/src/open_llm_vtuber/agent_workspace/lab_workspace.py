"""Bind a single personal Workspace and read-only providers to a local author."""
from __future__ import annotations

import json
from hashlib import sha256
import os
import re
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

from kuro_launcher import split_services
from ..mcpp.server_registry import HTTP_READ_TOOLS, tool_operation
from ..mcpp.tool_policy_manager import ToolPolicy
from ..mcpp.types import MCPServer
from ..mcpp.privacy import file_text_is_public, safe_text
from . import space_files
from .records import WorkError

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
FILE_WRITES = {"save_personal_file", "create_personal_folder", "move_personal_file",
               "append_text_file", "patch_text_file"}
FILE_HINTS = {
    "invalid_personal_path": "Use a listed path within your own space, with no drive, dot segments or aliases.",
    "personal_actor_mismatch": "List your own root; an address for another actor cannot be used here.",
    "use_actor_relative_path": "Use the returned path for your own revision, without the display folder prefix.",
    "personal_path_unavailable": "List the root, then the parent folder. Check spelling and case, or create a missing folder before saving.",
    "personal_destination_exists": "Read the existing file or choose a free destination.",
    "protected_personal_path": "Read the original and save a copy at a new path in your own notes.",
    "revision_conflict": "Read the file again and use its current sha256 to prepare the edit.",
    "single_match_required": "Read the file and choose a nonempty literal that occurs exactly once.",
    "invalid_expected_sha256": "Use expected_sha256 exactly as returned by a successful read.",
    "empty_query": "Provide a nonempty literal to find inside the specified file.",
    "size_limit": "Use a shorter text file or divide new content into smaller files.",
}


def failure(reason, outcome="not_sent", **fields):
    hint = FILE_HINTS.get(reason)
    if hint:
        fields["hint"] = hint
    return dict(ok=False, outcome=outcome, reason=reason, **fields)


def failed_result(result, *, write=False):
    received = result.result_received
    if (result.status == "unknown" or (not received and getattr(result, "may_have_executed", False))
            or (write and result.reason_code in {"output_schema_invalid", "result_too_large"})):
        return failure("personal_result_unknown" if write else result.reason_code or "read_result_unknown",
                       "result_unknown")
    return failure(result.reason_code or "tool_failed", "failed" if received else "not_sent")


def prepare_file(actor, name, args):
    mutate = name in FILE_WRITES
    for field in ("path", "destination"):
        if field not in args:
            continue
        try:
            relative = space_files.revision_reference(actor, args[field])
            if relative:
                return failure("use_actor_relative_path", path=relative)
            parts = space_files._parts(args[field], root=name == "list_personal_files", mutate=mutate)
            if (mutate and len(parts) >= 3 and parts[0].casefold() == "projects"
                    and parts[2].casefold() in {"runs", "out", "previous"}):
                return failure("protected_personal_path")
        except WorkError as exc:
            return failure(str(exc))
    if name == "search_text" and not args["query"].strip():
        return failure("empty_query")
    if "expected_sha256" in args and not re.fullmatch("[a-f0-9]{64}", args["expected_sha256"]):
        return failure("invalid_expected_sha256")
    return None


def file_result(result, name, args):
    data = result.structured_content
    if not isinstance(data, dict):
        return failure("invalid_personal_receipt", "result_unknown" if name in FILE_WRITES else "failed")
    receipt = dict(ok=True, outcome="succeeded")
    if name == "read_personal_file":
        text, digest = data.get("text"), data.get("sha256")
        if not isinstance(text, str) or sha256(text.encode("utf-8")).hexdigest() != digest:
            return failure("personal_read_incomplete", "failed")
        if not file_text_is_public(text):
            return failure("personal_read_redacted", "failed")
        if len(text.encode("utf-8")) > 128 * 1024:
            return failure("personal_read_incomplete", "failed",
                           hint="The file exceeds the turn's full-text limit. Use search_text for a specific literal.")
        return dict(receipt, result=text, sha256=digest)
    if name == "list_personal_files":
        entries = data.get("entries")
        if not isinstance(entries, list):
            return failure("invalid_personal_receipt", "failed")
        parent = args["path"].replace("\\", "/")
        paths = []
        budget = 12 * 1024
        for entry in entries:
            if (not isinstance(entry, dict) or not isinstance(entry.get("name"), str)
                    or entry.get("kind") not in {"file", "folder"}):
                return failure("invalid_personal_receipt", "failed")
            child = entry["name"]
            try:
                if len(space_files._parts(child)) != 1 or safe_text(child) != child:
                    continue
            except WorkError:
                continue
            path = f"{parent}/{child}" if parent else child
            item = dict(name=child, kind=entry["kind"], path=path)
            budget -= len(json.dumps(item, ensure_ascii=False).encode("utf-8")) + 4
            if budget < 0:
                break
            paths.append(item)
        return dict(receipt, path=parent, entries=paths, partial=len(paths) != len(entries))
    if name in FILE_WRITES:
        expected = args.get("destination", args["path"]).replace("\\", "/")
        path = data.get("path")
        if not isinstance(path, str) or path.replace("\\", "/") != expected:
            return failure("invalid_personal_receipt", "result_unknown")
        receipt["path"] = expected
        if "expected_sha256" in args:
            digest = data.get("sha256")
            if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
                return failure("invalid_personal_receipt", "result_unknown")
            receipt["sha256"] = digest
        return receipt
    if not isinstance(data.get("matches"), list) or type(data.get("partial")) is not bool:
        return failure("invalid_personal_receipt", "failed")
    return dict(receipt, result=result.model_text())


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
    folder = space_files.pin_actor(stack, actor)
    path = space_files._walk(stack, folder, parts[:-1]) / parts[-1]
    stack.enter_context(space_files._pin(path))
    space_files._regular(path)
    return str(path)


async def read(turn, client, args, describe, guard):
    identity = args["tool"]
    if identity not in turn.private:
        return failure("tool_unavailable")
    owner, tool = turn.private[identity]
    try:
        values = {} if describe else json.loads(args["arguments"])
        if not isinstance(values, dict):
            return failure("invalid_arguments")
        if not permitted(turn.scope, identity, values):
            return failure("tool_disabled")
        discovery = await client.discover_tools(owner)
        definition = next((x for x in discovery.tools if x.name == tool), None)
        if not discovery.complete or not definition or tool_operation(definition) != "read":
            return failure("read_unavailable")
        if describe:
            return dict(ok=True, outcome="succeeded", result=definition.inputSchema)
        if ToolPolicy.load_default().check_defaults(identity, values, definition.inputSchema):
            return failure("invalid_arguments")
        if owner == FILES and set(values) - {"query", "max_results"}:
            return failure("invalid_arguments")
        with ExitStack() as stack:
            if owner in PARSERS:
                values["path"] = pinned_file(stack, turn.step["actor"], values["path"])
            def check():
                return guard() or ("" if permitted(turn.scope,identity,values) else "tool_disabled")
            result = await client.call_tool(owner, tool, values, expected_read_only=True, dispatch_guard=check)
        if result.status != "succeeded" or not result.result_received or result.is_error:
            return failed_result(result)
        turn.private_seen = True
        return dict(ok=True, outcome="succeeded", result=safe_text(result.model_text(),limit=4500))
    except WorkError as exc:
        return failure(str(exc))
    except (ValueError, TypeError, KeyError, OSError, AttributeError, RecursionError):
        return failure("invalid_private_read")
