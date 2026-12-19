"""Addressed conversations on the exclusive Qt transport.

A logical client keeps the existing history fence, task, audio buffer, review
verifier and MCP executor. A presentation socket only subscribes to one actor.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from loguru import logger

from .config_manager import Config
from .live2d_model import Live2dModel
from .service_context import ServiceContext


class AgentSocket:
    def __init__(self, owner, actor):
        self.owner = owner
        self.actor = actor

    async def send_text(self, raw):
        await self.owner.send_text(json.dumps({
            "type": "agent-output", "agent_id": self.actor, "message": json.loads(raw)
        }, ensure_ascii=False))


class DesktopSessions:
    def __init__(self, host):
        import os
        from kuro_launcher.runtime_revision import inventory
        from kuro_launcher.split_services import MODE_ENV
        self.host = host
        self.boot_inputs = inventory(Path(__file__).resolve().parents[3],
                                     ("conversation", "profiles", "tools", "retrieval"),
                                     mcp_mode=os.environ.get(MODE_ENV))
        self.channels = {}       # parent client -> actor -> logical client
        self.parents = {}
        self.pet_actors = {}
        self.profiles = None
        self.failures = {}
        self.speech = asyncio.Lock()
        self.playback = asyncio.Lock()
        self.paused = set()
        from .agent_workspace.runtime import Workspace
        self.workspace = Workspace(self)
        self.gateway = None

    @property
    def default(self):
        return self.host.default_context_cache

    @property
    def primary_actor(self):
        return self.default.character_config.conf_uid

    def peers(self):
        # Routes are created before the default context has been initialized.
        if self.profiles is None:
            config = getattr(self.default, "config", None)
            self.profiles = {}
            for actor, raw in (getattr(config, "desktop_agents", None) or {}).items():
                try:
                    spec = Config.model_validate(raw)
                    if actor != spec.character_config.conf_uid or actor == self.primary_actor or spec.desktop_agents:
                        raise ValueError("agent_profile_identity")
                    self.profiles[actor] = spec
                except Exception as exc:
                    self.failures[actor] = type(exc).__name__
            for actor, reason in (getattr(config, "desktop_agent_failures", None) or {}).items():
                if actor != self.primary_actor and actor not in self.profiles:
                    self.failures[actor] = reason
            aliases = getattr(config, "desktop_aliases", None)
            if aliases or self.profiles or self.failures or "desktop_aliases" in getattr(config, "model_fields_set", ()):
                from .personal_experience import set_role_aliases
                roles = [self.default.character_config, *(spec.character_config for spec in self.profiles.values())]
                labels = {role.conf_uid: getattr(role, "character_name", "") for role in roles}
                set_role_aliases({name: uid for name, uid in (aliases or {}).items() if uid in labels}, labels)
        return self.profiles

    def bind_pet(self, uid, actor):
        profiles = self.peers()
        actor = actor or self.primary_actor
        if actor != self.primary_actor and actor not in profiles:
            raise ValueError("unknown_presentation_actor")
        self.pet_actors[uid] = actor

    def presentation_context(self, uid):
        actor = self.pet_actors.get(uid)
        if not actor:
            return None
        for client, ctx in self.host.client_contexts.items():
            if self.host.client_roles.get(client) == "qt-primary" and ctx.character_config.conf_uid == actor:
                return ctx
        if actor == self.primary_actor:
            return self.default
        spec = self.peers()[actor]
        role = spec.character_config
        return SimpleNamespace(character_config=role, live2d_model=Live2dModel(role.live2d_model_name))

    def recipients(self, actor):
        return {uid: ws for uid, ws in self.host.client_connections.items()
                if self.host.client_roles.get(uid) == "pet-presentation"
                and self.pet_actors.get(uid, self.primary_actor) == actor}

    async def attach(self, owner, websocket):
        peers = self.peers()
        if not peers and not self.failures and not self.workspace.journal:
            return
        self.channels[owner] = {self.primary_actor: owner}
        self.workspace.bind(self.host.client_contexts[owner])
        await asyncio.gather(*(self.attach_actor(owner, websocket, actor) for actor in peers))
        await websocket.send_text(json.dumps({"type": "agent-roster", "agents": self.status()}))
        await self.workspace.publish(owner)

    async def restart(self, owner, actor, operation):
        """Rebuild only this agent and reissue its context fence. Do not interrupt other roles."""
        from .agent_workspace.store import expect
        target = self.channels.get(owner, {}).get(actor)
        socket = self.host.client_connections[owner]
        if not target:
            expect(actor in self.peers(), "agent_unavailable")
            await self.attach_actor(owner, socket, actor)
            expect(actor in self.channels[owner], "agent_unavailable")
        else:
            context = self.host.client_contexts[target]
            await self.host.hot_switch_runtime_config(context.config.model_dump(mode="json"),
                target_client_uid=target, request_id=operation, trigger_source="agent-restart", rebuild=True)
        await socket.send_text(json.dumps({"type":"agent-roster", "agents":self.status()}))

    async def attach_actor(self, owner, websocket, actor):
        spec = self.peers()[actor].model_copy(deep=True)
        client_uid = uuid4().hex
        channel = AgentSocket(websocket, actor)
        context = ServiceContext()
        context.client_uid, context.send_text = client_uid, channel.send_text
        if spec.character_config.asr_config == self.default.character_config.asr_config:
            context.asr_engine = self.default.asr_engine
        try:
            await context.load_from_config(spec)
            self.workspace.bind(context)
            if owner not in self.channels:
                await context.close()
                return
            self.parents[client_uid] = owner
            self.channels[owner][actor] = client_uid
            await self.host._store_client_data(channel, client_uid, context, client_role="qt-primary")
            await self.host._send_initial_messages(channel, client_uid, context)
            self.failures.pop(actor, None)
        except Exception as exc:
            self.failures[actor] = type(exc).__name__
            logger.warning("Agent unavailable: {} ({})", actor, type(exc).__name__)
            self.channels.get(owner, {}).pop(actor, None)
            self.parents.pop(client_uid, None)
            await self.host._cleanup_failed_connection(client_uid)
            await context.close()

    async def route(self, owner, data):
        actor, msg = data.get("agent_id"), data.get("message")
        if not isinstance(actor, str) or not isinstance(msg, dict):
            return
        client = self.channels.get(owner, {}).get(actor)
        allowed = {"text-input", "mic-audio-end", "mic-audio-data", "interrupt-signal",
                   "fetch-history-list", "fetch-and-set-history", "create-new-history",
                   "delete-history", "tool-review-decision"}
        if not client or client == owner or msg.get("type") not in allowed:
            return
        socket = self.host.client_connections[client]
        try:
            await self.host._route_message(socket, client, msg)
        except Exception as exc:
            logger.warning("Agent message failed: {} ({})", actor, type(exc).__name__)
            await socket.send_text(json.dumps({"type": "error", "message": "agent_request_failed"}))

    def status(self):
        result = []
        for uid, context in list(self.host.client_contexts.items()):
            if self.host.client_roles.get(uid) != "qt-primary":
                continue
            role = context.character_config
            actor = role.conf_uid
            task = self.host.current_conversation_tasks.get(uid)
            agent = getattr(context, "agent_engine", None)
            settings = getattr(getattr(role, "agent_config", None), "agent_settings", None)
            basic = getattr(settings, "basic_memory_agent", None)
            llm = getattr(agent, "_llm", None)
            config = getattr(context, "config", None)
            policy = getattr(getattr(agent, "_tool_executor", None), "_tool_policy", None)
            result.append(dict(agent_id=actor, client_uid=uid, name=getattr(role, "character_name", ""),
                               project=getattr(role, "active_project_id", ""),
                               busy=bool(task and not task.done()), paused=actor in self.paused,
                               presentations=list(self.recipients(actor)), status="ready",
                               persona=context.persona_status() if hasattr(context, "persona_status") else {},
                               provider=getattr(basic, "llm_provider", None),
                               model=getattr(llm, "model", None),
                               engine=type(llm).__name__ if llm is not None else None,
                               thinking=getattr(getattr(config, "system_config", None), "thinking_power", None),
                               local_only=bool(getattr(config, "local_only", False)),
                               local_evidence=getattr(llm, "local_evidence", None),
                               silent=bool(getattr(config, "silent", False)),
                               live2d=getattr(role, "live2d_model_name", None),
                               policy_revision=getattr(policy, "digest", None),
                               last_chat_speech=getattr(context, "last_chat_speech", None),
                               voice=getattr(getattr(context, "tts_engine", None), "voice_id", ""),
                               use_mcpp=bool(getattr(agent, "_use_mcpp", False))))
        for actor, reason in self.failures.items():
            result.append(dict(agent_id=actor, status="unavailable", reason=reason))
        return result

    async def detach(self, uid):
        self.pet_actors.pop(uid, None)
        self.parents.pop(uid, None)
        children = self.channels.pop(uid, {})
        for child in children.values():
            if child != uid:
                await self.host.handle_disconnect(child)
