"""Projections and addressed commands for existing desktop owners."""
from __future__ import annotations

import asyncio
import os
import re
import time

from ..mcpp.tool_identity import canonical_id
from .projects import PREFERENCES, validate
from .receipts import digest
from .records import expect
from .store import pack


def tools(context):
    manager = context.tool_manager
    executor = context.tool_executor
    registry = getattr(context, "mcp_server_registery", None)
    registered = getattr(registry, "servers", {})
    inventory = executor.inventory() if manager and executor else {"services": {}, "tools": []}
    services = inventory["services"]
    schemas = {}
    if manager and manager.adapter:
        for name, result in manager.adapter.discovery_results.items():
            for tool in result.tools or ():
                schemas[canonical_id(name, tool.name)] = tool.inputSchema
    servers = []
    for name in sorted(set(registered) | set(services)):
        info = services.get(name, {})
        items = [dict(name=row["name"], description=row["description"], parameters=schemas.get(row["name"]),
                      available=row["allowed"], reason=row["reason_code"], operation=row["operation"],
                      exposed=row.get("model_exposed"), schema=row.get("output_schema_sha256"))
                 for row in inventory["tools"] if row["service"] == name]
        servers.append(dict(id=name, registered=name in registered, enabled=name in services,
                            connected=info.get("connected"), discovered=info.get("count"),
                            available=sum(item["available"] for item in items) if info.get("count") is not None else None,
                            version=info.get("peer_version") or None, lastDiscovery=info.get("observed_at") or None,
                            error=info.get("reason") or None, tools=items))
    return dict(servers=servers, policy=inventory.get("policy_digest"))


async def refresh(context, server, reconnect):
    manager = context.tool_manager
    expect(manager and manager.adapter and server in manager.enabled_servers, "REJECTED")
    expect(type(reconnect) is bool, "INVALID")

    def signatures(result):
        return {tool["name"]: digest(tool) for row in result["servers"] if row["id"] == server for tool in row["tools"]}

    before = signatures(tools(context))
    manager.invalidate(server)
    if reconnect:
        await context.mcp_client.retire(server)
    await manager.refresh([server])
    result = tools(context)
    after = signatures(result)
    confirmed = next(row for row in result["servers"] if row["id"] == server)["connected"]
    return dict(result, added=sorted(after.keys() - before.keys()),
                removed=sorted(before.keys() - after.keys()) if confirmed else [],
                changed=sorted(k for k in before.keys() & after.keys() if after[k] != before[k]),
                confirmed=bool(confirmed))


def memories(actor, history, project, query):
    from ..character_memory_manager import list_character_memories
    rows = list_character_memories(actor, history_uid=history, project_id=project, query_text=query, max_entries=150)
    result = []
    for row in rows:
        scope = {"global_user": "personal", "character": "role", "thread": "conversation"}.get(
            row.get("scope_level"), row.get("scope_level") or "role")
        result.append(dict(id=row["id"], text=row["content"], scope=scope,
                           actor=actor if scope in ("role", "conversation") else "",
                           project=project if scope == "project" else "",
                           history=history if scope == "conversation" else ""))
    return dict(memories=result)


async def tasks(journal, store, actor, job):
    from ..mcpp.schedule_transport import request
    rows = journal.overview(actor or None)["jobs"]
    result = [dict(id=row["id"], title=row["topic"], actors=row["actors"],
                   actor=actor or next(iter(row["actors"]), ""), state=row["state"],
                   error=row.get("problem"), updated=row["updated"]) for row in rows]
    result += [dict(id=r["id"], request=r["id"], actor=r["actor"], history=r["history"], project=r["project"],
                    title=r.get("title") or r["history"], state=r["state"], error=r.get("error"),
                    updated=r["updated"]) for r in store.turns(actor or None)]
    response = dict(tasks=result)
    if not actor and (not job or job.startswith("agenda/")):
        agenda = await asyncio.to_thread(request, "agenda", timeout=2)
        if agenda.get("contract") == "kuro.core.agenda.v1":
            response["schedule"] = {key: agenda.get(key) for key in
                                    ("coverage", "limitations", "asOf", "startDate", "endDateExclusive", "total")}
            for item in agenda.get("items", []):
                identity = f"agenda/{item['id']}/{item.get('occurrence', '')}"
                detail = {k: item[k] for k in ("start", "end", "due", "occurrence", "kind", "timezone",
                                              "provider", "state", "title", "revision") if k in item}
                result.append(dict(id=identity, title=item["title"], state=item["state"], kind="schedule"))
                if job == identity:
                    response["detail"] = detail
        else:
            response["schedule"] = dict(coverage="unknown", error=agenda.get("code", "OFFLINE"))
    if job and "detail" not in response:
        expect(not job.startswith("agenda/"), "UNKNOWN")
        item = next((r for r in result if r["id"] == job), None)
        if item and item.get("request"):
            response["detail"] = store.receipt(item["actor"], job)
        else:
            detail = journal.detail(job)
            expect(not actor or actor in detail["actors"], "REJECTED")
            response["detail"] = detail
    return response


def validate_device(change):
    expect(isinstance(change, dict), "INVALID")
    action = change.get("action")
    fields = set(change) - {"action"}
    if action == "set-appearance":
        expect(fields and fields <= {"opacity", "scale", "alwaysOnTop", "x", "y"}, "INVALID")
        for field in fields:
            value = change[field]
            if field == "alwaysOnTop":
                expect(type(value) is bool, "INVALID")
            elif field in ("opacity", "scale"):
                low, high = (0, 100) if field == "opacity" else (20, 800)
                expect(type(value) in (int, float) and low <= value <= high, "INVALID")
            else:
                expect(type(value) is int and abs(value) < 2**53, "INVALID")
    elif action in ("set-game-mode", "set-force-ignore-mouse"):
        expect(fields == {"enabled"} and type(change["enabled"]) is bool, "INVALID")
    elif action in ("set-outfit", "set-expression"):
        key = "outfitId" if action == "set-outfit" else "expressionId"
        expect(fields == {key} and isinstance(change[key], str) and 0 < len(change[key]) <= 128, "INVALID")
    elif action == "set-playback":
        expect(fields == {"volume"} and type(change["volume"]) is int and 0 <= change["volume"] <= 100, "INVALID")
    else:
        expect(not fields and action in ("show-pet", "hide-pet", "arrange-pet"), "INVALID")


class Controls:
    def device(self, actor):
        row = self.store.read(("device", actor))
        row.pop("_sample", None)
        online = bool(self.desktop.recipients(actor)) and row.get("state") != "offline"
        if row.get("state") == "pending" and time.time() - row["sent"] > 15:
            row.update(state="unknown", error="ACK_TIMEOUT")
        return {**dict(id="desktop", request="", desired=None, state="idle"), **row, "online": online}

    async def command(self, actor, request, change):
        validate_device(change)
        uid, _ = self.target(actor)
        owner = self.desktop.parents.get(uid, uid)
        socket = self.host.client_connections.get(owner)
        before = self.device(actor)
        expect(before["state"] != "pending", "BUSY")
        row = dict(request=request, desired=change, sent=time.time(), actual=before.get("actual"),
                   state="pending" if socket else "offline",
                   _sample=self.store.read(("device", actor)).get("_sample", 0))
        self.store.put(("device", actor), row)
        if socket:
            try:
                await asyncio.wait_for(socket.send_text(pack(dict(type="workspace-device", actor=actor,
                                                                 request=request, desired=change))), 3)
            except Exception:
                current = self.store.read(("device", actor))
                if current.get("request") == request and current.get("state") == "pending":
                    self.store.put(("device", actor), dict(current, state="unknown", error="DELIVERY_UNKNOWN"))

    def ack(self, actor, args):
        row = self.device(actor)
        previous = self.store.read(("device", actor))
        stamp = args.get("sampledAt", 0)
        expect(type(stamp) is int and 0 <= stamp < 2**53, "INVALID")
        last = previous.get("_sample", 0)
        stale = bool(last and stamp <= last)
        request, state = args["request"], args["state"]
        expect(state in ("applied", "failed", "offline", "unknown"), "INVALID")
        if stale and not request:
            return dict(device=row)
        if request:
            expect(row["request"] == request and row["state"] in ("pending", "unknown"), "CONFLICT")
            error = args.get("error") or ""
            expect(isinstance(error, str) and re.fullmatch(r"[\w.:-]{0,128}", error), "INVALID")
            row.update(state=state, error=error or None)
        elif row["state"] != "pending":
            if state == "offline":
                row.update(state="offline", error="PET_OFFLINE")
            elif row["state"] == "offline":
                row.update(state="unknown" if row["request"] else "idle", error=None)
        actual = args.get("actual") or {}
        expect(isinstance(actual, dict) and len(pack(actual)) <= 32768, "INVALID")
        if actual.get("appearance"):
            appearance = actual["appearance"]
            expect(isinstance(appearance, dict) and appearance.get("agentId") == actor
                   and appearance.get("scope") == "actor", "CONFLICT")
        if state == "applied" and request and row["desired"]["action"] == "set-appearance":
            if any(actual.get("appearance", {}).get(k) != v for k, v in row["desired"].items() if k != "action"):
                row.update(state="unknown", error="PET_READBACK_MISMATCH")
        if not stale:
            row["actual"] = {k: v for k, v in actual.items() if k in {
                "visible", "gameMode", "ignoreMouse", "outfitId", "expressionId", "volume", "outfits",
                "expressions", "appearance"}}
        row.pop("online", None)
        row.pop("id", None)
        row["_sample"] = max(last, stamp)
        if row != previous:
            self.store.put(("device", actor), row)
        return dict(device=self.device(actor))

    @staticmethod
    def keys(actor, history):
        return {"global": ("global",), "role": ("role", actor),
                "conversation": ("conversation", actor, history)}

    def settings(self, actor, history, project, context, catalog=None, *, include_core=False):
        from .local_choices import candidates
        layers = {scope: self.store.read(key) for scope, key in self.keys(actor, history).items()}
        core = layers["global"].pop("coreInstructions", "")
        layers["project"] = {k: project[k] for k in PREFERENCES if project and project[k]}
        model = getattr(getattr(context.agent_engine, "_llm", None), "model", None)
        effective = dict(model=model, thinking=None, style="", voice={})
        sources = dict.fromkeys(effective, "runtime")
        managed = catalog and catalog.get("managed")
        if managed and catalog.get("reason") == "local":
            effective["model"] = catalog["current"]
        if managed:
            layers["selection"] = self.store.read(("selection", actor))
            local_pref = layers["selection"].pop("lastLocal", {})
            if not any(layer.get("model") for layer in layers.values()):
                legacy = self.store.read(("model_draw", actor)).get("model")
                if legacy:
                    effective["model"], sources["model"] = legacy, "previous"
        for scope in ("global", "role", "selection", "project", "conversation"):
            for key, value in layers.get(scope, {}).items():
                effective[key] = {**effective[key], **value} if key == "voice" else value
                sources[key] = scope
        if (catalog and catalog["fixed"]) or getattr(context.config, "local_only", False):
            effective["model"], sources["model"] = model, "runtime"
        if effective["model"] and os.environ.get("KURO_LAUNCHER_SETTINGS_FILE") and sources["thinking"] in ("runtime", "global"):
            from kuro_launcher.config import read_reasoning
            level = read_reasoning(os.environ["KURO_LAUNCHER_SETTINGS_FILE"], actor, effective["model"])["preference"]
            if level:
                effective["thinking"], sources["thinking"] = level, "role"
        # Version the user's intent independently of transient provider availability.
        version_inputs = [layers, dict(effective), project and project["revision"]]
        fallback_from = None
        if managed and not any(m["id"] == effective["model"] and m["selectable"] for m in catalog["models"]):
            available = candidates(catalog["models"], local_pref.get("model"))
            fallback_from = effective["model"]
            effective["model"] = available[0]["id"] if available else None
            sources["model"] = "local_fallback" if available else "unavailable"
            effective["thinking"] = (local_pref.get("thinking") if effective["model"] == local_pref.get("model") else None) or "default"
            sources["thinking"] = "local_fallback"
        if catalog:
            item = next((m for m in catalog["models"] if m["id"] == effective["model"]), None)
            if (item and item["status"] != "unknown" and effective["thinking"] not in (None, "default")
                    and effective["thinking"] not in item["levels"]):
                effective["thinking"], sources["thinking"] = "default", "incompatible"
        if core:
            version_inputs.append(core)
        result = dict(layers, effective=effective, sources=sources, device=self.device(actor), usage=None,
                      version=digest(version_inputs))
        if fallback_from:
            result["fallbackFrom"] = fallback_from
        if include_core:
            result["coreInstructions"] = core
        return result

    async def update(self, actor, history, project, args, request):
        scope, patch = args["scope"], args["patch"]
        if isinstance(patch, dict) and "coreInstructions" in patch:
            core = patch["coreInstructions"]
            expect(scope == "global" and set(patch) == {"coreInstructions"} and args.get("settingsVersion")
                   and isinstance(core, str), "INVALID")
            validate({"instructions": core})
            key = self.keys(actor, history)["global"]
            values = self.store.read(key)
            if core.strip():
                values["coreInstructions"] = core
            else:
                values.pop("coreInstructions", None)
            self.store.put(key, values)
            return project
        if scope == "device":
            await self.command(actor, request, patch)
            return project
        expect(isinstance(patch, dict) and patch and patch.keys() <= PREFERENCES, "INVALID")
        values = {k: v for k, v in patch.items() if v is not None and v != ""}
        # Explicit model default must be distinguishable from clearing the field
        # and inheriting a global or Qt effort.
        validate({k: v for k, v in values.items()
                  if not (scope == "selection" and k == "thinking" and v == "default")})
        if scope == "selection":
            if values:
                last = dict(values) if values["model"].startswith("ollama:") else self.store.read(("selection", actor)).get("lastLocal")
                if last:
                    values["lastLocal"] = last
            self.store.put(("selection", actor), values)
            return project
        if scope == "project":
            expect(project, "PROJECT_UNAVAILABLE")
            return self.projects.write(project["id"], {k: values.get(k, {} if k == "voice" else "") for k in patch},
                                       args.get("revision", project["revision"]))
        keys = self.keys(actor, history)
        expect(scope in keys and (history or scope != "conversation"), "INVALID")
        key = keys[scope]
        retained = {k: v for k, v in self.store.read(key).items() if k not in patch}
        self.store.put(key, {**retained, **values})
        return project
