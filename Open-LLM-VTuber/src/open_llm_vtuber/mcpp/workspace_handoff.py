"""Turn-local references to owner-verified workspace bytes, never host filesystem paths."""
import base64
import hashlib
import re
from copy import copy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .mcp_client import MCPClient
from .read_jobs import finish_read
from .tool_result import ToolResult
from .tool_schema import schema_digest

SOURCE = "project-workspace::read_file"
PARSERS = {"document-parser::parse_document", "media-parser::parse_media"}
PREFIX = "workspace-ref:"


def issue(refs, actor, result, args):
    if (refs is None or result.is_error or not result.result_received
            or args.get("format") != "binary" or args.get("delivery") != "inline"
            or args.get("length") != 0 or args.get("includeSha256") is not True):
        return None
    raw = result.structured_content or {}
    fields = ("root", "path", "fileId", "snapshotId", "sha256", "size")
    if not all(isinstance(raw.get(k), str) and raw[k] for k in fields[:-1]):
        return None
    if (type(raw.get("size")) is not int or raw["size"] < 0 or raw.get("returnedBytes") != 0
            or not re.fullmatch(r"[0-9a-f]{64}", raw["sha256"])):
        return None
    ref = PREFIX + uuid4().hex
    identity = {k: raw[k] for k in fields}
    refs[ref] = (actor, identity)
    return {**identity, "file_ref": ref}


def failure(code):
    return ToolResult(status="failed", is_error=True, reason_code=code,
                      result_received=False, may_have_executed=False)


async def parse(executor, selection, identity, args, invoke):
    grant = (executor._file_refs or {}).get(args["path"])
    if not grant or grant[0] != executor._actor or not selection:
        return failure("file_ref_unavailable")
    actor, ref = grant
    client = executor._mcp_client
    registry = client.server_registery
    owner, wire = identity.split("::")
    server = registry.get_server(owner)
    source = executor._tool_manager.get_tool(SOURCE)
    if (registry.split_mode != "split" or not server or not server.require_read_only
            or not source or not source.read_only):
        return failure("file_ref_unavailable")
    def source_guard(request):
        if actor != executor._actor or (executor._file_refs or {}).get(args["path"]) is not grant:
            return "file_ref_unavailable"
        original = dict(args, path=ref["path"])
        if not selection.scope.allows(SOURCE, request) or not selection.scope.allows(identity, original):
            return "turn_source_restricted"
        parser_policy = executor.check_call(identity, original)
        if not parser_policy.allowed:
            return parser_policy.reason_code
        decision = executor.check_call(SOURCE, request)
        return "" if decision.allowed else decision.reason_code

    # A private per-invocation stdio child sees only this verified copy. Ordinary
    # parser connections (including another role's) still see only their inbox.
    with TemporaryDirectory(prefix="kuro-parser-") as tmp:
        suffix = Path(ref["path"]).suffix
        inbox = Path(tmp) / "inbox"
        inbox.mkdir()
        target = inbox / ("source" + (suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,16}", suffix) else ""))
        offset = 0
        digest = hashlib.sha256()
        with target.open("xb") as stream:
            while True:
                request = {k: ref[k] for k in ("root", "path", "snapshotId")}
                request.update(format="binary", delivery="inline", offset=offset,
                               length=min(ref["size"] - offset, 65536))
                denied = source_guard(request)
                if denied:
                    return failure(denied)
                page = await client.call_tool("project-workspace", "read_file", request,
                    expected_schema_digest=schema_digest(source.input_schema),
                    expected_output_digest=schema_digest(source.output_schema),
                    expected_read_only=True, dispatch_guard=lambda: source_guard(request))
                if page.is_error:
                    return failure(page.reason_code or "file_ref_read_failed")
                data = page.structured_content or {}
                try:
                    chunk = base64.b64decode(data["base64"], validate=True)
                    end = offset + len(chunk)
                    if (any(data.get(k) != ref[k] for k in ("root", "path", "fileId", "snapshotId", "size"))
                            or data.get("offset") != offset or data.get("returnedBytes") != len(chunk)
                            or len(chunk) > request["length"] or data.get("encoding") != "base64"
                            or hashlib.sha256(chunk).hexdigest() != data.get("rangeSha256")
                            or data.get("eof") is not (end == ref["size"])
                            or (end < ref["size"] and (end == offset or data.get("nextOffset") != end))):
                        return failure("file_ref_source_changed")
                except (KeyError, ValueError, TypeError):
                    return failure("file_ref_invalid_page")
                stream.write(chunk)
                digest.update(chunk)
                offset = end
                if data["eof"]:
                    break
        if digest.hexdigest() != ref["sha256"]:
            return failure("file_ref_source_changed")
        child = copy(registry)
        state_key = "DOCUMENT_PARSER_STATE" if owner == "document-parser" else "MEDIA_PARSER_STATE"
        child.servers = {owner: replace(server, env={"MCP_PARSER_ROOTS": str(inbox), state_key: str(Path(tmp) / "state")})}
        wire_args = dict(args, path=str(target))
        async with MCPClient(child) as parser:
            async def call(values):
                denied = source_guard(request)
                if denied:
                    return failure(denied)
                return await invoke(values, parser, lambda: source_guard(request))
            first = await call(wire_args)
            return await finish_read(identity, first, wire_args, executor._tool_manager.tools[identity].input_schema, call)
