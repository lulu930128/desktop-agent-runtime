"""MCP Client for Open-LLM-Vtuber."""

from contextlib import AsyncExitStack
from pathlib import Path
import asyncio
import hashlib
import json
import time
import uuid
import os
import httpx
from mcp.shared.exceptions import McpError
from .types import DiscoveryResult
from .tool_result import ToolResult, normalize_result, utc_now
from .tool_schema import SchemaError, schema_digest, resolved_schema, validate_arguments, normalize_schema_types
from typing import Dict, Any, List, Callable
from loguru import logger
from datetime import timedelta

from mcp import ClientSession, StdioServerParameters
from mcp.types import Tool
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client

from .server_registry import (
    ServerRegistry, HTTP_READ_TOOLS,
    validate_http_server, http_tool_is_read_only, http_arguments_allowed, tool_operation,
)

DEFAULT_TIMEOUT = timedelta(seconds=30)


def stdio_environment(registry: ServerRegistry, server):
    """Reload the Workspace tray scope on each spawn. The Owner enforces it."""
    if server.name == "kuro-schedule":
        import sys
        from .server_registry import SCHEDULE_ENTRY
        from kuro_launcher import split_services
        if getattr(registry, "split_mode", "legacy") == "split":
            python, entry = split_services.command("kuro-schedule")
            args = ["-B", entry]
        else:
            python, args = sys.executable, [str(SCHEDULE_ENTRY)]
        if server.command != python or server.args != args or server.env or server.cwd or server.transport != "stdio":
            raise ValueError("invalid_core_consumer")
        keys = ("KURO_CORE_URL", "KURO_CORE_TOKEN", "KURO_CORE_INSTANCE")
        return {key: os.environ[key] for key in keys} if all(os.environ.get(k) for k in keys) else {}
    if server.name != "project-workspace":
        return server.env
    config = registry.config.get("mcp_servers", {}).get(server.name, {})
    if "workspace_owner_settings" not in config:
        return server.env
    fields = {
        "workspaceRoot": "ROOT", "workspaceRoots": "ROOTS",
        "defaultWorkspaceRoot": "DEFAULT_ROOT", "workspaceRootDenyDirs": "ROOT_DENY_DIRS",
        "assetScopes": "ASSET_SCOPES", "fileReturnScopes": "FILE_RETURN_SCOPES",
        "writePolicyPath": "WRITE_POLICY", "writeStateDirectory": "WRITE_STATE_DIR",
    }
    try:
        path = Path(config["workspace_owner_settings"])
        if server.transport != "stdio" or not path.is_absolute():
            raise ValueError
        settings = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(settings, dict) or config.get("env"):
            raise ValueError
        # Mirror Set-PrServerEnvironment. Only the multi-root form takes a
        # default and optional per-root exclusions. Leave journal defaults to Owner.
        multi = settings.get("workspaceRoots")
        if multi is not None and not isinstance(multi, str):
            raise ValueError
        if multi and multi.strip():
            del fields["workspaceRoot"]
        else:
            for key in ("workspaceRoots", "defaultWorkspaceRoot", "workspaceRootDenyDirs"):
                del fields[key]
        if any(settings.get(key) is not None and not isinstance(settings[key], str) for key in fields):
            raise ValueError
        # Replace all legacy grants. Never forward HTTP credentials or unrelated settings.
        env = {"WORKSPACE_MCP_" + suffix: settings[key] for key, suffix in fields.items()
               if (settings.get(key) or "").strip()}
        if "workspaceRoots" in fields:
            env.setdefault("WORKSPACE_MCP_DEFAULT_ROOT", "projects")
        # With neither root set the stdio Owner supplies its own single-root default.
        return env
    except (OSError, ValueError, TypeError):
        raise ValueError("workspace_owner_settings_invalid") from None


def _http_client_factory(server):
    """Use the SDK transport with a pinned, credential-free HTTP connection."""
    validate_http_server(server)

    # Optional operator-provisioned credential. Never accept headers from tool arguments.
    endpoint = server.url
    workspace_token = os.environ.get("WORKSPACE_MCP_HTTP_TOKEN") if server.name == "project-workspace" else None

    async def guard(request):
        if str(request.url) != endpoint:
            raise ValueError("http_endpoint_denied")
        if request.method not in {"GET", "POST"} or any(
                key in request.headers for key in ("authorization", "proxy-authorization", "cookie")):
            raise ValueError("http_request_denied")

        if workspace_token:
            request.headers["authorization"] = "Bearer " + workspace_token

    def factory(headers=None, timeout=None, auth=None):
        if auth is not None:
            raise ValueError("http_auth_denied")
        return httpx.AsyncClient(headers=headers, timeout=timeout, trust_env=False,
                                 follow_redirects=False, event_hooks={"request": [guard]})
    return factory


def _transport_reason(exc):
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403):
        return "source_auth_denied"
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(exc, (OSError, httpx.TransportError)):
        return "transport_offline"
    for child in getattr(exc, "exceptions", ()):
        reason = _transport_reason(child)
        if reason:
            return reason
    return ""


class OutputValidationFailure(RuntimeError):
    def __init__(self, result):
        super().__init__("MCP output schema validation failed.")
        self.result = result


class ValidatedClientSession(ClientSession):
    on_tools_changed = None

    async def list_tools(self, *args, **kwargs):
        # Forward the installed SDK's pagination API (cursor, or newer params).
        page = await super().list_tools(*args, **kwargs)
        # The SDK validates against its own cache. Leave the returned wire page
        # untouched for inventory, drift detection and per-tool preflight.
        for tool in page.tools:
            if tool.outputSchema is None:
                self._tool_output_schemas[tool.name] = None
            else:
                self._tool_output_schemas[tool.name] = normalize_schema_types(tool.outputSchema)
        return page

    async def _received_notification(self, notification):
        if getattr(notification.root, "method", None) == "notifications/tools/list_changed" and self.on_tools_changed:
            self.on_tools_changed()
        await super()._received_notification(notification)

    async def _validate_tool_result(self, name, result):
        try:
            await super()._validate_tool_result(name, result)
        except Exception:
            # Keep the received evidence while suppressing SDK exception payloads.
            raise OutputValidationFailure(result) from None


class MCPClient:
    """MCP Client for Open-LLM-Vtuber.
    Manages persistent connections to multiple MCP servers.
    """

    def __init__(
        self,
        server_registery: ServerRegistry,
        send_text: Callable = None,
        client_uid: str = None,
    ) -> None:
        """Initialize the MCP Client."""
        self.exit_stack: AsyncExitStack = AsyncExitStack()
        self.active_sessions: Dict[str, ClientSession] = {}
        self._list_tools_cache: Dict[str, List[Tool]] = {}  # Cache for list_tools
        self.discovery_results: dict[str, DiscoveryResult] = {}
        self._verified_sessions = {}
        self._generation = {}
        self._discovery_locks = {}
        self.server_instructions: dict[str, str] = {}
        self.last_call_result: ToolResult | None = None
        self._send_text: Callable = send_text
        self._client_uid: str = client_uid
        self.history_scope: tuple[str, str, str] | None = None

        if isinstance(server_registery, ServerRegistry):
            self.server_registery = server_registery
        else:
            raise TypeError(
                "MCPC: Invalid server manager. Must be an instance of ServerRegistry."
            )
        logger.info("MCPC: Initialized MCPClient instance.")

    async def _ensure_server_running_and_get_session(
        self, server_name: str
    ) -> ClientSession:
        """Gets the existing session or creates a new one."""
        server = self.server_registery.get_server(server_name)
        if server and (server.transport == "streamable_http" or server_name in HTTP_READ_TOOLS):
            validate_http_server(server)
        if server_name in self.active_sessions:
            return self.active_sessions[server_name]

        logger.info(f"MCPC: Starting and connecting to server '{server_name}'...")
        server = self.server_registery.get_server(server_name)
        if not server:
            raise ValueError(
                f"MCPC: Server '{server_name}' not found in available servers."
            )

        timeout = server.timeout if server.timeout else DEFAULT_TIMEOUT

        # Each SDK transport owns AnyIO cancel scopes. Enter and leave them in
        # one task so a broken peer cannot cancel the chat or sibling owners.
        ready = asyncio.get_running_loop().create_future()
        stop = asyncio.Event()

        async def own():
            try:
                async with AsyncExitStack() as stack:
                    session = await self._connect(server, timeout, stack)
                    if ready.cancelled():
                        return
                    session.close_transport = close
                    session.stop_transport = stop.set
                    self.active_sessions[server_name] = session
                    ready.set_result(session)
                    await stop.wait()
            except BaseException as exc:
                if not ready.done():
                    ready.set_exception(exc)
                elif not stop.is_set():
                    logger.warning("MCP session ended unexpectedly ({})", type(exc).__name__)
                    if self.active_sessions.get(server_name) is ready.result():
                        self.invalidate(server_name, disconnect=True)
                if not isinstance(exc, Exception):
                    raise

        async def close():
            stop.set()
            if not task.cancelled():
                await task

        task = asyncio.create_task(own(), name=f"mcp-session:{server_name}")
        self.exit_stack.push_async_callback(close)
        try:
            return await ready
        except asyncio.CancelledError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise

    async def _connect(self, server, timeout, connection_stack):
        server_name = server.name
        if server.transport == "streamable_http":
            read, write, _ = await connection_stack.enter_async_context(
                streamablehttp_client(
                    server.url, timeout=timeout, sse_read_timeout=timeout + timedelta(seconds=5),
                    terminate_on_close=False, httpx_client_factory=_http_client_factory(server),
                )
            )
        elif server.transport == "stdio":
            env = stdio_environment(self.server_registery, server)
            if server_name == "kuro-filesystem":
                # Discovery has no user scope. Only the per-turn client can read.
                actor, project, history = self.history_scope or ("", "", "")
                env = dict(env or {}, KURO_HISTORY_ACTOR=actor, KURO_HISTORY_PROJECT=project,
                           KURO_HISTORY_CURRENT=history)
                for key in ("KURO_AGENT_SPACES_ROOT", "KURO_MEMORY_ROOT", "KURO_MEMORY_ENCODER_DIR",
                            "KURO_MEMORY_ENCODER_THREADS", "KURO_MEMORY_RERANKER_DIR",
                            "KURO_MEMORY_RERANKER_THREADS"):
                    if key in os.environ:
                        env[key] = os.environ[key]
            server_params = StdioServerParameters(
                command=server.command, args=server.args, env=env, cwd=server.cwd
            )
            # Server stderr may reflect credentials; keep it out of launcher logs.
            error_sink = connection_stack.enter_context(open(os.devnull, "w", encoding="utf-8"))
            stdio_transport = await connection_stack.enter_async_context(
                stdio_client(server_params, errlog=error_sink)
            )
            read, write = stdio_transport
        else:
            raise ValueError("unsupported_transport")
        session = await connection_stack.enter_async_context(
            ValidatedClientSession(read, write, read_timeout_seconds=timeout)
        )
        session.on_tools_changed = lambda: (self.active_sessions.get(server_name) is session
                                           and self.invalidate(server_name))
        initialized = await asyncio.wait_for(session.initialize(), timeout.total_seconds())
        if server.transport == "streamable_http" and initialized.serverInfo.name != server.expected_name:
            raise ValueError("http_server_identity_mismatch")
        if server.transport == "stdio" and server.expected_name and initialized.serverInfo.name != server.expected_name:
            raise ValueError("stdio_server_identity_mismatch")
        session.peer = initialized.serverInfo
        self.server_instructions[server_name] = initialized.instructions or ""
        return session

    on_discovered = None
    on_invalidate = None

    def invalidate(self, server_name, *, notify=True, disconnect=False):
        if disconnect:
            session = self.active_sessions.pop(server_name, None)
            if isinstance(session, ValidatedClientSession):
                session.stop_transport()
            self.server_instructions.pop(server_name, None)
        if notify and self.on_invalidate:
            self.on_invalidate(server_name)
        self._generation[server_name] = self._generation.get(server_name, 0) + 1
        self._verified_sessions.pop(server_name, None)

    async def retire(self, server_name):
        session = self.active_sessions.get(server_name)
        self.invalidate(server_name, notify=False, disconnect=True)
        if isinstance(session, ValidatedClientSession):
            await session.close_transport()

    async def discover_tools(self, server_name: str, *, refresh: bool = False) -> DiscoveryResult:
        async with self._discovery_locks.setdefault(server_name, asyncio.Lock()):
            return await self._discover_locked(server_name, refresh)

    async def _discover_locked(self, server_name, refresh):
        previous = self.discovery_results.get(server_name)
        if not refresh and previous and previous.complete and server_name in self.active_sessions and self._verified_sessions.get(server_name) is self.active_sessions[server_name]:
            return previous
        self._verified_sessions.pop(server_name, None)
        generation = self._generation.setdefault(server_name, 0)
        result = DiscoveryResult(server_id=server_name, observed_at=utc_now())
        server = self.server_registery.get_server(server_name)
        timeout = (server.timeout or DEFAULT_TIMEOUT).total_seconds() if server else 30
        deadline = time.monotonic() + timeout
        cursor, seen_cursors, names = None, set(), set()
        total_bytes = 0
        try:
            session = await self._ensure_server_running_and_get_session(server_name)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                response = await asyncio.wait_for(session.list_tools(cursor=cursor), remaining)
                result.pages_read += 1
                if not isinstance(response.tools, list):
                    raise ValueError("invalid_page")
                for tool in response.tools:
                    if not isinstance(tool, Tool) or not tool.name or tool.name in names:
                        raise ValueError("duplicate_or_invalid_identity")
                    total_bytes += len(tool.model_dump_json().encode())
                    if total_bytes > 8 * 1024 * 1024:
                        raise ValueError("discovery_size_limit")
                    names.add(tool.name)
                    result.tools.append(tool)
                cursor = response.nextCursor
                if cursor is None:
                    if generation != self._generation[server_name]:
                        result.reason = "schema_changed"
                        break
                    self._verified_sessions[server_name] = session
                    result.complete = True
                    if isinstance(session, ValidatedClientSession):
                        result.peer_name = session.peer.name
                        result.peer_version = session.peer.version
                    result.instructions = self.server_instructions.get(server_name, "")
                    result.schema_digest = hashlib.sha256(json.dumps(
                        [t.model_dump(mode="json", by_alias=True) for t in sorted(result.tools,key=lambda x:x.name)],
                        sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                    self._list_tools_cache[server_name] = list(result.tools)
                    if self.on_discovered:
                        self.on_discovered(server_name, result)
                    break
                if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
                    raise ValueError("invalid_or_repeated_cursor")
                seen_cursors.add(cursor)
        except asyncio.CancelledError:
            result.reason = "cancelled"
            self.discovery_results[server_name] = result
            raise
        except asyncio.TimeoutError:
            result.reason = "discovery_timeout"
        except Exception as exc:
            result.reason = _transport_reason(exc) or "discovery_invalid_or_failed"
        if not result.complete:
            # The local HTTP owner can finish booting after Kuro. Only retry
            # transport discovery, never a tool call or a rejected identity.
            if server and server.transport == "streamable_http" and result.reason in {
                "transport_offline", "timeout", "discovery_timeout",
            }:
                result.retry_after = time.monotonic() + 30
            self.invalidate(server_name, disconnect=True)
        if not result.complete and previous and previous.complete:
            result.cache_observed_at = previous.observed_at
        self.discovery_results[server_name] = result
        return result

    async def list_tools(self, server_name: str) -> List[Tool]:
        """Compatibility adapter: incomplete discovery is never an empty inventory."""
        result = await self.discover_tools(server_name)
        if not result.complete:
            raise RuntimeError(result.reason)
        return list(result.tools)

    async def call_tool(self, server_name: str, tool_name: str, tool_args: Dict[str, Any],
                        *, expected_schema_digest: str = "", expected_output_digest: str = "", expected_read_only=False, dispatch_guard=None) -> ToolResult:
        from . import tool_usage
        scope = self.history_scope
        result = None
        try:
            result = await self._call_tool(server_name, tool_name, tool_args, expected_schema_digest=expected_schema_digest,
                                           expected_output_digest=expected_output_digest,
                                           expected_read_only=expected_read_only, dispatch_guard=dispatch_guard)
            return result
        finally:
            if scope and result and not tool_usage.in_executor.get():
                tool_usage.record(scope[0], result.canonical_tool_id,
                                  result.status == "succeeded" and not result.is_error and result.result_received,
                                  result.reason_code, "owner" if result.result_received else "transport")

    async def _call_tool(self, server_name, tool_name, tool_args, *, expected_schema_digest, expected_output_digest,
                         expected_read_only, dispatch_guard):
        from .tool_identity import canonical_id
        started, monotonic = utc_now(), time.monotonic()
        identity = dict(execution_id=uuid.uuid4().hex, canonical_tool_id=canonical_id(server_name, tool_name),
                        server_id=server_name, wire_name=tool_name, started_at=started)
        if server_name == "kuro-filesystem" and tool_name == "search_past_conversations":
            actor = self.history_scope[0] if self.history_scope else ""
            if not actor or not isinstance(tool_args, dict) or tool_args.get("conf_uid", "self") not in ("self", actor):
                return ToolResult(**identity, status="failed", is_error=True, reason_code="history_actor_mismatch",
                                  result_received=False, may_have_executed=False)
        if server_name in HTTP_READ_TOOLS and (tool_name not in HTTP_READ_TOOLS[server_name]
                or not http_arguments_allowed(server_name, tool_args)):
            return ToolResult(**identity, status="failed", is_error=True, reason_code="http_tool_denied",
                              result_received=False, may_have_executed=False)
        sent = False
        try:
            # A fresh session must validate the snapshot from the discovery client.
            discovery = await self.discover_tools(server_name)
            current = next((tool for tool in discovery.tools if tool.name == tool_name), None)
            server = self.server_registery.get_server(server_name)
            allowed = server.allowed_tools if server else []
            reason = ((discovery.reason or "discovery_incomplete") if not discovery.complete else
                      "tool_unavailable" if current is None or (allowed is not None and tool_name not in allowed)
                      or (isinstance(((current.meta or {}).get("ui") or {}).get("visibility"), list)
                          and "model" not in current.meta["ui"]["visibility"])
                      or (server_name in HTTP_READ_TOOLS and not http_tool_is_read_only(server_name, current))
                      or (server and server.require_read_only and tool_operation(current) != "read") else
                      "schema_changed" if (expected_schema_digest and schema_digest(current.inputSchema) != expected_schema_digest)
                      or (expected_output_digest and schema_digest(current.outputSchema) != expected_output_digest)
                      or (expected_read_only and tool_operation(current) != "read") else "")
            if reason:
                if reason in ("schema_changed", "tool_unavailable"):
                    self.invalidate(server_name)
                return ToolResult(**identity, status="failed", is_error=True, reason_code=reason,
                                  result_received=False, may_have_executed=False, completed_at=utc_now(),
                                  duration_seconds=time.monotonic()-monotonic)
            validate_arguments(current.inputSchema, tool_args)
            if current.outputSchema is not None:
                resolved_schema(current.outputSchema, require_object=False)
            session = await self._ensure_server_running_and_get_session(server_name)
            if self._verified_sessions.get(server_name) is not session:
                return ToolResult(**identity, status="failed", is_error=True, reason_code="schema_changed",
                                  result_received=False, may_have_executed=False)
            denied = dispatch_guard() if dispatch_guard else ""
            if denied:
                return ToolResult(**identity, status="failed", is_error=True, reason_code=denied,
                                  result_received=False, may_have_executed=False)
            sent = True
            call_timeout = getattr(server, "call_timeout", None)
            options = {"read_timeout_seconds": call_timeout} if call_timeout else {}
            if server_name=="kuro-filesystem" and tool_name in {"list_my_plans", "create_my_plan", "reschedule_my_plan", "cancel_my_plan"}:
                from ..agent_workspace.life_calendar import chat
                binding = getattr(self,"plan_owner",None)
                if binding and self.history_scope and binding[1] == self.history_scope[0]:
                    data = chat(*binding,tool_name,tool_args)
                else:
                    data = dict(ok=False,reason="bound_host_required")
                result = ToolResult(**identity, status="succeeded" if data["ok"] else "failed",
                                    is_error=not data["ok"], reason_code=data.get("reason",""),
                                    structured_content=data,
                                    content_items=[dict(type="text",text=json.dumps(data,ensure_ascii=False))])
            else:
                response = await session.call_tool(tool_name, tool_args, **options)
                result = normalize_result(response, **identity)
        except asyncio.CancelledError as cancelled:
            # Preserve caller cancellation; do not issue an automatic retry.
            self.last_call_result = ToolResult(**identity, status="cancelled", is_error=True,
                                              reason_code="cancelled", result_received=False, may_have_executed=sent,
                                              completed_at=utc_now(), duration_seconds=time.monotonic()-monotonic)
            cancelled.mcp_result = self.last_call_result
            raise
        except OutputValidationFailure as exc:
            result = normalize_result(exc.result, **identity)
            result.status, result.is_error = "failed", True
            result.reason_code = "output_schema_invalid"
        except SchemaError as exc:
            result = ToolResult(**identity, status="failed", is_error=True, reason_code=exc.code,
                                result_received=False, may_have_executed=False)
        except McpError as exc:
            # SDK timeouts may arrive as protocol exceptions after dispatch.
            timeout = "timed out" in str(exc).lower() or "timeout" in str(exc).lower()
            result = ToolResult(**identity, status="unknown" if sent else "failed", is_error=True, protocol_error="mcp_protocol_error",
                                reason_code="timeout" if timeout else "mcp_protocol_error", result_received=False, may_have_executed=sent)
        except Exception as exc:
            result = ToolResult(**identity, status="unknown" if sent else "failed", is_error=True,
                                reason_code=_transport_reason(exc) or ("result_unknown" if sent else "transport_offline"), result_received=False, may_have_executed=sent)
        if not result.result_received or result.reason_code == "output_schema_invalid":
            self.invalidate(server_name, disconnect=sent)
        result.completed_at = utc_now()
        result.duration_seconds = time.monotonic() - monotonic
        self.last_call_result = result
        logger.info("MCPC: Tool finished status={} duration={:.3f}", result.status, result.duration_seconds)
        return result

    async def aclose(self) -> None:
        """Closes all active server connections."""
        logger.info(
            f"MCPC: Closing client instance and {len(self.active_sessions)} active connections..."
        )
        await self.exit_stack.aclose()
        self._verified_sessions.clear()
        self.active_sessions.clear()
        self._list_tools_cache.clear()  # Clear cache on close
        self.discovery_results.clear()
        self.exit_stack = AsyncExitStack()
        logger.info("MCPC: Client instance closed.")

    async def __aenter__(self) -> "MCPClient":
        """Enter the async context manager."""
        return self

    async def __aexit__(self, exc_type, exc_value, traceback) -> None:
        """Exit the async context manager."""
        await self.aclose()
        if exc_type:
            logger.error("MCPC: Async context failed; raw error omitted.")
