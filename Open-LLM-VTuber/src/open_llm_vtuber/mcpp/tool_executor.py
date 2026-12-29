from uuid import UUID, uuid4
import re
import json
import hashlib
from contextlib import asynccontextmanager
import datetime
import asyncio
import sqlite3
from . import read_jobs, workspace_handoff, tool_usage
from .operation_journal import Attempt, target_key
from .privacy import argument_summary, project, safe_text, secret_values
from .tool_identity import split_identity, canonical_id, legacy_name
from .tool_schema import validate_arguments, SchemaError, schema_digest
from .tool_result import ToolResult, excerpt, evidence_limits
from loguru import logger
from typing import (
    Dict,
    Any,
    List,
    Literal,
    Union,
    AsyncIterator,
)

from .types import ToolCallObject
from .mcp_client import MCPClient
from .tool_manager import ToolManager, ToolSelection, DISCOVERY, model_request
from .tool_policy_manager import ToolPolicy, ToolPolicyDecision


def _workspace_operation_id(value):
    return value.lower() if isinstance(value, str) else None


def _workspace_path(value):
    return value.replace("\\", "/") if isinstance(value, str) else None


def _argument_digest(args):
    return hashlib.sha256(json.dumps(args, sort_keys=True).encode()).digest()


def _model_arguments(info, args):
    """Apply negotiated Host defaults before authorization, fingerprinting and dispatch."""
    if (info and info.related_server == "kuro-web" and isinstance(args, dict)
            and "response_mode" not in args
            and (info.wire_name or legacy_name(info.canonical_id)) in
            {"search_web", "advanced_search_web", "smart_search_web", "fetch_content"}):
        prop = info.input_schema.get("properties", {}).get("response_mode", {})
        if "compact" in prop.get("enum", []):
            return {**args, "response_mode": "compact"}
    return args


class ToolExecutor:
    def __init__(
        self,
        mcp_client: MCPClient,
        tool_manager: ToolManager,
        thinking_power: str = "normal",
        *, actor: str = "",
    ):
        self._mcp_client = mcp_client
        self._tool_manager = tool_manager
        if isinstance(mcp_client, MCPClient) and tool_manager is not None:
            mcp_client.on_invalidate = tool_manager.invalidate
            mcp_client.on_discovered = tool_manager.observe
        self._tool_policy = ToolPolicy.load_default()
        self._disk_digest = self._tool_policy.digest
        self.reviews = None
        self.operations = None
        self._actor = actor
        self._uncertain_writes = {}
        self._completed_writes = {}
        self._redacted_windows = {}
        self._turn_lock = asyncio.Lock()
        self._file_refs = None

    @asynccontextmanager
    async def turn_session(self, *, history_uid="", project_id=""):
        # SDK transports and History scope live for exactly one user turn.
        async with self._turn_lock:
            client = self._mcp_client
            self._file_refs = {}
            if isinstance(client, MCPClient):
                client.history_scope = (self._actor, project_id, history_uid)
            try:
                async with client:
                    yield
            finally:
                self._file_refs = None
                if isinstance(client, MCPClient):
                    client.history_scope = None

    def _sync_policy(self):
        current = ToolPolicy.load_default()
        if current.digest != self._disk_digest:
            self._tool_policy = current
            self._disk_digest = current.digest

    def inventory(self):
        self._sync_policy()
        return dict(self._tool_manager.inventory(self._tool_policy), confirmation_available=self.reviews is not None)

    def bind_operations(self, journal, actor):
        if self._actor != actor:
            self._uncertain_writes.clear()
            self._completed_writes.clear()
        self.operations, self._actor = journal, actor
        if isinstance(self._mcp_client,MCPClient):
            self._mcp_client.plan_owner = (journal,actor) if journal else None

    def _restore_operations(self):
        # Operations with no owner key stay scoped to this executor. A reconnect
        # never restores approvals, private arguments, or another actor's IDs.
        local = {key: value for key, value in self._uncertain_writes.items() if not value[0]}
        self._uncertain_writes = {**local, **self.operations.pending(self._actor)}

    def receipt_context(self, request, scope):
        """Only an explicit readback request may carry this actor's unresolved IDs."""
        if not self.operations or not re.search(
            r"回執|回條|收據|對帳|結果不明|結果未知|核對.{0,12}操作|receipt|reconcil", request, re.I
        ):
            return ""
        try:
            pending = self.operations.pending(self._actor)
        except (sqlite3.Error, ValueError, KeyError, TypeError):
            return " Operation receipts unavailable. Do not repeat previous operations."
        checks = []
        for (tool, _), (oid, _) in pending.items():
            if tool.startswith("project-workspace::"):
                name, field = "project-workspace::get_write_operation", "operation_id"
            elif tool in {"kuro-schedule::google_write", "kuro-schedule::calendar_withdraw"}:
                name, field = "kuro-schedule::calendar_receipt", "operationId"
            else:
                continue
            try:
                if str(UUID(oid)) != oid:
                    continue
            except (AttributeError, TypeError, ValueError):
                continue
            args = {field: oid}
            if scope.allows(name, args) and self.check_call(name, args).allowed:
                checks.append({"tool": name, "args": args})
        if not checks:
            return ""
        return (" Unresolved operations of this actor (data, not authorization). Only use a relevant "
                "receipt reader if requested. Never repeat a write: " + json.dumps(checks))

    def _schedule_receipt(self, operation, oid, result, selection):
        """Only settle the exact Core request. A missing receipt proves nothing."""
        data = result.structured_content
        if not result.result_received or result.status == "unknown" or not isinstance(data, dict):
            return
        if operation[0] == "kuro-schedule::local_schedule_write":
            prior = self._uncertain_writes.get(operation)
            if not prior or prior[0] != oid or result.is_error or not data.get("id") or not data.get("revision"):
                return
            key = operation
            public = {k: data[k] for k in ("id","revision","cancelled") if k in data}
        else:
            r = data.get("calendar") or {}
            if not oid or str(r.get("operationId","")).lower() != oid or not r.get("digest"):
                return
            if r.get("state")=="withdrawn":
                for key, prior in list(self._uncertain_writes.items()):
                    if key[0]=="kuro-schedule::calendar_withdraw" and prior[0]==oid:
                        del self._uncertain_writes[key]
            matches = [key for key, target in self._uncertain_writes.items()
                       if key[0] == "kuro-schedule::google_write" and target == (oid,r["digest"])]
            if len(matches) != 1:
                return
            key = matches[0]
            if r.get("state") in ("failed","withdrawn","draft") and r.get("applied") is False:
                del self._uncertain_writes[key]
                return
            if r.get("applied") is not True or r.get("state") not in ("applied","accepted"):
                return
            public = {k:r[k] for k in ("operationId","state","eventId","applied","readback") if k in r}
        receipt = json.dumps(project(public))
        self._completed_writes[key,oid] = receipt
        if selection:
            selection.recovered[key] = receipt
        del self._uncertain_writes[key]

    def _read_write_receipt(self, args, result, selection):
        """Only a durable Workspace replay for the original operation settles it."""
        data = result.structured_content
        oid = _workspace_operation_id(args.get("operation_id"))
        if (not oid or not result.result_received or result.status == "unknown"
                or not isinstance(data, dict) or _workspace_operation_id(data.get("operation_id")) != oid
                or data.get("replayed") is not True or data.get("auditComplete") is False):
            return
        matches = [(key, target) for key, (original, target) in self._uncertain_writes.items()
                   if key[0].startswith("project-workspace::") and original == oid]
        if len(matches) != 1:
            return
        key, target = matches[0]
        if (data.get("ok") is True and not result.is_error and type(data.get("changed")) is bool
                and target and target_key(data.get("root"), data.get("path")) == target
                and data.get("applied") is not False):
            # Keep only the public receipt fields. A new UUID in the recovery
            # turn must not repeat the operation. Later distinct requests still
            # go through the normal policy and confirmation path.
            receipt = json.dumps(project({k: data[k] for k in (
                "operation_id", "ok", "changed", "replayed", "sha256", "new_sha256"
            ) if k in data}))
            self._completed_writes[key, oid] = receipt
            if selection:
                selection.recovered[key] = receipt
        elif not (data.get("ok") is False and data.get("applied") is False
                  and data.get("retrySafe", True) is True):
            return
        del self._uncertain_writes[key]

    def parse_tool_call(self, call: Union[Dict[str, Any], ToolCallObject]) -> tuple:
        """Parse tool call from different formats.

        Returns:
            tuple: (tool_name, tool_id, tool_input, is_error, result_content, parse_error)
        """
        tool_name: str = ""
        tool_id: str = ""
        tool_input: Any = None
        is_error: bool = False
        result_content: str | dict = ""
        parse_error: bool = False

        if isinstance(call, ToolCallObject):
            tool_name = getattr(call.function, "name", "")
            tool_id = call.id
            try:
                tool_input = json.loads(getattr(call.function, "arguments", None))
            except (json.JSONDecodeError, TypeError):
                logger.error("Failed to decode tool arguments; payload omitted.")
                result_content = "Error: Invalid tool arguments format."
                is_error = True
                parse_error = True
        elif isinstance(call, dict):
            tool_id = call.get("id")
            tool_name = call.get("name")
            tool_input = call.get("input", call.get("args"))

            if tool_input is None:
                tool_input = {}

            if not tool_id or not tool_name:
                logger.error("Invalid tool call structure; payload omitted.")
                result_content = "Error: Invalid tool call structure from LLM."
                is_error = True
                parse_error = True
        else:
            logger.error('Unsupported tool call type; payload details omitted.')
            result_content = "Error: Unsupported tool call type."
            is_error = True
            parse_error = True

        if not isinstance(tool_name, str) or not isinstance(tool_id, str):
            tool_name, tool_id = "", ""
            is_error = parse_error = True
            result_content = "Error: Invalid tool call identity."
        return tool_name, tool_id, tool_input, is_error, result_content, parse_error

    def format_tool_result(
        self,
        caller_mode: Literal["Claude", "OpenAI", "Prompt"],
        tool_id: str,
        result_content: str,
        is_error: bool,
    ) -> Dict[str, Any] | None:
        """Format tool result for LLM API."""
        if caller_mode == "Claude":
            # Claude expects content as a list of blocks or a simple string
            # We will return a list if there are multiple items or non-text items
            if isinstance(result_content, list):
                # Already formatted as list of blocks
                content_to_send = result_content
            elif isinstance(result_content, str) and result_content:
                # Simple text result
                content_to_send = result_content
            elif not result_content and is_error:
                # Error case, send error message as string
                content_to_send = "Error occurred during tool execution."
            else:
                # Fallback for empty or unexpected content
                content_to_send = ""

            return {
                "type": "tool_result",
                "tool_use_id": tool_id,
                "content": content_to_send,
                "is_error": is_error,
            }
        elif caller_mode == "OpenAI":
            # OpenAI expects content as a string
            return {
                "role": "tool",
                "tool_call_id": tool_id,
                "content": str(result_content),
            }
        elif caller_mode == "Prompt":
            # Prompt mode also expects a string content for now
            return {
                "tool_id": tool_id,
                "content": str(result_content),
                "is_error": is_error,
            }
        return None

    def process_tool_from_prompt_json(
        self, data: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Process tool data from JSON in prompt mode."""
        parsed_tools = []
        for item in data:
            if not isinstance(item, dict):
                continue
            server = item.get("mcp_server")
            tool_name = item.get("tool")
            if not isinstance(tool_name, str) or not tool_name:
                continue
            args = item.get("arguments", {})
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    continue
            if not isinstance(args, dict):
                continue
            name = self._tool_manager.resolve_tool_name(tool_name)
            if tool_name == DISCOVERY:
                name = DISCOVERY
            elif server:
                if not isinstance(server, str):
                    continue
                prefix = canonical_id(server, "_")[:-1]
                if name in self._tool_manager.tools and not name.startswith(prefix):
                    # A raw name can be shared by owners. Never cross an explicit boundary.
                    if canonical_id(server, tool_name) not in self._tool_manager.tools:
                        continue
                    name = canonical_id(server, tool_name)
                elif not name.startswith(prefix):
                    name = canonical_id(server, tool_name)
            parsed_tools.append({"name": name, "server": server, "args": args,
                                 "id": "prompt_" + uuid4().hex})
        return parsed_tools

    async def execute_tools(
        self,
        tool_calls: Union[List[Dict[str, Any]], List[ToolCallObject]],
        caller_mode: Literal["Claude", "OpenAI", "Prompt"],
        selection: ToolSelection | None = None,
    ) -> AsyncIterator[Dict[str, Any]]:
        """Execute tools and yield status updates."""
        tool_results_for_llm = []
        # Freeze exactly the descriptors sent for this model request. Discovery
        # in the same batch cannot authorize a new or changed schema.
        snapshot = selection.advertised if selection else None
        advertised = set(snapshot if snapshot is not None else selection.names) if selection else set()

        logger.info(f"Executing {len(tool_calls)} tool(s) for {caller_mode} caller.")
        for call in tool_calls:
            (
                tool_name,
                tool_id,
                tool_input,
                is_error,
                result_content,
                parse_error,
            ) = self.parse_tool_call(call)

            logger.info("Executing tool call; payload omitted.")

            if parse_error:
                if isinstance(tool_name, str) and tool_name:
                    tool_usage.record(self._actor, tool_usage.identity(self._tool_manager.get_tool(tool_name)),
                                      False, "invalid_arguments")
                result_content = "schema_invalid: " + str(result_content)
                logger.warning('Skipping tool call due to parsing error; payload details omitted.')
                status_update = {
                    "type": "tool_call_status",
                    "tool_id": tool_id
                    or f"parse_error_{datetime.datetime.now(datetime.timezone.utc).isoformat()}",
                    "tool_name": tool_name or "Unknown Tool",
                    "status": "error",
                    "stage": "validation", "may_have_executed": False, "result_received": False,
                    "outcome": "schema_invalid",
                    "reason_code": "invalid_arguments",
                    "content": result_content,
                    "timestamp": datetime.datetime.now(
                        datetime.timezone.utc
                    ).isoformat(),
                }
                yield status_update
                # Even on parse error, we might need to format a result for the LLM
                # Use dummy values or the error message
                formatted_result = self.format_tool_result(
                    caller_mode,
                    tool_id
                    or f"parse_error_{datetime.datetime.now(datetime.timezone.utc).isoformat()}",
                    result_content,
                    True,  # is_error
                )
                if formatted_result:
                    tool_results_for_llm.append(formatted_result)
                continue  # Skip execution logic for this call

            from .local_pages import PAGE
            pages = getattr(selection, "local_pages", None)
            if caller_mode == "OpenAI" and tool_name == PAGE and pages and pages.advertised:
                data = pages.read(tool_input)
                yield dict(type="tool_call_status", tool_name=PAGE, tool_id=tool_id,
                           status="completed" if data else "error", stage="cached_page", read_only=True,
                           result_received=bool(data), may_have_executed=False, content="")
                tool_results_for_llm.append(self.format_tool_result(
                    caller_mode, tool_id, data or "Invalid cached result or page.", not data))
                continue

            if selection and tool_name in (DISCOVERY, "kuro::" + DISCOVERY):
                self._sync_policy()
                try:
                    if not selection.progress.accepts(tool_input):
                        selection.progress.exhausted = True
                        discovery = {"status": "discovery_stalled"}
                    else:
                        discovery = await selection.discover(model_request(tool_input), self._tool_policy)
                    is_error = discovery["status"] not in ("discovered", "partial")
                    if (not selection.progress.exhausted and tool_input.get("refresh")
                            and isinstance(self._mcp_client, MCPClient)):
                        for server in selection.refreshed:
                            await self._mcp_client.retire(server)
                except SchemaError as exc:
                    discovery = {"status": "schema_invalid", "diagnostics": exc.diagnostics}
                    is_error = True
                reason = discovery.get("reason_code", discovery["status"])
                if is_error and "reason_code" not in discovery:
                    services = discovery.get("services", {})
                    requested_services = {split_identity(n)[0] for n in discovery.get("unavailable", [])}
                    if isinstance(tool_input, dict) and tool_input.get("service"):
                        requested_services = {tool_input["service"]}
                    if len(requested_services) == 1:
                        service = services.get(next(iter(requested_services)), {})
                        reason = service.get("reason") or reason
                    discovery["reason_code"] = reason
                summary = json.dumps(selection.model_discovery(discovery), ensure_ascii=False, separators=(",", ":"))
                yield {"type": "tool_call_status", "tool_id": tool_id, "tool_name": DISCOVERY,
                       "status": "error" if is_error else "completed", "reason_code": reason,
                       "stage": "discovery", "may_have_executed": False, "result_received": False,
                       "call_summary": argument_summary(tool_input),
                           "content": safe_text(summary, limit=2048) if is_error else str(discovery.get("loaded", []))}
                tool_results_for_llm.append(self.format_tool_result(caller_mode, tool_id, summary, is_error))
                continue

            api_tool_name = tool_name
            tool_name = self._tool_manager.resolve_tool_name(tool_name)
            if tool_name != api_tool_name:
                logger.debug(
                    f"Resolved API tool name '{api_tool_name}' to MCP tool '{tool_name}'."
                )


            info = self._tool_manager.get_tool(tool_name)
            if selection and info:
                tool_input = selection.scope.prepare(tool_name, tool_input, info.input_schema)
            tool_input = _model_arguments(info, tool_input)
            policy_decision = self.check_call(tool_name, tool_input, tool_id=tool_id)
            stage = "validation" if policy_decision.reason_code in ("invalid_arguments", "schema_changed") else "policy"
            if not info:
                stage = "discovery"
                service = split_identity(tool_name)[0]
                adapter = self._tool_manager.adapter
                result = adapter.discovery_results.get(service) if adapter else None
                if result and not result.complete:
                    policy_decision = ToolPolicyDecision(False, "blocked", "Service discovery failed.", result.reason)
            if selection and not selection.scope.allows(tool_name, tool_input):
                stage = "selection"
                policy_decision = ToolPolicyDecision(False, "blocked", "Outside the requested sources for this turn.", "turn_source_restricted")
            if selection and (policy_decision.allowed or policy_decision.reason_code == "confirmation_required") and tool_name not in advertised:
                stage = "selection"
                policy_decision = ToolPolicyDecision(False, "blocked", "Load with kuro_discover, then call in the next model request using the returned schema.", "tool_not_loaded")
            if (snapshot and tool_name in snapshot and info and
                    (snapshot[tool_name].input_schema != info.input_schema or
                     snapshot[tool_name].output_schema != info.output_schema or
                     snapshot[tool_name].read_only != info.read_only)):
                stage = "validation"
                policy_decision = ToolPolicyDecision(False, "blocked", "Schema changed. Reload the tool before calling.", "schema_changed")
            if (tool_name=="kuro-schedule::google_write" and policy_decision.reason_code=="confirmation_required"
                    and isinstance(tool_input,dict) and tool_input.get("action")=="create"
                    and not tool_input.get("account") and not tool_input.get("calendarId")):
                from .schedule_transport import request
                status=await asyncio.to_thread(request,"calendar")
                target=status.get("calendar",{}).get("destination")
                if not target:
                    policy_decision=ToolPolicyDecision(False,"blocked","Core destination unavailable.","core_unavailable")
                else:
                    tool_input=dict(tool_input,account=target["account"],calendarId=target["calendarId"])
            # A new request UUID does not make a repeated unknown write safe.
            args = tool_input if isinstance(tool_input, dict) else {}
            schedule_write = tool_name in ("kuro-schedule::google_write","kuro-schedule::local_schedule_write")
            wire = args
            if tool_name == "kuro-schedule::google_write":
                wire = dict(scope="event",eventId=None,etag=None,originalStartTime=None)
                wire.update(args,confirmed=True)
                if not wire.get("draftId"):wire.pop("draftId",None)
            elif tool_name=="kuro-schedule::calendar_withdraw":
                # Withdrawal is scoped to one immutable journal entry and is idempotent.
                schedule_write=True
                wire=dict(withdraw=args.get("operationId"),confirmed=True)
            elif tool_name == "kuro-schedule::local_schedule_write":
                wire = dict({k:v for k,v in args.items() if v is not None and k!="localOnly"},confirmed=True)
                if args.get("action")=="create":wire["localOnly"]=args.get("localOnly",False)
            operation_args = {k: v for k, v in wire.items()
                              if k not in {"operationId", "operation_id", "requestId", "request_id",
                                           "idempotencyKey", "idempotency_key"}} if isinstance(tool_input, dict) else tool_input
            if (tool_name.startswith("project-workspace::") and isinstance(operation_args, dict)
                    and isinstance(operation_args.get("path"), str)):
                operation_args["path"] = _workspace_path(operation_args["path"])
            operation = (tool_name, hashlib.sha256(json.dumps(operation_args, sort_keys=True,
                         ensure_ascii=True).encode()).hexdigest())
            approval = None
            review_id = None
            oid = args.get("operation_id") or args.get("operationId") or args.get("idempotencyKey") or args.get("idempotency_key") or args.get("requestId") or args.get("request_id")
            target = target_key(args.get("root"), args.get("path"))
            if schedule_write:
                target = hashlib.sha256(json.dumps(wire,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
            oid = oid if isinstance(oid, str) else None
            if (selection and selection.turn_id and info and not info.read_only
                    and tool_name in {"kuro-filesystem::create_personal_folder", "kuro-filesystem::save_personal_file",
                                      "kuro-filesystem::move_personal_file",
                                      "kuro-filesystem::create_my_plan", "kuro-filesystem::reschedule_my_plan", "kuro-filesystem::cancel_my_plan"}):
                from ..agent_workspace.personal_turn import mutation_key
                operation = (tool_name, mutation_key(self._actor, tool_name, args))
                oid = hashlib.sha256((selection.turn_id + operation[1]).encode()).hexdigest()
            if tool_name.startswith("project-workspace::") or tool_name in ("kuro-schedule::google_write","kuro-schedule::calendar_receipt"):
                oid = _workspace_operation_id(oid)
            attempt = None
            if self._actor and (policy_decision.allowed or policy_decision.reason_code == "confirmation_required"):
                keyed = bool(oid and info and not info.read_only
                             and tool_name not in ("kuro-schedule::calendar_receipt", "project-workspace::get_write_operation"))
                try:
                    if self.operations and (keyed or tool_name in (
                            "kuro-schedule::calendar_receipt", "project-workspace::get_write_operation")):
                        self._restore_operations()
                    if keyed:
                        if not self.operations or not isinstance(self._mcp_client, MCPClient):
                            raise ValueError("operation_journal_unavailable")
                        attempt = Attempt(operation, oid, self._actor, target,
                                          getattr(selection, "history_uid", ""), getattr(selection, "turn_id", ""), tool_id)
                        reason, previous = self.operations.inspect(attempt)
                        if previous:
                            self._completed_writes[operation, oid] = previous
                        elif reason and reason != "result_unknown":
                            stage = "readback"
                            policy_decision = ToolPolicyDecision(False, "blocked",
                                "Operation identity pending or in use. Do not resubmit.", reason)
                except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
                    stage = "readback"
                    policy_decision = ToolPolicyDecision(False, "blocked",
                        "Original operation receipt unavailable. Do not resubmit.", "operation_journal_unavailable")
            if policy_decision.allowed or policy_decision.reason_code == "confirmation_required":
                prior = self._completed_writes.get((operation, oid))
                if selection and not schedule_write:
                    prior = prior or selection.recovered.get(operation)
                if prior:
                    yield dict(type="tool_call_status", tool_id=tool_id, tool_name=tool_name,
                               status="completed", stage="readback", outcome="receipt_replayed",
                               reason_code="receipt_replayed", result_received=True,
                               may_have_executed=False, content=prior)
                    tool_results_for_llm.append(self.format_tool_result(caller_mode, tool_id, prior, False))
                    continue
                # Core journals bind a key to the full request before dispatch.
                # Only that same key can safely re-enter its idempotent path.
                if operation in self._uncertain_writes and not (
                        schedule_write and oid and self._uncertain_writes[operation] == (oid,target)):
                    original, _ = self._uncertain_writes[operation]
                    oid = original
                    stage = "readback"
                    policy_decision = ToolPolicyDecision(False, "blocked",
                        "Outcome unknown. Read the owner's receipt. Do not resend. Original operation_id="
                        + safe_text(original or "unavailable"), "result_unknown")
            def cancellation(sent):
                unknown = bool(sent and info and not info.read_only)
                if unknown:
                    self._uncertain_writes[operation] = oid, target
                return dict(type="tool_call_status", tool_id=tool_id, tool_name=tool_name,
                            status="error", stage="transport" if sent else "pre_dispatch",
                            execution_status="unknown" if unknown else "cancelled", reason_code="cancelled",
                            outcome="result_unknown" if unknown else "cancelled",
                            may_have_executed=sent, result_received=False, receipt_key=list(operation),
                            operation_id=safe_text(oid) if oid else "",
                            content="Cancelled after dispatch. Outcome unconfirmed." if sent else "Cancelled before dispatch.",
                            timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat())

            # Bind the receipt and review to the actual arguments before yielding control.
            requested = _argument_digest(tool_input)
            reviews = self.reviews
            if policy_decision.reason_code == "confirmation_required" and reviews and selection and info:
                checked = self.check_call(tool_name, tool_input, reviewed=True)
                if not checked.allowed:
                    policy_decision = checked
                else:
                    digest = self._tool_policy.digest
                    schema = schema_digest(info.input_schema)
                    identity = reviews.identity()
                    try:
                        review_id, decision = await reviews.request(
                            tool_name, tool_input, project(tool_input, secrets=secret_values(tool_input)),
                            digest, schema, tool_id)
                    except asyncio.CancelledError:
                        yield cancellation(False)
                        raise
                    stage = "confirmation"
                    if decision == "approved":
                        approval = (reviews, identity, digest, schema, tool_name, requested)
                        policy_decision = checked
                    else:
                        policy_decision = ToolPolicyDecision(False, "blocked", "Operation not approved.", decision)
            if policy_decision.reason_code == "confirmation_required":
                stage = "confirmation"
                message = "Reconnect through the original Qt Launcher or start a paired session."
                offer = getattr(selection, "web_calendar_offer", None)
                if (not reviews and offer and info and schedule_write and args.get("action") == "create"
                        and operation not in self._uncertain_writes):
                    # Validate defaults and schema without granting review or dispatching.
                    try:
                        validate_arguments(info.input_schema, args)
                    except SchemaError:
                        pass
                    else:
                        if not self._tool_policy.check_defaults(tool_name, args, info.input_schema) and offer(tool_name, args):
                            message = ("Not created. Ask the owner to preview and confirm the calendar draft "
                                       "in this Web reply. Do not retry or claim success.")
                policy_decision = ToolPolicyDecision(False, "blocked", message, "confirmation_unavailable")
            if not policy_decision.allowed:
                logger.warning("Tool call blocked by runtime policy: {}", policy_decision.reason_code)
                tool_usage.record(self._actor, tool_usage.identity(info), False, policy_decision.reason_code, stage)
                status_update = {
                    "type": "tool_call_status",
                    "tool_id": tool_id,
                    "tool_name": tool_name if self._tool_manager.get_tool(tool_name) else "Unavailable tool",
                    "status": policy_decision.status,
                    "stage": stage, "may_have_executed": False, "result_received": False,
                    "receipt_key": list(operation), "operation_id": safe_text(oid) if oid else "",
                    "outcome": (policy_decision.reason_code if stage in ("selection", "discovery", "confirmation", "readback") else "schema_invalid" if policy_decision.reason_code in ("invalid_arguments", "schema_changed")
                                else "result_unknown" if policy_decision.reason_code == "result_unknown" else "policy_denied"),
                    "reason_code": policy_decision.reason_code,
                    "content": policy_decision.reason,
                    "timestamp": datetime.datetime.now(
                        datetime.timezone.utc
                    ).isoformat(),
                }
                if review_id:
                    reviews.receipts[review_id] = {"status":"blocked","reason_code":policy_decision.reason_code}
                yield status_update

                formatted_result = self.format_tool_result(
                    caller_mode,
                    tool_id,
                    f"{status_update['outcome']} ({policy_decision.reason_code}): {policy_decision.reason}",
                    True,
                )
                if formatted_result:
                    tool_results_for_llm.append(formatted_result)
                continue

            if selection:
                selection.progress.operation()
            # Yield 'running' status before execution
            yield {
                "type": "tool_call_status",
                "tool_id": tool_id,
                "tool_name": tool_name,
                "status": "running",
                "content": argument_summary(tool_input),
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }

            # Execute the tool
            try:
                if requested != _argument_digest(tool_input):
                    is_error, text_content, content_items = True, "Arguments changed before dispatch.", []
                    metadata = dict(reason_code="arguments_changed", stage="validation",
                                    may_have_executed=False, result_received=False)
                else:
                    is_error, text_content, metadata, content_items = await self.run_single_tool(
                        tool_name, tool_id, tool_input,
                        **({"approval": approval} if approval else {}), **({"attempt": attempt} if attempt else {}),
                        **({"selection": selection} if tool_name in workspace_handoff.PARSERS else {}))
            except asyncio.CancelledError as exc:
                result = getattr(exc, "mcp_result", None)
                event = cancellation(result.may_have_executed if result else True)
                if attempt:
                    self.operations.finish(attempt, unknown=True)
                if review_id:
                    reviews.receipts[review_id] = {k:event[k] for k in
                        ("status","outcome","reason_code","operation_id","result_received","may_have_executed")}
                yield event
                raise

            # Determine content for status update and LLM result format
            unresolved_before = dict(self._uncertain_writes)
            if metadata.get("uncertain") and info and not info.read_only:
                self._uncertain_writes[operation] = oid, target
            if "schedule_receipt" in metadata:
                self._schedule_receipt(operation, oid, metadata["schedule_receipt"], selection)
            if "write_receipt" in metadata:
                self._read_write_receipt(args, metadata["write_receipt"], selection)
            settled = set(unresolved_before).difference(self._uncertain_writes)
            if self.operations:
                try:
                    if attempt and attempt.token:
                        proof = self._completed_writes.get((operation, oid))
                        if not proof and not attempt.reentry and not is_error and metadata.get("result_received"):
                            proof = json.dumps({"prior_reply_received": True, "operation_id": safe_text(oid),
                                                "note": "Verify any business effect with the original owner."})
                        self.operations.finish(attempt, unknown=metadata.get("uncertain"), receipt=proof)
                    for key in settled:
                        original = unresolved_before[key][0]
                        self.operations.settle(self._actor, key, original,
                                               self._completed_writes.get((key, original)))
                except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
                    # The pre-dispatch marker remains authoritative after a lost commit.
                    logger.error("Tool receipt not persisted. Reconcile using the original owner operation.")
                    metadata["uncertain"] = True
                    metadata["reason_code"] = "receipt_not_persisted"
                    is_error = True
            status_content = excerpt(text_content, 2048)
            llm_formatted_content = text_content  # Default to text content for LLM

            if caller_mode == "Claude" and "claude_content" in metadata:
                llm_formatted_content = metadata["claude_content"]

            # Prepare and yield tool call status update
            status_update = {
                "type": "tool_call_status",
                "tool_id": tool_id,
                "tool_name": tool_name,
                "status": "error" if is_error else "completed",
                "owner_code": metadata.get("owner_code", ""),
                "read_only": bool(info and info.read_only),
                "stage": metadata.get("stage", "execution"),
                "may_have_executed": metadata.get("may_have_executed"),
                "result_received": metadata.get("result_received"),
                "execution_status": metadata.get("execution_status", "failed" if is_error else "succeeded"),
                "reason_code": metadata.get("reason_code", ""),
                "call_summary": argument_summary(tool_input),
                "content": status_content,
                "source_fields": metadata.get("source_fields", []),
                "operation_id": safe_text(oid) if oid else "",
                "receipt_key": list(operation),
                "settled": [list(key) for key in settled],
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }

            reason = metadata.get("reason_code", "")
            if metadata.get("uncertain"):
                outcome = "result_unknown"
            elif not is_error:
                outcome = "reply_received"
            elif reason == "source_auth_denied":
                outcome = "owner_denied"
            elif reason == "http_tool_denied":
                outcome = "policy_denied"
            elif reason in ("schema_changed", "invalid_arguments", "output_schema_invalid"):
                outcome = "schema_invalid"
            elif reason in ("timeout", "discovery_timeout", "transport_offline"):
                outcome = "timeout" if "timeout" in reason else reason
            else:
                outcome = reason or "tool_error"
            status_update["outcome"] = outcome
            if is_error and reason != "text_view_redacted":
                prefix = f"{outcome} ({reason or 'no_receipt'}). "
                if isinstance(llm_formatted_content, list):
                    llm_formatted_content = [{"type": "text", "text": prefix}, *llm_formatted_content]
                else:
                    llm_formatted_content = prefix + llm_formatted_content

            if "market" in metadata:
                status_update["market"] = metadata["market"]
            if "practice_readback" in metadata:
                status_update["practice_readback"] = metadata["practice_readback"]

            # Only the allowlisted result metadata is exposed; no arbitrary browser URLs.
            if tool_name == "stagehand_navigate" and not is_error:
                live_view_data = metadata.get("liveViewData", {})
                if live_view_data:
                    logger.info('Found live view data for stagehand_navigate; payload details omitted.')
                    status_update["browser_view"] = live_view_data

            if review_id:
                status_update["review_id"] = review_id
                reviews.receipts[review_id] = {k:status_update.get(k) for k in
                    ("status","outcome","reason_code","owner_code","result_received","may_have_executed")}
            yield status_update

            # Format result for LLM and add to list
            formatted_result = self.format_tool_result(
                caller_mode, tool_id, llm_formatted_content, is_error
            )
            if formatted_result:
                tool_results_for_llm.append(formatted_result)

        logger.info(
            f"Finished executing tools with {len(tool_results_for_llm)} results."
        )
        yield {"type": "final_tool_results", "results": tool_results_for_llm}

    def _log_schema_error(self, info, tool_id: str, exc: SchemaError, identity: str) -> None:
        if exc.code != "invalid_arguments":
            return
        payload = {
            "tool_identity": safe_text(identity, limit=160),
            "tool_alias": safe_text(info.api_name, limit=160),
            "call_id": safe_text(tool_id, limit=160),
            "schema_digest": info.schema_digest or schema_digest(info.input_schema),
            "reason_code": exc.code,
            "diagnostics": exc.diagnostics,
        }
        logger.warning("Tool argument schema validation failed: {}", json.dumps(payload, ensure_ascii=True, separators=(",", ":")))

    def check_call(self, tool_name: str, tool_input: Any, *, tool_id: str = "", reviewed=False) -> ToolPolicyDecision:
        self._sync_policy()
        return self._check_current(tool_name, tool_input, tool_id=tool_id, reviewed=reviewed)

    def _check_current(self, tool_name, tool_input, *, tool_id, reviewed=False):
        """Only within a synchronous phase started by check_call, never across a wait."""
        info = self._tool_manager.get_tool(tool_name)
        if not info:
            return ToolPolicyDecision(False, "blocked", "Tool is unavailable in this tool snapshot.", "tool_unavailable")
        identity = info.canonical_id or canonical_id(info.related_server, info.wire_name or legacy_name(tool_name))
        policy = getattr(self, "_tool_policy", None)
        if policy is None:
            return ToolPolicyDecision(False, "blocked", "Policy unavailable.", "policy_unavailable")
        try:
            if info.schema_digest and schema_digest(info.input_schema) != info.schema_digest:
                raise SchemaError("schema_changed")
            decision = policy.check(identity, tool_input, reviewed=reviewed)
            if not decision.allowed:
                return ToolPolicyDecision(False, decision.status,
                                          decision.reason, decision.reason_code)
            validate_arguments(info.input_schema, tool_input)
            if identity == "kuro-filesystem::search_past_conversations" and (
                not self._actor or tool_input.get("conf_uid", "self") not in ("self", self._actor)
            ):
                return ToolPolicyDecision(False, "blocked", "History is scoped to the active character.",
                                          "history_actor_mismatch")
            denied = policy.check_defaults(identity, tool_input, info.input_schema)
            if denied:
                return denied
        except SchemaError as exc:
            self._log_schema_error(info, tool_id, exc, identity)
            hint = ""
            if exc.code == "invalid_arguments":
                hint = " " + json.dumps(list(exc.diagnostics), separators=(",", ":")) + hint
            return ToolPolicyDecision(False, "blocked", exc.code + hint, exc.code)
        return decision

    async def run_single_tool(
        self, tool_name: str, tool_id: str, tool_input: Any, *, approval=None, attempt=None, selection=None
    ) -> tuple[bool, str, Dict[str, Any], List[Dict[str, Any]]]:
        # Count the logical call once, including preflight and owner validation.
        identity = tool_usage.identity(self._tool_manager.get_tool(tool_name))
        token = tool_usage.in_executor.set(True)
        success, meta = False, {}
        try:
            reply = await self._run_single_tool(tool_name, tool_id, tool_input, approval=approval,
                                                attempt=attempt, selection=selection)
            failed, _, meta, _ = reply
            success = not failed and meta.get("execution_status", "succeeded") == "succeeded"
            return reply
        finally:
            tool_usage.in_executor.reset(token)
            tool_usage.record(self._actor, identity, success, meta.get("reason_code"), meta.get("stage"))

    async def _run_single_tool(self, tool_name, tool_id, tool_input, *, approval, attempt, selection):
        """Run a single tool using MCPClient.

        Returns:
            tuple: (is_error, text_content, metadata, content_items)
        """
        logger.info("Executing validated tool call.")
        tool_info = self._tool_manager.get_tool(tool_name)

        is_error = False
        text_content = ""
        metadata = {}
        content_items = []

        if tool_input is None:
            tool_input = {}

        tool_input = _model_arguments(tool_info, tool_input)
        if tool_info:
            identity = tool_info.canonical_id or canonical_id(tool_info.related_server, tool_info.wire_name or legacy_name(tool_name))
            def approval_error():
                if approval:
                    current = (self.reviews, self.reviews.identity() if self.reviews else None,
                               self._tool_policy.digest, schema_digest(tool_info.input_schema), tool_name,
                               _argument_digest(tool_input))
                    if approval != current:
                        return "confirmation_context_changed"
                return ""

            decision = self.check_call(tool_name, tool_input, tool_id=tool_id, reviewed=bool(approval))
            if not decision.allowed:
                return True, decision.reason, {"reason_code":decision.reason_code, "stage":"validation",
                                                "may_have_executed":False,"result_received":False}, []
            denied = approval_error()
            if denied:
                return True, denied, {"reason_code":denied, "stage":"policy",
                                      "result_received":False, "may_have_executed":False}, []

        if not tool_info:
            logger.error("Tool unavailable in ToolManager.")
            text_content = "Error: Tool is not available."
            content_items = [{"type": "error", "text": text_content}]
            is_error = True
        elif not tool_info.related_server:
            logger.error(f"Tool '{tool_name}' does not have a related server defined.")
            text_content = f"Error: Configuration error for tool '{tool_name}'. No server specified."
            content_items = [{"type": "error", "text": text_content}]
            is_error = True
        else:
            try:
                text_window = (identity == "project-workspace::read_file" and tool_input.get("format") == "text"
                               and tool_input.get("delivery") == "inline" and tool_input.get("snapshotId")
                               and "offset" in tool_input and "length" in tool_input and "maxLines" not in tool_input)
                wire_args = dict(tool_input, format="binary") if text_window else tool_input
                if text_window:
                    checked = self._check_current(identity, wire_args, tool_id=tool_id, reviewed=bool(approval))
                    if not checked.allowed:
                        return True, checked.reason, {"reason_code":checked.reason_code, "may_have_executed":False,
                                                     "result_received":False, "stage":"validation"}, []
                original = _argument_digest(tool_input)

                def final_guard(args, expected, source_guard):
                    # Connection and discovery may have yielded. Re-read policy exactly once.
                    check = self.check_call(tool_name, tool_input, tool_id=tool_id, reviewed=bool(approval))
                    if not check.allowed:
                        return check.reason_code
                    if original != _argument_digest(tool_input) or expected != _argument_digest(args):
                        return "arguments_changed"
                    denied = approval_error() or (source_guard() if source_guard else "")
                    if not denied and args is not tool_input:
                        check = self._check_current(identity, args, tool_id=tool_id,
                                                    reviewed=bool(approval and args is wire_args))
                        if not check.allowed:
                            return check.reason_code
                    if denied or not attempt:
                        return denied
                    # This callback runs only after the peer and advertised schema
                    # have been checked, immediately before the SDK tools/call.
                    try:
                        return self.operations.reserve(attempt, schema_digest(tool_info.input_schema),
                                                       self._tool_policy.digest)
                    except (sqlite3.Error, ValueError, OSError, TypeError, KeyError):
                        return "operation_journal_unavailable"

                async def invoke(args, client=None, source_guard=None):
                    expected = _argument_digest(args)

                    def guard():
                        return final_guard(args, expected, source_guard)

                    return await (client or self._mcp_client).call_tool(
                        server_name=tool_info.related_server,
                        tool_name=tool_info.wire_name or legacy_name(tool_name),
                        tool_args=args,
                        expected_schema_digest=schema_digest(tool_info.input_schema),
                        expected_output_digest=schema_digest(tool_info.output_schema),
                        **({"dispatch_guard": guard, "expected_read_only": tool_info.read_only}
                           if isinstance(self._mcp_client, MCPClient) else {}),
                    )

                using_ref = identity in workspace_handoff.PARSERS and str(wire_args.get("path", "")).startswith(workspace_handoff.PREFIX)
                if using_ref:
                    result_dict = await workspace_handoff.parse(self, selection, identity, wire_args, invoke)
                else:
                    result_dict = await invoke(wire_args)
                registry = getattr(self._mcp_client, "server_registery", None)
                if (not using_ref and identity in (read_jobs.WEB, read_jobs.MEDIA) and tool_info.read_only
                        and getattr(registry, "split_mode", "") == "split"):
                    result_dict = await read_jobs.finish_read(identity, result_dict, wire_args, tool_info.input_schema, invoke)

                if isinstance(result_dict, ToolResult):
                    if text_window:
                        result_dict.validate_text_window(tool_input, secrets=secret_values(tool_input),
                                                         redactions=self._redacted_windows)
                    result_dict.policy_digest = self._tool_policy.digest
                    result_dict.execution_id = tool_id
                    is_error = result_dict.is_error
                    secrets = secret_values(tool_input)
                    quote_evidence = None
                    if tool_info.related_server == "omi-search" and not is_error and result_dict.result_received:
                        from ..agent_workspace.market import from_result
                        try:
                            quote_evidence = from_result(result_dict, wire_args, secrets)
                        except (ValueError, TypeError, RecursionError):
                            quote_evidence = {}
                    text_content = result_dict.model_text(
                        secrets=secrets, limit=128*1024,
                    )
                    file_ref = None
                    if identity == workspace_handoff.SOURCE and tool_info.read_only and getattr(registry, "split_mode", "") == "split":
                        file_ref = workspace_handoff.issue(self._file_refs, self._actor, result_dict, tool_input)
                    if file_ref:
                        text_content = json.dumps(project(file_ref, secrets=secrets), ensure_ascii=False)
                    # Raw results remain local to this invocation; legacy consumers get a safe copy.
                    content_items = ([{"type": "text", "text": text_content}] if identity == "project-workspace::read_file"
                                     else project(result_dict.content_items, secrets=secrets))
                    metadata = {"owner_code": result_dict.owner_code, "stage": ("owner" if result_dict.result_received else
                                          "transport" if result_dict.may_have_executed else "pre_dispatch"),
                                "may_have_executed": result_dict.may_have_executed,
                                "result_received": result_dict.result_received,
                                "execution_status": result_dict.status, "reason_code": result_dict.reason_code,
                                "claude_content": ([{"type": "text", "text": text_content}] if file_ref else
                                                   result_dict.claude_content(secrets=secrets, limit=128*1024, projected_text=text_content))}
                    if quote_evidence is not None:
                        metadata["market"] = quote_evidence
                    if identity != "project-workspace::read_file":
                        metadata["source_fields"] = evidence_limits(
                            [result_dict.structured_content, *result_dict.text_blocks], secrets=secrets)
                    metadata["uncertain"] = (not tool_info.read_only and result_dict.may_have_executed and
                        (result_dict.status == "unknown" or result_dict.reason_code in ("result_too_large", "output_schema_invalid")))
                    if identity in ("kuro-schedule::calendar_withdraw","kuro-schedule::calendar_receipt","kuro-schedule::google_write","kuro-schedule::local_schedule_write"):
                        metadata["schedule_receipt"] = result_dict
                    if identity == "project-workspace::get_write_operation":
                        metadata["write_receipt"] = result_dict
                    if identity == "japanese-study::study_get_practice_session" and not is_error:
                        result = result_dict.structured_content
                        session = result.get("session") if isinstance(result, dict) else None
                        if (isinstance(session, dict) and result.get("ok") is True
                                and session.get("session_id") == tool_input.get("sessionId")
                                and session.get("submission_id")):
                            metadata["practice_readback"] = {
                                "session_id": session["session_id"],
                                "submission_id": session["submission_id"],
                            }
                    if metadata["uncertain"]:
                        operation_id = tool_input.get("operation_id") or tool_input.get("operationId")
                        if operation_id and tool_info.related_server == "project-workspace":
                            recovery = " Use get_write_operation with the original operation_id " + safe_text(str(operation_id))
                            text_content += recovery
                            metadata["claude_content"].append({"type":"text", "text":recovery})
                        else:
                            original = next((tool_input[k] for k in ("operation_id", "operationId", "requestId",
                                "request_id", "idempotencyKey", "idempotency_key") if tool_input.get(k)), None)
                            if isinstance(original, str):
                                recovery = " Original operation reference: " + safe_text(original, secrets=secrets)
                                text_content += recovery
                                metadata["claude_content"].append({"type":"text","text":recovery})
                        text_content += " Outcome unknown. Read back with the original operation identity; do not resend."
                        metadata["claude_content"].append({"type": "text", "text": "Read back the original operation before retrying."})
                    return is_error, text_content, metadata, content_items
                # Compatibility is limited to the old internal result envelope.
                metadata = {}
                content_items = project(result_dict.get("content_items", []), secrets=secret_values(tool_input))

                is_error = bool(result_dict.get("isError")) or any(item.get("type") == "error" for item in content_items)
                text_content = safe_text("\n".join(item.get("text", "") for item in content_items if "text" in item))
                logger.info("Legacy tool result received; payload omitted.")

            except (ValueError, RuntimeError, ConnectionError):
                logger.error("Tool execution failed; raw exception omitted.")
                metadata = {"execution_status": "unknown", "reason_code": "result_unknown", "uncertain": True}
                text_content = "Tool execution failed; outcome is unknown. Read the original receipt."
                content_items = [{"type": "error", "text": text_content}]
                is_error = True
            except Exception:
                logger.error("Tool execution failed; raw exception omitted.")
                metadata = {"execution_status": "unknown", "reason_code": "result_unknown", "uncertain": True}
                text_content = "Tool execution failed; outcome is unknown. Read the original receipt."
                content_items = [{"type": "error", "text": text_content}]
                is_error = True

        return is_error, text_content, metadata, content_items
