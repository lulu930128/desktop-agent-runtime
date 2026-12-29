import asyncio
import json
import re
import time

from loguru import logger
from copy import deepcopy
from .tool_catalog_manager import ToolCatalog, ToolRoute, normalize_thinking_power
from .turn_scope import TurnScope
from .server_registry import tool_operation
from .discovery_progress import DiscoveryProgress
from .tool_directory import DirectoryPage
from .tool_identity import split_identity, canonical_id, legacy_canonical
from typing import Dict, Any, List, Literal

from .types import FormattedTool
from .tool_schema import validate_arguments, schema_digest

DISCOVERY = "kuro_discover"
DISCOVERY_DESCRIPTION = (
    "Browse services/categories, then search or list one service. Load exact canonical names for the NEXT call. "
    "Use service to browse an owner; if load names a service, choose individual canonical names from its results. "
    "Use call_as to execute. Discovery alone retrieves no domain data. mode=append retains earlier tools; "
    "replace (default) replaces all or just the specified service. Confirmation-required tools need user approval. "
    "Use detail=full for descriptions, owner instructions and output contracts; follow next_offset for more. "
    "Public URLs: search_web then fetch_content(url or urls); compact by default, evidence/debug if supported. "
    "Workspace: workspace_info then read_file(root,path,format=binary,delivery=inline,length=0,includeSha256=true); pass file_ref as parser path in this turn. "
    "Personal files: use the active role's personal file tools. Reuse owner IDs, cursors, units and receipts verbatim."
)
DISCOVERY_SCHEMA = {"type": "object", "properties": {
    "query": {"type": "string"}, "service": {"type": "string"},
    "load": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
    "mode": {"type": "string", "enum": ["append", "replace"], "description": "Selection update when load is present."},
    "detail": {"type": "string", "enum": ["services", "tools", "full"], "description": "Default: services for browse, tools for search/service."},
    "available_only": {"type": "boolean", "description": "Default true. Includes confirmation-required tools."},
    "offset": {"type": "integer", "minimum": 0, "description": "Continue the same query and filters."},
    "refresh": {"type": "boolean"}}, "additionalProperties": False}


def model_request(args):
    if not isinstance(args, dict):
        return args
    detail = "tools" if any(key in args for key in ("service", "query", "load")) else "services"
    return {"detail": detail, "available_only": True, **args}


class ToolSelection:
    """Provider schemas and unresolved side effects scoped to one interaction loop."""
    def __init__(self, manager, mode, scope=TurnScope()):
        self.scope = scope
        self.manager = manager
        self.mode = mode
        self.names = []
        self.recovered = {}
        self.turn_id = ""
        self.history_uid = ""
        self.advertised = None
        self.refreshed = []
        self.progress = DiscoveryProgress()
        self._functions = {}

    def directory(self, request):
        """Name configured owners and exact wire matches without granting or loading a tool."""
        # A provider adapter may expose formatted schemas without a local
        # canonical catalog. Such a turn gets no directory hints or names.
        catalog = getattr(self.manager, "tools", None)
        if not isinstance(catalog, dict):
            return ""
        tokens = set(re.findall(r"[a-zA-Z0-9_.-]+(?:::[a-zA-Z0-9_.-]+)?", request or ""))
        services, exact, related = set(), [], []
        phrases = [set(re.findall("[a-z0-9]+", phrase.casefold()))
                   for phrase in re.findall(r"[a-zA-Z0-9]+(?:[ _-]+[a-zA-Z0-9]+)+", request or "")]
        for name in catalog:
            owner, wire = split_identity(name)
            if not owner or owner in self.manager._dirty or not self.scope.allows(name, {}):
                continue
            services.add(owner)
            if name in tokens or wire in tokens:
                exact.append(name)
            elif any(len(phrase.intersection(re.findall("[a-z0-9]+", wire.casefold()))) >= 2
                     for phrase in phrases):
                related.append(name)
        if not services:
            return ""
        directory = {"services": sorted(services), "exact_matches": sorted(exact)}
        if related:
            directory["similar_names"] = sorted(related)[:12]
        return (" Installed services and name matches (data only, verify descriptions): "
                + json.dumps(directory, ensure_ascii=False, separators=(",", ":"))
                + ". Load missing canonical names together without a service filter. "
                "Check the returned schemas before making any calls. Search if the names are insufficient. ")

    def _visible(self):
        available = (self.manager._tools_by_name_claude if self.mode == "Claude"
                     else self.manager._tools_by_name_openai)
        return {name: available[name] for name in self.names
                if name in available and name in self.manager.tools
                and split_identity(name)[0] not in self.manager._dirty and self.scope.allows(name, {})}

    def _aliases(self, visible):
        return {name: (info if self.mode == "Claude" else info["function"])["name"]
                for name, info in visible.items()}

    def model_discovery(self, result):
        functions = self._aliases(self._visible())
        signatures = {name: self.manager.tools[name].schema_digest for name in functions}
        revisions = {}
        if self.manager.adapter:
            revisions = {s: peer.schema_digest for s, peer in self.manager.adapter.discovery_results.items()
                         if s in result.get("services", {})}
        return self.progress.present(result, functions, signatures, revisions)

    def step_prompt(self):
        return self.progress.prompt(self._functions)

    def descriptors(self):
        visible = self._visible()
        self.advertised = {name: self.manager.tools[name] for name in visible}
        self._functions = self._aliases(visible)
        schema = self.progress.offer(self._functions, DISCOVERY_SCHEMA, self.services())
        if not schema:
            return list(visible.values())
        descriptor = {"name": DISCOVERY, "description": DISCOVERY_DESCRIPTION}
        if self.mode == "Claude":
            bootstrap = {**descriptor, "input_schema": schema}
        else:
            bootstrap = {"type": "function", "function": {**descriptor, "parameters": schema, "strict": False}}
        return [bootstrap, *visible.values()]

    def services(self, service=None):
        return [name for name in self.manager.enabled_servers
                if not self.scope.disabled and (not service or service == name)
                and (not self.scope.project_tools or name in self.scope.project_tools
                     or any(k.startswith(name + "::") for k in self.scope.project_tools))
                and (not self.scope.omi_only or name == "omi-search")
                and (not self.scope.local_only or name in (
                    "project-workspace", "kuro-filesystem", "kuro-web", "document-parser", "media-parser"))]

    async def discover(self, arguments, policy):
        validate_arguments(DISCOVERY_SCHEMA, arguments)
        service = arguments.get("service")
        services = self.services(service)
        load = arguments.get("load", [])
        owners_to_browse = {name for name in load if name in self.manager.enabled_servers}
        if not service and load and all(name in owners_to_browse for name in load):
            services = [name for name in services if name in owners_to_browse]
        if arguments.get("refresh"):
            await self.manager.refresh(services)
            self.refreshed = services
        else:
            await self.manager.refresh_changed(services)
        inventory = self.manager.inventory(policy)
        known_rows = {row["name"]: row for row in inventory["tools"]}
        if self.scope.project_tools:
            inventory["tools"] = [r for r in inventory["tools"] if r["service"] in self.scope.project_tools
                                  or r["name"] in self.scope.project_tools]
            inventory["services"] = {s: v for s, v in inventory["services"].items() if s in services}
        rows = [r if self.scope.allows(r["name"], {}) else
                dict(r, allowed=False, reason_code="turn_source_restricted") for r in inventory["tools"]]
        allowed = {r["name"] for r in rows if r["allowed"] or
                   (r["reason_code"] == "confirmation_required" and r["name"] in self.manager.tools)}
        self.names = [n for n in self.names if n in allowed]
        if not owners_to_browse and service and service in services and self.manager.adapter:
            peer = self.manager.adapter.discovery_results.get(service)
            if getattr(peer, "retry_after", None) is not None:
                return {"status": "unavailable", "services": {service: inventory["services"][service]},
                        "loaded": list(self.names)}
        unavailable = {}
        service_loads = {}
        selectable_owners = {split_identity(name)[0] for name in allowed}
        requested = []
        if "load" in arguments:
            for name in load:
                # An owner-scoped wire name identifies the same tool as its canonical ID.
                canonical = canonical_id(service, name) if service and name and "::" not in name else name
                canonical = self.manager.resolve_tool_name(canonical)
                owner = split_identity(canonical)[0]
                if name in owners_to_browse and canonical not in known_rows:
                    if service and service != name:
                        code = "service_filter_mismatch"
                    elif name not in services:
                        code = "turn_source_restricted"
                    elif name in selectable_owners:
                        code = "select_tool"
                    else:
                        code = inventory["services"][name]["reason"] or "no_selectable_tools"
                    service_loads[name] = code
                elif canonical in allowed and (not service or owner == service):
                    if canonical not in requested:
                        requested.append(canonical)
                else:
                    row = known_rows.get(canonical)
                    if service and owner != service:
                        code = "service_filter_mismatch"
                    elif ((owner in self.manager.enabled_servers and owner not in services)
                          or not self.scope.allows(canonical, {})):
                        code = "turn_source_restricted"
                    else:
                        peer_reason = inventory["services"].get(owner, {}).get("reason")
                        code = (row or {}).get("reason_code") or peer_reason or "unknown_tool"
                    unavailable[canonical] = code
            if requested or not load:
                retained = [name for name in self.names if split_identity(name)[0] != service] if service else []
                if arguments.get("mode") == "append":
                    retained = self.names
                self.names = list(dict.fromkeys([*retained, *requested]))
        query = arguments.get("query", "").casefold().split()
        detail = arguments.get("detail", "tools" if service_loads else None)
        compact = detail is not None
        available_only = arguments.get("available_only", compact)
        if compact:
            rows = [row for row in rows if row["reason_code"] != "turn_source_restricted"]
        if available_only:
            rows = [row for row in rows if row["name"] in allowed or row["name"] in unavailable]
        catalog = self.manager._tool_catalog
        if compact and catalog is None:
            catalog = self.manager._tool_catalog = ToolCatalog.load_default()
        page = DirectoryPage(rows, catalog, " ".join(query),
                             self.manager.adapter.discovery_results if self.manager.adapter else {}) if compact else None
        directory = {}
        for row in rows:
            owner = row["service"]
            if (service and service != owner) or (available_only and row["name"] not in allowed):
                continue
            item = directory.setdefault(owner, {"count": 0, "categories": page.categories.get(owner, []) if page else []})
            item["count"] += 1
        if compact and not available_only:
            for owner, info in inventory["services"].items():
                if (not service or service == owner) and owner in services:
                    directory.setdefault(owner, {"count": info["count"], "reason": info["reason"]})
        if detail == "services" and not query and "load" not in arguments:
            return {"status": "discovered", "services": directory, "loaded": list(self.names)}
        # Show source-defined choices before loading a schema. Similar tool
        # descriptions alone may not distinguish filters or origins.
        for row in rows:
            info = self.manager.tools.get(row["name"])
            if detail == "full" and info:
                row["parameters"] = list(info.input_schema.get("properties", {}))
            row["choices"] = {key: prop["enum"] for key, prop in
                              (info.input_schema.get("properties", {}) if info else {}).items()
                              if isinstance(prop, dict) and "enum" in prop}

        selected = requested if service_loads else self.names
        candidates = [r for r in rows if ("load" not in arguments or (query and not service_loads) or r["name"] in selected)
                      and (not service or r["service"] == service)]
        matches, suggestions = candidates, []
        if query:
            # First preserve literal AND semantics. For a near miss, rank by distinct
            # terms covered, preferring a name match to incidental schema words.
            # Suggestions never silently load a tool or cross an owner filter.
            matches = []
            best = (0, 0)
            terms = set(query)
            for row in candidates:
                info = self.manager.tools.get(row["name"])
                schema = json.dumps(info.input_schema, ensure_ascii=False) if info else ""
                name = row["name"].casefold()
                text = " ".join((name, row["description"], schema)).casefold()
                score = (sum(term in text for term in terms), sum(term in name for term in terms))
                if score[0] == len(terms) or (page and row["name"] in page.recommended):
                    matches.append(row)
                elif row["name"] in allowed and score[0]:
                    if score > best:
                        suggestions, best = [], score
                    if score == best:
                        suggestions.append(row)
        browse_owners = {owner for owner, code in service_loads.items() if code == "select_tool"}
        if browse_owners:
            shown_names = {row["name"] for row in matches}
            matches += [row for row in rows if row["service"] in browse_owners
                        and row["name"] in allowed and row["name"] not in shown_names]
        # The model has already named the owner and the exact read operation.
        # Offer that schema on its *next* call. Do not replace the model's other
        # selections, change what's advertised this round, or dispatch anything.
        if query and "load" not in arguments and not arguments.get("refresh") and len(matches) == 1:
            match = matches[0]
            name = match["name"]
            owner, wire = split_identity(name)
            identified = name.casefold() in query or (
                wire.casefold() in query and (owner == service or owner.casefold() in query)
            )
            if (identified and match["allowed"] and match["operation"] == "read"
                    and name in self.manager.tools and name not in self.names):
                self.names.append(name)
        owners = {self.manager.tools[n].related_server for n in self.names if n in self.manager.tools}
        if service and any(r["service"] == service and r["name"] in allowed for r in rows):
            owners.add(service)
        instructions = {s: result.instructions for s, result in
                        (self.manager.adapter.discovery_results.items() if self.manager.adapter else ())
                        if s in owners and result.instructions}
        failures = [*unavailable.values(), *(code for code in service_loads.values() if code != "select_tool")]
        status = ("partial" if requested or browse_owners else "unavailable") if failures else "discovered"
        if status == "unavailable" and len(set(failures)) == 1:
            reason_code = failures[0]
        else:
            reason_code = status
        outputs = {n: self.manager.tools[n].output_schema for n in self.names
                   if self.manager.tools[n].output_schema is not None}
        # A literal miss (including translated queries) is not an empty registry.
        index = []
        if not compact and not matches and (query or unavailable):
            if suggestions:
                index = [{k: r[k] for k in ("name", "description", "choices")} for r in suggestions]
            else:
                # An unmatched translation can still be resolved via canonical IDs.
                index = [{"name":r["name"]} for r in rows
                         if r["name"] in allowed and (not service or r["service"] == service)]
        if detail == "services" and query and "load" not in arguments:
            owners = {row["service"] for row in matches}
            return {"status": status, "services": {key: item for key, item in directory.items() if key in owners},
                    "loaded": list(self.names)}
        if compact:
            offset = arguments.get("offset", 0)
            page_size = 12
            options = matches if matches else suggestions
            full = detail == "full"
            shown = page.page(options, query, offset, full)
            result = {"status": status, "loaded": list(self.names)}
            if status == "unavailable":
                result["reason_code"] = reason_code
            if service_loads:
                result["service_loads"] = service_loads
            if browse_owners:
                result["recovery"] = "Choose specific canonical tool names from matches and pass them in load. Service IDs only browse."
            if shown:
                result["matches" if matches else "available_on_miss"] = shown
            if offset + page_size < len(options):
                result["next_offset"] = offset + page_size
            if not options or (not service and not query and "load" not in arguments):
                result["services"] = directory
            if unavailable:
                details = {row["name"]: page.describe(row, full) for row in rows if row["name"] in unavailable}
                result.update(unavailable=list(unavailable), details=[
                    {**details.get(name, {"name": name}), "reason_code": code} for name, code in unavailable.items()])
                # Keep the actual offline/error reason for a named owner.
                for owner in {split_identity(name)[0] for name in unavailable}:
                    info = inventory["services"].get(owner)
                    if info and info.get("reason") and owner in services:
                        result.setdefault("services", {})[owner] = {"reason": info["reason"]}
            if not options and not unavailable and not service_loads:
                result["recovery"] = "Browse a listed service, use another query or load a known canonical name."
            if full:
                result.update(owner_instructions=instructions, output_schemas=outputs)
            elif instructions:
                result["owner_instructions"] = {s: value for s, value in instructions.items() if s in
                                                 {split_identity(n)[0] for n in self.names}}
            return result
        return {"available_on_miss": index, "output_schemas": outputs, "status": status, "services": inventory["services"], "loaded": list(self.names),
                "unavailable": list(unavailable), "details": [r for r in rows if r["name"] in unavailable],
                "recovery": "Use loaded schemas on the next call. Browse the service for unavailable names." if unavailable else "",
                "owner_instructions": instructions,
                "matches": [{k: r[k] for k in ("name", "operation", "allowed", "reason_code", "description", "choices")} for r in matches]}


class ToolManager:
    """Tool Manager for managing pre-formatted tools for different LLM APIs."""

    def __init__(
        self,
        formatted_tools_openai: List[Dict[str, Any]] = None,
        formatted_tools_claude: List[Dict[str, Any]] = None,
        initial_tools_dict: Dict[str, FormattedTool] = None,
        tool_catalog: ToolCatalog | None = None,
        thinking_power: str = "normal",
    ) -> None:
        """Initialize the Tool Manager with pre-formatted tool lists."""
        # Store the raw tool data (optional, for get_tool)
        self.tools: Dict[str, FormattedTool] = deepcopy(initial_tools_dict or {})

        # Store the pre-formatted lists
        self._formatted_tools_openai: List[Dict[str, Any]] = (
            deepcopy(formatted_tools_openai or [])
        )
        self._formatted_tools_claude: List[Dict[str, Any]] = (
            deepcopy(formatted_tools_claude or [])
        )
        openai_tools_by_api_name = {
            tool.get("function", {}).get("name"): tool
            for tool in self._formatted_tools_openai
            if tool.get("function", {}).get("name")
        }
        self._openai_api_to_tool_name: Dict[str, str] = {}
        self._tools_by_name_openai: Dict[str, Dict[str, Any]] = {}
        for canonical_name, tool_info in self.tools.items():
            api_name = getattr(tool_info, "api_name", "") or canonical_name
            if api_name in openai_tools_by_api_name:
                self._openai_api_to_tool_name[api_name] = canonical_name
                self._tools_by_name_openai[canonical_name] = openai_tools_by_api_name[
                    api_name
                ]

        claude_by_alias = {tool.get("name"): tool for tool in self._formatted_tools_claude}
        self._tools_by_name_claude = {
            canonical: claude_by_alias[info.api_name or canonical]
            for canonical, info in self.tools.items() if (info.api_name or canonical) in claude_by_alias
        }
        self.adapter = None
        self.enabled_servers = []
        self._refresh_lock = asyncio.Lock()
        self._dirty = {}
        self._tool_catalog = tool_catalog
        self._thinking_power = normalize_thinking_power(thinking_power)
        self._last_route: ToolRoute | None = None
        self._last_inventory_question = False

        logger.info(
            f"ToolManager initialized with {len(self._formatted_tools_openai)} OpenAI tools and {len(self._formatted_tools_claude)} Claude tools."
        )

    def bind_discovery(self, adapter, enabled_servers):
        self.adapter = adapter
        self.enabled_servers = list(enabled_servers)

    def invalidate(self, service):
        if service in self.enabled_servers:
            self._dirty[service] = object()

    def observe(self, service, result):
        old = self.adapter.discovery_results.get(service) if self.adapter else None
        if not old or (old.schema_digest, old.instructions) != (result.schema_digest, result.instructions):
            self.invalidate(service)

    async def refresh_changed(self, services=None):
        await self.refresh(services, changed_only=True)

    async def refresh(self, services=None, *, changed_only=False):
        if self.adapter is None:
            return
        async with self._refresh_lock:
            services = self.enabled_servers if services is None else services
            if changed_only:
                # Recheck after taking the lock so concurrent inventory and
                # chat requests share one recovery attempt for each owner.
                now = time.monotonic()
                due = {name for name, peer in self.adapter.discovery_results.items()
                       if getattr(peer, "retry_after", None) is not None and peer.retry_after <= now}
                services = [name for name in services if name in self._dirty or name in due]
            if not services:
                return
            # Build in isolation so readers never see a half-refreshed index.
            from .tool_adapter import ToolAdapter
            adapter = ToolAdapter(self.adapter.server_registery)
            adapter.schema_profile = self.adapter.schema_profile
            pending = dict(self._dirty)
            _, updated = await adapter.get_server_and_tool_info(services)
            # Keep other owners' snapshots when refreshing a single service.
            for service, result in self.adapter.discovery_results.items():
                if service not in services:
                    adapter.discovery_results[service] = result
            if "project-workspace" not in services:
                adapter.workspace_scope = self.adapter.workspace_scope
            adapter.exposure_errors.update({n: reason for n, reason in self.adapter.exposure_errors.items()
                                            if split_identity(n)[0] not in services})
            tools = {n: deepcopy(info) for n, info in self.tools.items() if info.related_server not in services}
            tools.update(updated)
            openai, claude = await asyncio.to_thread(adapter.format_tools_for_api, tools)
            adapter.schema_errors.update({n: reason for n, reason in self.adapter.schema_errors.items()
                                          if split_identity(n)[0] not in services})
            adapter._last_formatted_tools_dict = tools
            fresh = ToolManager(openai, claude, tools, self._tool_catalog, self._thinking_power)
            fresh.bind_discovery(adapter, self.enabled_servers)
            fresh._refresh_lock = self._refresh_lock
            fresh._dirty = {k: token for k, token in self._dirty.items()
                            if k not in services or pending.get(k) is not token}
            self.__dict__.update(fresh.__dict__)

    def inventory(self, policy):
        services, rows = {}, []
        discovered = self.adapter.discovery_results if self.adapter else {}
        for service in self.enabled_servers:
            result = discovered.get(service)
            if service in self._dirty:
                services[service] = dict(connected=False, count=None, reason="refresh_required")
                continue
            services[service] = {"connected": bool(result and result.complete),
                                 "count": len(result.tools) if result and result.complete else None,
                                 "reason": result.reason if result else "not_configured",
                                 "observed_at": result.observed_at if result else "",
                                 "peer_name": getattr(result, "peer_name", ""),
                                 "peer_version": getattr(result, "peer_version", ""),
                                 "schema_digest": getattr(result, "schema_digest", "")}
        if "project-workspace" in services and getattr(self.adapter, "workspace_scope", None):
            services["project-workspace"]["scope"] = dict(self.adapter.workspace_scope)
        for service, result in discovered.items():
            if not result.complete or service in self._dirty:
                continue
            for tool in result.tools:
                name = canonical_id(service, tool.name)
                decision = policy.check(name, {})
                exposed = name in self.tools
                hint = tool.annotations
                rows.append({"name": name, "service": service, "label": tool.title or (hint.title if hint else None) or tool.name,
                             "description": tool.description or "",
                             "input_schema_sha256": schema_digest(tool.inputSchema),
                             "output_schema_sha256": schema_digest(tool.outputSchema),
                             "model_exposed": exposed,
                             "operation": tool_operation(tool), "allowed": exposed and decision.allowed,
                             "reason_code": decision.reason_code if exposed else
                             self.adapter.schema_errors.get(name) or self.adapter.exposure_errors.get(name, "not_model_exposed")})
        if not self.adapter:
            for name, tool in self.tools.items():
                decision = policy.check(name, {})
                rows.append({"name": name, "service": tool.related_server, "description": tool.description or "",
                             "operation": "owner_defined", "allowed": decision.allowed, "reason_code": decision.reason_code})
        return {"services": services, "tools": rows, "policy_digest": policy.digest}

    def get_tool(self, tool_name: str) -> FormattedTool | None:
        """Get a tool's raw information by its name."""
        canonical_name = self.resolve_tool_name(tool_name)
        tool = self.tools.get(canonical_name)
        if isinstance(tool, FormattedTool):
            return tool
        logger.warning("TM: Tool unavailable in this snapshot.")
        return None

    def resolve_tool_name(self, tool_name: str) -> str:
        """Resolve provider-safe API names back to canonical MCP tool names."""
        if not isinstance(tool_name, str):
            return ""
        if tool_name in self.tools:
            return tool_name
        return self._openai_api_to_tool_name.get(tool_name, legacy_canonical(tool_name))

    def get_formatted_tools(
        self, mode: Literal["OpenAI", "Claude"], request_text: str | None = None
    ) -> List[Dict[str, Any]] | Any:
        """Get the pre-formatted list of tools for the specified API mode."""

        if mode == "OpenAI":
            if request_text is None:
                return self._formatted_tools_openai
            return self._route_formatted_tools(
                request_text,
                self._formatted_tools_openai,
                self._tools_by_name_openai,
            )
        elif mode == "Claude":
            if request_text is None:
                return self._formatted_tools_claude
            return self._route_formatted_tools(
                request_text,
                self._formatted_tools_claude,
                self._tools_by_name_claude,
            )

    def get_tool_catalog_prompt(self) -> str:
        # Legacy catalog API only. Live chat uses ToolSelection.
        self._tool_catalog = self._tool_catalog or ToolCatalog.load_default()
        return self._tool_catalog.format_prompt_summary(
            list(self.tools.keys()),
            thinking_power=self._thinking_power,
        )

    def get_last_route(self) -> ToolRoute | None:
        return self._last_route

    def get_last_route_prompt(self) -> str:
        # Legacy catalog API only. Live chat uses ToolSelection.
        self._tool_catalog = self._tool_catalog or ToolCatalog.load_default()
        route_prompt = self._tool_catalog.format_route_prompt(self._last_route)
        if not self._last_inventory_question:
            return route_prompt
        return (route_prompt + "\n\nTool inventory question: report the following "
                "discovered ToolManager snapshot, not merely the candidate tools "
                "exposed for this turn. Discovery is not proof of successful "
                "execution or permission denial. Do not invent tools, and do not "
                "claim multi_tool_use.parallel is an installed tool unless it "
                "appears in the discovered inventory.\n"
                + self.get_tool_catalog_prompt())

    def disable(self) -> None:
        """Disable native API tool exposure while keeping raw tools for prompt mode."""
        self._formatted_tools_openai = []
        self._formatted_tools_claude = []
        self._tools_by_name_openai = {}
        self._tools_by_name_claude = {}

    def _route_formatted_tools(
        self,
        request_text: str,
        full_tools: List[Dict[str, Any]],
        tools_by_name: Dict[str, Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        query = str(request_text or "").lower()
        compact = query.replace(" ", "")
        self._last_inventory_question = (
            "工具" in query or "tools" in query or "tool list" in query
            or "除了omi" in compact or "除了omi呢" in compact
        )
        # Legacy catalog API only. Live chat uses ToolSelection.
        self._tool_catalog = self._tool_catalog or ToolCatalog.load_default()
        if not self._tool_catalog.enabled:
            self._last_route = None
            return full_tools

        route = self._tool_catalog.route(
            request_text,
            list(tools_by_name.keys()),
            thinking_power=self._thinking_power,
        )
        self._last_route = route
        if not route.tool_names:
            logger.debug(f"Tool router selected no tools: {route.reason}")
            return []

        selected = [
            tools_by_name[name]
            for name in route.tool_names
            if name in tools_by_name
        ]
        logger.info(
            f"Tool router selected categories={route.categories}, tools={route.tool_names}"
        )
        return selected
