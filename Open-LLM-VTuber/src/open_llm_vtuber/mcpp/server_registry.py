"""MCP Server Manager for Open-LLM-Vtuber."""

import shutil
import sys
import json
import os
import math
from urllib.parse import urlsplit

from datetime import timedelta
from pathlib import Path
from typing import Dict, Optional, Union, Any
from loguru import logger

from kuro_launcher import split_services
from .types import MCPServer
from .utils.path import validate_file

SCHEDULE_ENTRY = Path(__file__).resolve().parents[3] / "local_mcp" / "schedule_tools_server.py"
DEFAULT_CONFIG_PATH = "mcp_servers.json"
DEFAULT_TIMEOUT_SECONDS = 30
# Allow the 60s Web research budget and the observed ~90s OMI terminal
# response to finish. Explicit operator timeouts still take precedence.
OWNER_TIMEOUT_SECONDS = {"kuro-web": 75, "omi-search": 120}

# Old installations omitted expected_name. Keep the original pairs pinned,
# especially the workspace credential destination. New owners need no entry.
_LEGACY_HTTP = {
    "memory-core": ("http://127.0.0.1:18818/mcp", "memory-core-mcp"),
    "personal-asset-os": ("http://127.0.0.1:18876/mcp/", "Personal Asset OS"),
    "project-workspace": ("http://127.0.0.1:18787/mcp", "gpt-project-workspace-mcp"),
    "japanese-study": ("http://127.0.0.1:18790/mcp", "japanese-study-mcp"),
    "english-study": ("http://127.0.0.1:18886/mcp", "english-study-mcp"),
    "listening-audio": ("http://127.0.0.1:18810/mcp", "listening-audio"),
    "omi-search": ("http://127.0.0.1:18797/mcp", "omi-search-mcp"),
}
# Compatibility exports for existing inventory readers.
HTTP_ENDPOINTS = {k: v[0] for k, v in _LEGACY_HTTP.items()}
HTTP_SERVER_NAMES = {k: v[1] for k, v in _LEGACY_HTTP.items()}
HTTP_READ_TOOLS = {
    "memory-core": (
        "search", "fetch", "memory_fetch_record_revision", "memory_list_record_links",
        "memory_overview", "memory_detect_duplicates", "memory_list_collections", "memory_get_collection",
    ),
    "personal-asset-os": (
        "get_asset_overview", "list_asset_accounts", "list_asset_positions",
        "list_recent_asset_transactions", "get_pending_financial_events",
        "get_reconciliation_status", "get_asset_system_status",
    ),
}
HTTP_FORBIDDEN_ARGS = frozenset({"url", "uri", "endpoint", "headers", "auth", "token", "client_token",
                               "scope", "scopes", "command", "env", "cwd", "transport"})


def tool_operation(tool) -> str:
    """Interpret owner hints consistently at discovery and before dispatch."""
    hint = tool.annotations
    if hint is not None:
        if hint.destructiveHint is True:
            return "destructive"
        if hint.readOnlyHint is True:
            return "read"
        if hint.readOnlyHint is False:
            return "write"
    return "owner_defined"


def http_tool_is_read_only(server_name, tool) -> bool:
    return tool.name in HTTP_READ_TOOLS.get(server_name, ()) and tool_operation(tool) == "read"


def http_arguments_allowed(server_name, args) -> bool:
    return (isinstance(args, dict) and not HTTP_FORBIDDEN_ARGS.intersection(args)
            and not (server_name == "memory-core" and args.get("sensitivity") == "restricted"))


def validate_http_server(server: MCPServer) -> None:
    url = server.url
    if not isinstance(url, str):
        raise ValueError("http_endpoint_denied")
    parsed = urlsplit(url)
    if (not parsed.port or url != f"http://127.0.0.1:{parsed.port}{parsed.path}"
            or not parsed.path.startswith("/") or ".." in parsed.path.split("/")
            or "?" in url or "#" in url or chr(92) in url):
        raise ValueError("http_endpoint_denied")
    legacy = _LEGACY_HTTP.get(server.name)
    if legacy and (url, server.expected_name) != legacy:
        raise ValueError("http_endpoint_denied")
    if not legacy and url.rstrip("/") in {u.rstrip("/") for u, _ in _LEGACY_HTTP.values()}:
        raise ValueError("http_endpoint_denied")
    if (not isinstance(server.expected_name, str) or not server.expected_name.strip()
            or server.transport != "streamable_http" or server.command or server.args
            or server.env or server.cwd or type(server.require_read_only) is not bool):
        raise ValueError("http_server_config_denied")
    allowed = server.allowed_tools
    if allowed is not None and (not isinstance(allowed, list)
                                or not all(isinstance(n, str) and n for n in allowed)):
        raise ValueError("http_server_config_denied")
    if server.name in HTTP_READ_TOOLS and (
            not server.require_read_only or sorted(allowed or []) != sorted(HTTP_READ_TOOLS[server.name])):
        raise ValueError("http_server_config_denied")


def _normalize_timeout(value: Any) -> timedelta:
    """Normalize JSON timeout values into the type expected by mcp.ClientSession."""
    if isinstance(value, timedelta):
        return value
    if value is None:
        return timedelta(seconds=DEFAULT_TIMEOUT_SECONDS)
    if isinstance(value, (int, float)):
        seconds = float(value)
    elif isinstance(value, str):
        try:
            seconds = float(value.strip())
        except ValueError:
            logger.warning(
                f"MCPSR: Invalid timeout value '{value}'. Using default timeout."
            )
            return timedelta(seconds=DEFAULT_TIMEOUT_SECONDS)
    else:
        logger.warning(
            f"MCPSR: Unsupported timeout type '{type(value).__name__}'. Using default timeout."
        )
        return timedelta(seconds=DEFAULT_TIMEOUT_SECONDS)

    if not math.isfinite(seconds) or seconds <= 0:
        logger.warning(
            f"MCPSR: Non-positive timeout value '{value}'. Using default timeout."
        )
        return timedelta(seconds=DEFAULT_TIMEOUT_SECONDS)
    return timedelta(seconds=seconds)


class ServerRegistry:
    """MCP Server Manager for managing server files."""

    def __init__(self, config_path: str | Path = DEFAULT_CONFIG_PATH) -> None:
        """Initialize the MCP Server Manager."""
        try:
            config_path = validate_file(config_path, ".json")
        except ValueError:
            logger.error(
                f"MCPSR: File '{config_path}' does not exist, or is not a json file."
            )
            raise ValueError(
                f"MCPSR: File '{config_path}' does not exist, or is not a json file."
            )

        self.config: Dict[str, Union[str, dict]] = json.loads(
            config_path.read_text(encoding="utf-8")
        )

        self.servers: Dict[str, MCPServer] = {}

        self.npx_available = self._detect_runtime("npx")
        self.uvx_available = self._detect_runtime("uvx")
        self.node_available = self._detect_runtime("node")

        self.split_mode = "legacy"
        if config_path.resolve() == SCHEDULE_ENTRY.parents[1] / DEFAULT_CONFIG_PATH:
            self.split_mode = os.environ.get(split_services.MODE_ENV) or split_services.mode(SCHEDULE_ENTRY.parents[2])
            if self.split_mode not in {"legacy", "split"}:
                raise ValueError("invalid_desktop_mcp_mode")
            self.config.setdefault("mcp_servers", {}).setdefault("kuro-schedule", {"transport": "core_stdio"})
        self.load_servers()
        if self.split_mode == "split":
            self._load_split_services()

    def _load_split_services(self):
        for owner in split_services.PROJECTS:
            existing = self.servers.get(owner)
            parser = split_services.PARSERS.get(owner)
            if not parser and existing is None:
                continue  # Preserve disabled, missing and rejected registrations.
            python, entry = split_services.command(owner)
            env = None
            if parser:
                env = {"MCP_PARSER_ROOTS": str(Path(entry).parent / "inbox")}
            elif owner == "kuro-mail":
                env = {"KURO_GMAIL_PRIVATE_DIR": split_services.mail_private_dir(SCHEDULE_ENTRY.parents[1])}
                for key in ("KURO_MAIL_STATUS_FILE", "KURO_MAIL_WORK_FILE"):
                    if os.environ.get(key):
                        env[key] = os.environ[key]
            elif owner == "kuro-web":
                env = existing.env
            self.servers[owner] = MCPServer(
                name=owner, expected_name=owner, command=python, args=["-B", entry], env=env,
                allowed_tools=[parser] if parser else existing.allowed_tools,
                require_read_only=True if parser else existing.require_read_only,
                # Documents may synchronously OCR many pages. Media acknowledges
                # a deferred call within 15s and uses short polls for long ASR.
                call_timeout=timedelta(minutes=30) if owner == "document-parser" else None,
                timeout=existing.timeout if existing else timedelta(seconds=75),
            )

    def _detect_runtime(self, target: str) -> bool:
        """Check if a runtime is available in the system PATH."""
        founded = shutil.which(target)
        return True if founded else False

    def load_servers(self) -> None:
        """Load servers from the config file."""
        servers_config: Dict[str, Dict[str, Any]] = self.config.get("mcp_servers", {})
        if not isinstance(servers_config, dict):
            raise ValueError("MCP server configuration must be an object.")
        if servers_config == {}:
            logger.warning("MCPSR: No servers found in the config file.")
            return

        for server_name, server_details in servers_config.items():
            if server_name == "omi-market":
                logger.warning("MCPSR: Retired market server cannot be started.")
                continue
            if not isinstance(server_details, dict):
                continue
            timeout = server_details.get("timeout", OWNER_TIMEOUT_SECONDS.get(server_name))
            transport = server_details.get("transport", "stdio")
            if server_name == "kuro-schedule":
                if server_details == {"transport": "core_stdio"}:
                    self.servers[server_name] = MCPServer(name=server_name, command=sys.executable,
                        args=[str(SCHEDULE_ENTRY)], timeout=timedelta(seconds=75))
                continue
            if transport == "streamable_http":
                try:
                    # HTTP has no command, environment, headers, auth or client options.
                    if set(server_details) - {"transport", "url", "expected_name", "timeout", "allowed_tools", "require_read_only"}:
                        raise ValueError("http_config_fields_denied")
                    server = MCPServer(
                        name=server_name, command="", transport=transport, url=server_details.get("url"),
                        expected_name=server_details.get("expected_name", HTTP_SERVER_NAMES.get(server_name)),
                        timeout=_normalize_timeout(timeout),
                        allowed_tools=server_details.get("allowed_tools"),
                        require_read_only=server_details.get("require_read_only", False),
                    )
                    validate_http_server(server)
                except (ValueError, TypeError):
                    logger.warning("MCPSR: Invalid HTTP MCP configuration; server disabled.")
                    continue
                self.servers[server_name] = server
                continue
            if transport != "stdio" or server_name in HTTP_READ_TOOLS or "url" in server_details:
                logger.warning("MCPSR: Invalid MCP transport; server disabled.")
                continue
            if type(server_details.get("require_read_only", False)) is not bool:
                logger.warning("MCPSR: Invalid read-only annotation requirement; server disabled.")
                continue
            allowed_tools = server_details.get("allowed_tools")
            if allowed_tools is not None and (not isinstance(allowed_tools, list) or not all(isinstance(name, str) and name for name in allowed_tools)):
                logger.warning("MCPSR: Invalid configured tool allowlist; server disabled.")
                continue
            if "command" not in server_details or "args" not in server_details:
                logger.warning(
                    f"MCPSR: Invalid server details for '{server_name}'. Ignoring."
                )
                continue

            command = server_details["command"]
            args, env = server_details["args"], server_details.get("env")
            if (not isinstance(command, str) or not command or
                not isinstance(args, list) or not all(isinstance(arg, str) for arg in args) or
                (env is not None and (not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items())))):
                logger.warning("MCPSR: Invalid command arguments or environment; server disabled.")
                continue
            if command == "npx":
                if not self.npx_available:
                    logger.warning(
                        f"MCPSR: npx is not available. Cannot load server '{server_name}'."
                    )
                    continue
            elif command == "uvx":
                if not self.uvx_available:
                    logger.warning(
                        f"MCPSR: uvx is not available. Cannot load server '{server_name}'."
                    )
                    continue

            elif command == "node":
                if not self.node_available:
                    logger.warning(
                        f"MCPSR: node is not available. Cannot load server '{server_name}'."
                    )
                    continue

            child_env = {key: os.path.expandvars(value) for key, value in (env or {}).items()}
            if server_name == "project-workspace":
                # The stdio owner alone validates these operator-supplied scope and journal paths.
                for key in ("WORKSPACE_MCP_WRITE_POLICY", "WORKSPACE_MCP_WRITE_STATE_DIR"):
                    if key not in child_env and key in os.environ:
                        child_env[key] = os.environ[key]
            self.servers[server_name] = MCPServer(
                name=server_name,
                command=command,
                args=server_details["args"],
                env=child_env or None,
                allowed_tools=allowed_tools,
                require_read_only=server_details.get("require_read_only", False),
                cwd=server_details.get("cwd", None),
                timeout=_normalize_timeout(timeout),
            )
            logger.debug(f"MCPSR: Loaded server: '{server_name}'.")

    def remove_server(self, server_name: str) -> None:
        """Remove a server from the available servers."""
        try:
            self.servers.pop(server_name)
            logger.info(f"MCPSR: Removed server: {server_name}")
        except KeyError:
            logger.warning(f"MCPSR: Server '{server_name}' not found. Cannot remove.")

    def get_server(self, server_name: str) -> Optional[MCPServer]:
        """Get the server by name."""
        return self.servers.get(server_name, None)
