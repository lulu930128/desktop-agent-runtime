from typing import Dict, List, Optional, Callable, TypedDict
from fastapi import WebSocket, WebSocketDisconnect
import os
import asyncio
import sqlite3
import json
from enum import Enum
import numpy as np
from loguru import logger
from .agent.stateless_llm.reasoning import public_capability

from .service_context import ServiceContext
from .config_manager import Config
from pydantic import ValidationError
from .chat_group import (
    ChatGroupManager,
    handle_group_operation,
    handle_client_disconnect,
    broadcast_to_group,
)
from .message_handler import message_handler
from uuid import uuid4
from .utils.stream_audio import prepare_audio_payload
from .chat_history_manager import (
    create_new_history,
    get_history_timeline,
    history_selection_payload,
    prepare_desktop_selection,
    get_history_page,
    get_history_list,
    get_resume_history_uid,
    get_metadata,
    touch_history_opened,
)
from .conversations.primary_output import PrimaryConversationOutput
from .config_manager.utils import (
    scan_config_alts_directory,
    scan_bg_directory,
)
from .conversations.conversation_handler import (
    handle_conversation_trigger,
    handle_group_interrupt,
    handle_individual_interrupt,
)


class MessageType(Enum):
    """Enum for WebSocket message types"""

    GROUP = ["add-client-to-group", "remove-client-from-group"]
    HISTORY = [
        "fetch-history-list",
        "fetch-and-set-history",
        "create-new-history",
        "delete-history",
    ]
    CONVERSATION = ["mic-audio-end", "text-input", "ai-speak-signal"]
    CONFIG = ["fetch-configs", "switch-config"]
    CONTROL = ["interrupt-signal", "audio-play-start"]
    DATA = ["mic-audio-data"]


class WSMessage(TypedDict, total=False):
    """Type definition for WebSocket messages"""

    type: str
    action: Optional[str]
    text: Optional[str]
    audio: Optional[List[float]]
    images: Optional[List[str]]
    files: Optional[List[dict]]
    history_uid: Optional[str]
    force_new: Optional[bool]
    file: Optional[str]
    display_text: Optional[dict]


class PrimaryOccupied(ValueError):
    """A second frontend must wait for the current owner's normal disconnect."""


class WebSocketHandler:
    """Handles WebSocket connections and message routing"""

    def __init__(self, default_context_cache: ServiceContext):
        """Initialize the WebSocket handler with default context"""
        self.client_connections: Dict[str, WebSocket] = {}
        self.client_roles: Dict[str, str] = {}
        self.client_contexts: Dict[str, ServiceContext] = {}
        self.chat_group_manager = ChatGroupManager()
        self.current_conversation_tasks: Dict[str, Optional[asyncio.Task]] = {}
        self.default_context_cache = default_context_cache
        self._profile_lock = asyncio.Lock()
        self._last_switch = {}
        self._switches_in_flight = set()
        self._settled_switches = set()
        self._profile_owner = uuid4().hex
        self.received_data_buffers: Dict[str, np.ndarray] = {}
        self.pending_history_bootstrap: Dict[str, bool] = {}
        self.primary_outputs: Dict[str, PrimaryConversationOutput] = {}
        self._connecting_roles: Dict[str, str] = {}
        self._pet_initialized = set()
        self._history_replies: dict[str, dict[str, tuple[str, dict]]] = {}
        self._message_handlers = self._init_message_handlers()
        from .desktop_sessions import DesktopSessions
        self.desktop = DesktopSessions(self)

    @staticmethod
    def _history_identity(context) -> dict:
        """A profile load revokes all requests from its previous context."""
        if not getattr(context, "qt_history_context_id", ""):
            context.qt_history_context_id = uuid4().hex
        identity = {
            "history_protocol": "kuro.conversation.history.v1",
            "conf_uid": context.character_config.conf_uid,
            "context_id": context.qt_history_context_id,
            "active_project_id": getattr(context.character_config, "active_project_id", ""),
        }
        agent = getattr(context.character_config, "agent_config", None)
        if getattr(agent, "conversation_agent_choice", "") == "basic_memory_agent":
            settings = getattr(getattr(agent, "agent_settings", None), "basic_memory_agent", None)
            provider = getattr(settings, "llm_provider", "")
            config = getattr(getattr(agent, "llm_configs", None), provider, None) if provider else None
            model = getattr(config, "model", None)
            if isinstance(model, str):
                identity["effective_model"] = model
        thinking = getattr(getattr(context, "system_config", None), "thinking_power", None)
        if isinstance(thinking, str):
            identity["thinking_power"] = thinking
        return identity

    async def _handle_fenced_history(self, websocket, client_uid, data):
        """Qt history commands are serialized by its WS receive loop, never replayed.

        The runtime owns membership, idle checks, conversation memory and events.
        A bounded per-connection receipt ledger makes duplicate requests harmless.
        """
        context = self.client_contexts[client_uid]
        identity = self._history_identity(context)
        request_id = data.get("request_id")
        response = {"type": "history-error", "request_id": request_id,
                    "client_uid": client_uid, **identity}
        async def fail(reason):
            await websocket.send_text(json.dumps({**response, "error": reason}))

        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 100:
            await fail("history_request_id_required")
            return
        if (getattr(context, "qt_profile_switching", False)
                or data.get("client_uid") != client_uid
                or any(data.get(key) != identity[key] for key in ("conf_uid", "context_id"))):
            await fail("history_context_changed")
            return
        signature = json.dumps(data, sort_keys=True, ensure_ascii=False)
        receipts = self._history_replies.setdefault(client_uid, {})
        if request_id in receipts:
            previous, reply = receipts[request_id]
            if previous != signature:
                await fail("history_request_reused")
            else:
                await websocket.send_text(json.dumps(reply, ensure_ascii=False))
            return
        operation = data["type"]
        if operation == "fetch-history-list" and "page" in data:
            current = getattr(context, "history_uid", "") or ""
            if not current or current != data.get("expected_history_uid"):
                await fail("history_selection_changed")
                return
            try:
                page = await asyncio.to_thread(get_history_page, identity["conf_uid"], current, **data["page"])
            except (TypeError, ValueError, OSError, sqlite3.Error, OverflowError, IndexError):
                await fail("history_operation_failed")
                return
            if (self.client_contexts.get(client_uid) is not context or self._history_identity(context) != identity
                    or getattr(context, "history_uid", "") != current
                    or getattr(context, "qt_profile_switching", False)):
                await fail("history_context_changed")
                return
            response.update(type="history-list", current_history_uid=current, page=page)
            await websocket.send_text(json.dumps(response, ensure_ascii=False))
            return
        if operation != "fetch-history-list":
            idle, _reason = self._is_client_idle_for_switch(client_uid)
            if not idle:
                await fail("history_turn_busy")
                return
            if data.get("expected_history_uid") != (getattr(context, "history_uid", "") or ""):
                await fail("history_selection_changed")
                return
        uid = data.get("history_uid")
        try:
            compact = (operation == "fetch-and-set-history" and data.get("projection") == "timeline"
                       and callable(getattr(type(context.agent_engine), "prepare_history_memory", None)))
            switch = uid != getattr(context, "history_uid", None)
            if operation == "fetch-and-set-history":
                if not isinstance(uid, str) or not uid:
                    await fail("history_not_found_for_profile")
                    return
                agent = context.agent_engine
                try:
                    if compact:
                        view, memory = await asyncio.to_thread(
                            prepare_desktop_selection, identity["conf_uid"], uid,
                            agent.prepare_history_memory if switch else None)
                    else:
                        view = await asyncio.to_thread(history_selection_payload, identity["conf_uid"], uid)
                except FileNotFoundError:
                    await fail("history_not_found_for_profile")
                    return
                if context.agent_engine is not agent:
                    await fail("history_context_changed")
                    return
            elif operation == "fetch-history-list":
                histories = await asyncio.to_thread(get_history_list, identity["conf_uid"], strict=True)
            if operation in {"fetch-and-set-history", "delete-history"}:
                if (self.client_contexts.get(client_uid) is not context or self._history_identity(context) != identity
                        or getattr(context, "qt_profile_switching", False) or not self._is_client_idle_for_switch(client_uid)[0]
                        or data.get("expected_history_uid") != (getattr(context, "history_uid", "") or "")):
                    await fail("history_context_changed")
                    return
            if operation == "fetch-history-list":
                current = getattr(context, "history_uid", "") or ""
                timeline = (await asyncio.to_thread(get_history_timeline, identity["conf_uid"], current, strict=True)
                            if current else [])
                if (self.client_contexts.get(client_uid) is not context or self._history_identity(context) != identity
                        or (getattr(context, "history_uid", "") or "") != current):
                    await fail("history_context_changed")
                    return
                response.update(type="history-list", histories=histories, timeline=timeline,
                                current_history_uid=current)
            elif compact:
                if switch:
                    agent.apply_history_memory(identity["conf_uid"], uid, memory)
                    context.history_uid = uid
                response.update(type="history-data", history_uid=uid, projection="timeline", timeline_limit=120, **view)
            elif operation == "fetch-and-set-history":
                # Reloading the visible timeline must not apply the same history twice.
                if uid != getattr(context, "history_uid", None):
                    self._load_history_into_context(context, uid, view=view)
                response.update(type="history-data", history_uid=uid, **view)
            elif operation == "create-new-history":
                uid = create_new_history(identity["conf_uid"])
                if not uid:
                    raise RuntimeError("history_create_failed")
                self._load_history_into_context(context, uid)
                if self.desktop.gateway and identity["active_project_id"]:
                    self.desktop.gateway.store.bind(identity["conf_uid"], uid, identity["active_project_id"])
                self.pending_history_bootstrap.pop(client_uid, None)
                response.update(type="new-history-created", history_uid=uid, messages=[], events=[])
            elif operation == "delete-history":
                if data.get("confirmed") is not True:
                    await fail("history_delete_confirmation_required")
                    return
                if uid == getattr(context, "history_uid", None):
                    await fail("history_turn_busy")
                    return
                from uuid import NAMESPACE_URL, uuid5
                gateway = getattr(self.desktop, "gateway", None)
                success = False
                if gateway and isinstance(uid, str) and uid and uid != getattr(context, "history_uid", None):
                    actor = identity["conf_uid"]
                    operation_id = str(uuid5(NAMESPACE_URL, "qt-history/" + actor + "/" + request_id))
                    project = gateway.store.bindings(actor).get(uid, "")
                    prior = gateway.store.erasing(operation_id)
                    if prior:
                        project = prior["project"]
                    else:
                        saved = gateway.store.db.execute(
                            "SELECT result FROM requests WHERE id=? AND actor=? AND op='ai.archiveWrite' AND state='done'",
                            (operation_id, actor)).fetchone()
                        if saved:
                            project = json.loads(saved[0]).get("project", project)
                    result = await gateway.call(dict(op="ai.archiveWrite", id=operation_id,
                        args=dict(actor=actor, action="deleteHistory",
                                  payload=dict(history=uid, confirmed=True, project=project))), local=True)
                    success = result.get("deleted") is True
                response.update(type="history-deleted", history_uid=uid, success=success,
                                current_history_uid=getattr(context, "history_uid", "") or "")
        except Exception:
            # Do not disclose file paths or message contents in protocol errors.
            response.update(type="history-error", error="history_operation_failed")
        if operation == "delete-history" and response["type"] == "history-error":
            # Durable Gateway signature and checkpoint govern retries after unlink.
            await websocket.send_text(json.dumps(response, ensure_ascii=False))
            return
        receipts[request_id] = (signature, response)
        while len(receipts) > 128:
            receipts.pop(next(iter(receipts)))
        await websocket.send_text(json.dumps(response, ensure_ascii=False))

    def _prune_finished_tasks(self) -> None:
        for task_key, task in list(self.current_conversation_tasks.items()):
            if task is None or task.done():
                self.current_conversation_tasks.pop(task_key, None)

    def _normalize_client_role(self, client_role: Optional[str]) -> str:
        role = str(client_role or "").strip().lower()
        if role in {"qt-primary", "pet-presentation"}:
            return role
        if role in {"launcher-console", "launcher", "qt-launcher", "console"}:
            return "launcher-console"
        return "frontend"

    def _controllable_client_uids(self, connected_clients: list[str]) -> list[str]:
        return [
            client_uid
            for client_uid in connected_clients
            if self.client_roles.get(client_uid, "frontend") in {"frontend", "qt-primary"}
        ]

    def _resolve_launcher_target(
        self, client_uid: Optional[str] = None
    ) -> tuple[Optional[str], list[str], Optional[str]]:
        connected_clients = sorted(self.client_connections.keys())
        controllable_clients = self._controllable_client_uids(connected_clients)
        if client_uid:
            if client_uid not in self.client_connections:
                return None, connected_clients, f"Client {client_uid} is not connected."
            if client_uid not in controllable_clients:
                return None, connected_clients, f"Client {client_uid} is not a controllable frontend session."
            return client_uid, connected_clients, None

        controllable_clients = [uid for uid in controllable_clients if uid not in self.desktop.parents]
        if len(controllable_clients) == 1:
            return controllable_clients[0], connected_clients, None
        if len(controllable_clients) == 0:
            return None, connected_clients, None
        return None, connected_clients, "Multiple frontend clients are connected; hot switch is ambiguous."

    def _is_client_idle_for_switch(self, client_uid: str) -> tuple[bool, str]:
        self._prune_finished_tasks()
        gateway = self.desktop.gateway
        context = self.client_contexts.get(client_uid)
        if gateway and context:
            actor = context.character_config.conf_uid
            if actor in gateway.active or actor in gateway.refreshing:
                return False, "Actor is processing a workspace request."

        group = self.chat_group_manager.get_client_group(client_uid)
        if group and len(group.members) > 1:
            return False, "The active frontend is in a multi-member group; hot switch is disabled."

        task_key = group.group_id if group else client_uid
        task = self.current_conversation_tasks.get(task_key)
        if task and not task.done():
            return False, "A conversation turn is still running or audio playback has not fully finished."

        return True, "idle"

    def _ordered_histories(
        self, conf_uid: str, selected_uid: Optional[str] = None
    ) -> list[dict]:
        histories = get_history_list(conf_uid)
        if not selected_uid:
            return histories

        selected_uid = str(selected_uid).strip()
        selected = None
        remaining = []
        for item in histories:
            if str(item.get("uid") or "") == selected_uid and selected is None:
                selected = item
            else:
                remaining.append(item)
        if selected is None:
            return histories
        return [selected, *remaining]

    def _load_history_into_context(
        self, context: ServiceContext, history_uid: str, *, view=None
    ) -> list[dict]:
        actor = context.character_config.conf_uid
        agent = context.agent_engine
        # Validate both sources before changing even a legacy agent. A failed
        # reload must never replace an existing selection with empty memory.
        if view is None:
            view = history_selection_payload(actor, history_uid)
        if callable(getattr(type(agent), "prepare_history_memory", None)):
            events = [e for e in view["events"][-80:] if e.get("type") in {"tool_call", "omi_evidence"}]
            agent.apply_history_memory(actor, history_uid, agent.prepare_history_memory(view["messages"], events))
        else:
            agent.set_memory_from_history(conf_uid=actor, history_uid=history_uid)
        context.history_uid = history_uid
        touch_history_opened(actor, history_uid)
        return view["messages"]

    async def _push_history_selection(
        self,
        websocket: WebSocket,
        context: ServiceContext,
        history_uid: str,
    ) -> dict:
        messages = self._load_history_into_context(context, history_uid)
        histories = self._ordered_histories(
            context.character_config.conf_uid,
            history_uid,
        )
        await websocket.send_text(
            json.dumps({"type": "history-list", "histories": histories})
        )
        await websocket.send_text(
            json.dumps({"type": "history-data", "messages": messages})
        )
        metadata = get_metadata(context.character_config.conf_uid, history_uid)
        return {
            "history_uid": history_uid,
            "messages": messages,
            "histories": histories,
            "title": str(metadata.get("title") or "").strip(),
        }

    async def _create_history_for_context(
        self,
        websocket: WebSocket,
        context: ServiceContext,
    ) -> dict:
        history_uid = create_new_history(context.character_config.conf_uid)
        if not history_uid:
            raise RuntimeError("Failed to create a new history thread.")

        self._load_history_into_context(context, history_uid)

        histories = self._ordered_histories(
            context.character_config.conf_uid,
            history_uid,
        )
        await websocket.send_text(
            json.dumps(
                {
                    "type": "new-history-created",
                    "history_uid": history_uid,
                }
            )
        )
        await websocket.send_text(
            json.dumps({"type": "history-list", "histories": histories})
        )
        metadata = get_metadata(context.character_config.conf_uid, history_uid)
        return {
            "history_uid": history_uid,
            "histories": histories,
            "title": str(metadata.get("title") or "").strip(),
        }

    async def _resume_latest_history_or_create(
        self,
        websocket: WebSocket,
        context: ServiceContext,
    ) -> dict:
        history_uid = get_resume_history_uid(context.character_config.conf_uid)
        if history_uid:
            return await self._push_history_selection(websocket, context, history_uid)

        return await self._create_history_for_context(websocket, context)

    def get_launcher_status(self, client_uid: Optional[str] = None) -> dict:
        from .personal_experience import runtime_status
        from .memory_profile import retrieval_status
        self._prune_finished_tasks()
        resolved_client_uid, connected_clients, resolve_error = (
            self._resolve_launcher_target(client_uid)
        )

        payload = {
            "ok": True,
            "connected_client_count": len(connected_clients),
            "agents": self.desktop.status(),
            "initialized_presentations": sorted({actor for uid, actor in self.desktop.pet_actors.items()
                                                 if uid in self._pet_initialized and uid in self.client_connections}),
            "agent_work": self.desktop.workspace.status(),
            "connected_client_uids": connected_clients,
            "client_roles": {
                client_uid: self.client_roles.get(client_uid, "frontend")
                for client_uid in connected_clients
            },
            "controllable_client_uids": self._controllable_client_uids(connected_clients),
            "target_client_uid": resolved_client_uid,
            "can_hot_switch": False,
            "scope": "unavailable",
            "reason": "",
            "default_persona": self.default_context_cache.persona_status(),
            "backend_pid": os.getpid(),
            "personal_experience": runtime_status(),
            "history_retrieval": retrieval_status(),
            "boot_inputs": self.desktop.boot_inputs,
            "profile_owner": self._profile_owner,
            "default_profile_id": getattr(getattr(self.default_context_cache, "config", None), "launcher_profile_id", ""),
            "switches_in_flight": sorted(self._switches_in_flight),
            "last_switch": dict(self._last_switch),
            "default_conf_name": self.default_context_cache.character_config.conf_name,
            "default_conf_uid": self.default_context_cache.character_config.conf_uid,
            "default_active_project_id": (
                self.default_context_cache.character_config.active_project_id or ""
            ),
        }

        if resolve_error:
            payload["reason"] = resolve_error
            return payload

        if resolved_client_uid is None:
            payload["can_hot_switch"] = True
            payload["scope"] = "default"
            payload["reason"] = "No active frontend session; launcher can update the default backend context only."
            return payload

        idle, reason = self._is_client_idle_for_switch(resolved_client_uid)
        payload["can_hot_switch"] = idle
        payload["scope"] = "session" if idle else "busy"
        payload["reason"] = reason

        context = self.client_contexts.get(resolved_client_uid)
        if context:
            if resolved_client_uid in self.desktop.parents:
                # For profile reconciliation report this agent's cached profile
                # separately from the desktop startup actor.
                payload["startup_conf_uid"] = payload["default_conf_uid"]
                payload["default_profile_id"] = context.config.launcher_profile_id
                payload["default_conf_name"] = context.character_config.conf_name
                payload["default_conf_uid"] = context.character_config.conf_uid
                payload["default_persona"] = context.persona_status()
                payload["default_active_project_id"] = context.character_config.active_project_id
            payload["profile_id"] = getattr(getattr(context, "config", None), "launcher_profile_id", "")
            payload["persona"] = context.persona_status()
            payload["character_name"] = getattr(context.character_config, "character_name", "")
            payload["live2d_model_name"] = getattr(context.character_config, "live2d_model_name", "")
            payload["voice_id"] = getattr(getattr(context, "tts_engine", None), "voice_id", "")
            agent = getattr(context, "agent_engine", None)
            payload["use_mcpp"] = getattr(agent, "_use_mcpp", None)
            payload["model"] = getattr(getattr(agent, "_llm", None), "model", None)
            payload["conf_name"] = context.character_config.conf_name
            payload["conf_uid"] = context.character_config.conf_uid
            payload["active_project_id"] = (
                context.character_config.active_project_id or ""
            )
            payload["current_history_uid"] = context.history_uid or ""

        return payload

    async def launcher_select_history(
        self,
        history_uid: str,
        *,
        target_client_uid: Optional[str] = None,
        trigger_source: str = "launcher",
    ) -> dict:
        if not history_uid:
            raise ValueError("history_uid is required.")

        resolved_client_uid, connected_clients, resolve_error = (
            self._resolve_launcher_target(target_client_uid)
        )
        if resolve_error:
            raise RuntimeError(resolve_error)
        if resolved_client_uid is None:
            raise RuntimeError("No active frontend session is connected.")

        idle, reason = self._is_client_idle_for_switch(resolved_client_uid)
        if not idle:
            raise RuntimeError(reason)

        context = self.client_contexts.get(resolved_client_uid)
        websocket = self.client_connections.get(resolved_client_uid)
        if not context or not websocket:
            raise RuntimeError(
                f"Target client {resolved_client_uid} disconnected before history selection could complete."
            )

        histories = self._ordered_histories(context.character_config.conf_uid)
        known_uids = {str(item.get("uid") or "") for item in histories}
        if history_uid not in known_uids:
            raise ValueError(f"History {history_uid} does not exist for this character.")

        result = await self._push_history_selection(websocket, context, history_uid)
        return {
            "ok": True,
            "scope": "session",
            "target_client_uid": resolved_client_uid,
            "connected_client_count": len(connected_clients),
            "history_uid": history_uid,
            "title": result.get("title", ""),
            "message": f"History switched by {trigger_source}.",
        }

    async def launcher_create_history(
        self,
        *,
        target_client_uid: Optional[str] = None,
        trigger_source: str = "launcher",
    ) -> dict:
        resolved_client_uid, connected_clients, resolve_error = (
            self._resolve_launcher_target(target_client_uid)
        )
        if resolve_error:
            raise RuntimeError(resolve_error)
        if resolved_client_uid is None:
            raise RuntimeError("No active frontend session is connected.")

        idle, reason = self._is_client_idle_for_switch(resolved_client_uid)
        if not idle:
            raise RuntimeError(reason)

        context = self.client_contexts.get(resolved_client_uid)
        websocket = self.client_connections.get(resolved_client_uid)
        if not context or not websocket:
            raise RuntimeError(
                f"Target client {resolved_client_uid} disconnected before history creation could complete."
            )

        result = await self._create_history_for_context(websocket, context)
        return {
            "ok": True,
            "scope": "session",
            "target_client_uid": resolved_client_uid,
            "connected_client_count": len(connected_clients),
            "history_uid": result.get("history_uid", ""),
            "title": result.get("title", ""),
            "message": f"New history created by {trigger_source}.",
        }

    async def launcher_refresh_memory(
        self,
        *,
        target_client_uid: Optional[str] = None,
        trigger_source: str = "launcher",
    ) -> dict:
        async with self._profile_lock:
            resolved_client_uid, connected_clients, resolve_error = (
                self._resolve_launcher_target(target_client_uid)
            )
            if resolve_error:
                raise RuntimeError(resolve_error)

            if resolved_client_uid is None:
                await self.default_context_cache.refresh_system_prompt()
                return {
                    "ok": True,
                    "scope": "default",
                    "target_client_uid": "",
                    "connected_client_count": len(connected_clients),
                    "message": f"Default memory prompt refreshed by {trigger_source}.",
                }

            idle, reason = self._is_client_idle_for_switch(resolved_client_uid)
            if not idle:
                raise RuntimeError(reason)

            context = self.client_contexts.get(resolved_client_uid)
            if not context:
                raise RuntimeError(
                    f"Target client {resolved_client_uid} disconnected before memory refresh could complete."
                )

            default = self.default_context_cache
            same_profile = (context.character_config == default.character_config
                            and context.system_config == default.system_config)
            await context.refresh_system_prompt(matching_default=default if same_profile else None)
            return {
                "ok": True,
                "scope": "session",
                "target_client_uid": resolved_client_uid,
                "connected_client_count": len(connected_clients),
                "message": f"Memory prompt refreshed by {trigger_source}.",
            }

    async def settle_profile_switch(self, request_id: str, owner: str, target_client_uid=None) -> dict:
        """Serialize a lost response with publication and fence a still-undelivered POST."""
        if not request_id or owner != self._profile_owner:
            raise RuntimeError("Profile owner or request identity changed.")
        async with self._profile_lock:
            self._settled_switches.add(request_id)
            return dict(self.get_launcher_status(target_client_uid), settled_request_id=request_id)

    async def hot_switch_runtime_config(
        self,
        runtime_config_data: dict,
        *,
        target_client_uid: Optional[str] = None,
        trigger_source: str = "launcher",
        request_id: str = "",
        owner: str = "",
        rebuild: bool = False,
    ) -> dict:
        if owner and owner != self._profile_owner:
            raise RuntimeError("Profile owner changed.")
        self._switches_in_flight.add(request_id)
        try:
            async with self._profile_lock:
                if request_id in self._settled_switches:
                    raise RuntimeError("Profile request already settled.")
                role = runtime_config_data.get("character_config") if isinstance(runtime_config_data, dict) else None
                self._last_switch = dict(request_id=request_id, state="pending",
                                         requested_uid=role.get("conf_uid") if isinstance(role, dict) else None)
                try:
                    return await self._switch(runtime_config_data, target_client_uid, trigger_source, rebuild=rebuild)
                except BaseException as exc:
                    if self._last_switch["state"] == "pending":
                        self._last_switch.update(state="rejected", error=type(exc).__name__)
                    raise
        finally:
            self._switches_in_flight.discard(request_id)

    async def _switch(self, runtime_config_data, target_client_uid, trigger_source, *, rebuild=False):
        if not isinstance(runtime_config_data, dict):
            raise ValueError("runtime_config must be a JSON object.")

        resolved_client_uid, connected_clients, resolve_error = (
            self._resolve_launcher_target(target_client_uid)
        )
        if resolve_error:
            raise RuntimeError(resolve_error)

        if resolved_client_uid is not None:
            idle, reason = self._is_client_idle_for_switch(resolved_client_uid)
            if not idle:
                raise RuntimeError(reason)

        try:
            validated_config = Config.model_validate(runtime_config_data)
        except ValidationError as exc:
            # ValidationError may embed provider credentials or full inline prompts.
            field = ".".join(map(str, exc.errors()[0]["loc"]))
            raise ValueError(f"Invalid runtime config field: {field}") from None

        default = self.default_context_cache
        context = self.client_contexts.get(resolved_client_uid)
        websocket = self.client_connections.get(resolved_client_uid)
        if resolved_client_uid and (not context or not websocket):
            raise RuntimeError("Target disconnected before profile switch.")
        peer = resolved_client_uid in self.desktop.parents
        if self.desktop.peers():
            target = context or default
            if (target.character_config.conf_uid != validated_config.character_config.conf_uid
                    or bool(getattr(target.config, "local_only", False)) != validated_config.local_only):
                raise RuntimeError("Select the existing agent before changing its profile.")
        staged = []
        events = []

        class PendingHistory:
            async def send_text(self, message):
                events.append(message)

        if context:
            context.qt_profile_switching = True
        try:
            first_owner = context if peer else default
            options = {"force_rebuild": True} if rebuild else {}
            first = await first_owner.prepare_config(validated_config.model_copy(deep=True), **options)
            staged.append((first_owner, first))
            if context:
                if peer:
                    active = first
                else:
                    active = await context.prepare_config(validated_config.model_copy(deep=True), shared=first, **options)
                    staged.append((context, active))
                if self.client_contexts.get(resolved_client_uid) is not context:
                    raise RuntimeError("Target disconnected during profile switch.")
                if not self._is_client_idle_for_switch(resolved_client_uid)[0]:
                    raise RuntimeError("Conversation started during profile preparation.")
                if active.agent_engine is context.agent_engine and context.history_uid:
                    history_result = {"history_uid": context.history_uid}
                elif (context.history_uid
                      and active.character_config.conf_uid == context.character_config.conf_uid
                      and active.character_config.active_project_id == context.character_config.active_project_id):
                    # Reload the selected conversation, which need not be the newest.
                    # Keep an unreadable source untouched and the old context live.
                    selected = context.history_uid
                    await asyncio.to_thread(self._load_history_into_context, active, selected)
                    if (self.client_contexts.get(resolved_client_uid) is not context
                            or context.history_uid != selected
                            or not self._is_client_idle_for_switch(resolved_client_uid)[0]):
                        raise RuntimeError("Conversation changed during profile reload.")
                    history_result = {"history_uid": selected}
                else:
                    history_result = await self._resume_latest_history_or_create(PendingHistory(), active)
            retired_clients = [owner.mcp_client for owner, candidate in staged
                               if owner.mcp_client and owner.mcp_client is not candidate.mcp_client]
            # No await between publications. Neither live agent was mutated during staging.
            ServiceContext.publish(staged)
            if peer:
                profile = validated_config.model_copy(deep=True)
                profile.desktop_agents = {}
                self.desktop.peers()[profile.character_config.conf_uid] = profile
            if context:
                self.desktop.workspace.bind(context)
                context.history_uid = active.history_uid
                context.qt_history_context_id = uuid4().hex
            self._last_switch.update(state="adopted", content_digest=first.persona.content_digest)
        except BaseException:
            for owner, candidate in staged:
                if candidate.agent_engine is not owner.agent_engine:
                    await candidate.close()
            raise
        finally:
            if context:
                context.qt_profile_switching = False

        for retired in retired_clients:
            try:
                await retired.aclose()
            except Exception as exc:
                logger.warning("Retired profile MCP cleanup failed ({})", type(exc).__name__)

        result = {
            "ok": True,
            "scope": "default" if resolved_client_uid is None else "session",
            "target_client_uid": resolved_client_uid,
            "connected_client_count": len(connected_clients),
            "persona": (context or default).persona_status(),
            "default_persona": default.persona_status(),
            "request_id": self._last_switch["request_id"],
            "conf_name": validated_config.character_config.conf_name,
            "conf_uid": validated_config.character_config.conf_uid,
            "active_project_id": validated_config.character_config.active_project_id,
            "active_project_name": validated_config.character_config.active_project_name,
            "message": "",
        }

        if resolved_client_uid is None:
            result["message"] = "Default backend context updated. The next frontend session will use the new character/project."
            return result

        for event in events:
            await websocket.send_text(event)
        selected_history_uid = str(history_result.get("history_uid") or "").strip()
        selected_history_title = str(history_result.get("title") or "").strip()

        await websocket.send_text(
            json.dumps(
                {
                    "type": "set-model-and-conf",
                    "model_info": context.live2d_model.model_info,
                    "character_name": getattr(context.character_config, "character_name", ""),
                    "conf_name": context.character_config.conf_name,
                    "conf_uid": context.character_config.conf_uid,
                    "client_uid": resolved_client_uid,
                    "current_history_uid": selected_history_uid,
                    "reasoning": await public_capability(context),
                    **self._history_identity(context),
                }
            )
        )
        await websocket.send_text(
            json.dumps(
                {
                    "type": "config-switched",
                    "message": (
                        f"Hot switched by {trigger_source}: "
                        f"{context.character_config.conf_name}"
                    ),
                    "active_project_id": context.character_config.active_project_id,
                    "active_project_name": context.character_config.active_project_name,
                    "history_uid": selected_history_uid,
                }
            )
        )

        result["message"] = (
            f"Hot switched active session to {context.character_config.conf_name}"
        )
        result["history_uid"] = selected_history_uid
        result["history_title"] = selected_history_title
        return result

    def _init_message_handlers(self) -> Dict[str, Callable]:
        """Initialize message type to handler mapping"""
        return {
            "add-client-to-group": self._handle_group_operation,
            "remove-client-from-group": self._handle_group_operation,
            "request-group-info": self._handle_group_info,
            "fetch-history-list": self._handle_history_list_request,
            "fetch-and-set-history": self._handle_fetch_history,
            "create-new-history": self._handle_create_history,
            "delete-history": self._handle_delete_history,
            "interrupt-signal": self._handle_interrupt,
            "mic-audio-data": self._handle_audio_data,
            "mic-audio-end": self._handle_conversation_trigger,
            "raw-audio-data": self._handle_raw_audio_data,
            "text-input": self._handle_conversation_trigger,
            "ai-speak-signal": self._handle_conversation_trigger,
            "fetch-configs": self._handle_fetch_configs,
            "switch-config": self._handle_config_switch,
            "fetch-backgrounds": self._handle_fetch_backgrounds,
            "audio-play-start": self._handle_audio_play_start,
            "request-init-config": self._handle_init_config_request,
            "heartbeat": self._handle_heartbeat,
        }

    async def handle_new_connection(
        self,
        websocket: WebSocket,
        client_uid: str,
        *,
        client_role: Optional[str] = None,
        agent_id: Optional[str] = None,
    ) -> None:
        """
        Handle new WebSocket connection setup

        Args:
            websocket: The WebSocket connection
            client_uid: Unique identifier for the client

        Raises:
            Exception: If initialization fails
        """
        try:
            role = self._normalize_client_role(client_role)
            controllable = self._controllable_client_uids(list(self.client_connections))
            connecting = set(self._connecting_roles.values())
            if (role == "qt-primary" and (controllable or connecting & {"frontend", "qt-primary"})) or (
                role == "frontend" and ("qt-primary" in self.client_roles.values() or "qt-primary" in connecting)
            ):
                raise PrimaryOccupied("Canonical Qt conversation frontend is exclusive.")
            if role == "pet-presentation":
                self.desktop.bind_pet(client_uid, agent_id)
                self.client_connections[client_uid] = websocket
                self.client_roles[client_uid] = role
                await self._handle_init_config_request(websocket, client_uid, {})
                return
            self._connecting_roles[client_uid] = role
            async with self._profile_lock:
                session_service_context = await self._init_service_context(
                    websocket.send_text, client_uid
                )

                await self._store_client_data(
                    websocket,
                    client_uid,
                    session_service_context,
                    client_role=client_role,
                )

            await self._send_initial_messages(
                websocket, client_uid, session_service_context
            )

            if role == "qt-primary":
                await self.desktop.attach(client_uid, websocket)

            logger.info(
                f"Connection established for client {client_uid} "
                f"role={self.client_roles.get(client_uid, 'frontend')}"
            )

        except PrimaryOccupied:
            # No session was registered. Never touch the incumbent's context.
            raise
        except Exception as e:
            logger.error(
                f"Failed to initialize connection for client {client_uid}: {e}"
            )
            await self._cleanup_failed_connection(client_uid)
            raise
        finally:
            self._connecting_roles.pop(client_uid, None)

    async def _store_client_data(
        self,
        websocket: WebSocket,
        client_uid: str,
        session_service_context: ServiceContext,
        *,
        client_role: Optional[str] = None,
    ):
        """Store client data and initialize group status"""
        self.client_connections[client_uid] = websocket
        self.client_roles[client_uid] = self._normalize_client_role(client_role)
        self.client_contexts[client_uid] = session_service_context
        self.received_data_buffers[client_uid] = np.array([])
        self.pending_history_bootstrap[client_uid] = True

        self.chat_group_manager.client_group_map[client_uid] = ""
        await self.send_group_update(websocket, client_uid)

    async def _send_initial_messages(
        self,
        websocket: WebSocket,
        client_uid: str,
        session_service_context: ServiceContext,
    ):
        """Send initial connection messages to the client"""
        await websocket.send_text(
            json.dumps({"type": "full-text", "text": "Connection established"})
        )

        await websocket.send_text(
            json.dumps(
                {
                    "type": "set-model-and-conf",
                    "model_info": session_service_context.live2d_model.model_info,
                    "character_name": getattr(session_service_context.character_config, "character_name", ""),
                    "conf_name": session_service_context.character_config.conf_name,
                    "conf_uid": session_service_context.character_config.conf_uid,
                    "client_uid": client_uid,
                    "client_role": self.client_roles.get(client_uid, "frontend"),
                    "reasoning": await public_capability(session_service_context),
                    **self._history_identity(session_service_context),
                }
            )
        )

        # Send initial group status
        await self.send_group_update(websocket, client_uid)

        # Start microphone
        if self.client_roles.get(client_uid, "frontend") == "frontend":
            await websocket.send_text(json.dumps({"type": "control", "text": "start-mic"}))

    async def _init_service_context(
        self, send_text: Callable, client_uid: str
    ) -> ServiceContext:
        """Initialize service context for a new session by cloning the default context"""
        session_service_context = ServiceContext()
        await session_service_context.load_cache(
            config=self.default_context_cache.config.model_copy(deep=True),
            system_config=self.default_context_cache.system_config.model_copy(
                deep=True
            ),
            character_config=self.default_context_cache.character_config.model_copy(
                deep=True
            ),
            live2d_model=self.default_context_cache.live2d_model,
            asr_engine=self.default_context_cache.asr_engine,
            tts_engine=self.default_context_cache.tts_engine,
            vad_engine=self.default_context_cache.vad_engine,
            agent_engine=self.default_context_cache.agent_engine,
            adopted=(self.default_context_cache.persona, self.default_context_cache.system_prompt),
            translate_engine=self.default_context_cache.translate_engine,
            mcp_server_registery=self.default_context_cache.mcp_server_registery,
            tool_adapter=self.default_context_cache.tool_adapter,
            send_text=send_text,
            client_uid=client_uid,
        )
        return session_service_context

    async def handle_websocket_communication(
        self, websocket: WebSocket, client_uid: str
    ) -> None:
        """
        Handle ongoing WebSocket communication

        Args:
            websocket: The WebSocket connection
            client_uid: Unique identifier for the client
        """
        try:
            while True:
                try:
                    data = await websocket.receive_json()
                    await self._route_message(websocket, client_uid, data)
                except WebSocketDisconnect:
                    raise
                except json.JSONDecodeError:
                    logger.error("Invalid JSON received")
                    continue
                except Exception as e:
                    logger.error(f"Error processing message ({type(e).__name__})")
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "message_processing_failed"})
                    )
                    continue

        except WebSocketDisconnect:
            logger.info(f"Client {client_uid} disconnected")
            raise
        except Exception as e:
            logger.error(f"Fatal error in WebSocket communication ({type(e).__name__})")
            raise

    async def _route_message(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """
        Route incoming message to appropriate handler

        Args:
            websocket: The WebSocket connection
            client_uid: Client identifier
            data: Message data
        """
        msg_type = data.get("type")
        role = self.client_roles.get(client_uid, "frontend")
        if msg_type == "agent-work":
            if role == "qt-primary" and client_uid not in self.desktop.parents:
                await self.desktop.workspace.command(websocket, client_uid, data)
            return
        if role == "qt-primary" and msg_type == "agent-input":
            await self.desktop.route(client_uid, data)
            return
        if role == "qt-primary" and msg_type == "switch-config":
            await websocket.send_text(json.dumps({"type": "error", "message": "launcher_profile_required"}))
            return
        if msg_type == "tool-review-decision":
            context = self.client_contexts.get(client_uid)
            reviews = getattr(getattr(context, "tool_executor", None), "reviews", None)
            if role == "qt-primary" and reviews:
                receipt = reviews.resolve(data)
                if receipt:
                    await websocket.send_text(json.dumps(dict(type="tool-review-receipt",
                        review_id=data["review_id"], **receipt)))
            return
        if role == "launcher-console" and msg_type in {
            *MessageType.CONVERSATION.value, *MessageType.GROUP.value, "interrupt-signal",
        }:
            await websocket.send_text(json.dumps({"type": "error", "message": "Console role cannot control conversations."}))
            return
        if (role == "qt-primary" and msg_type in {*MessageType.CONVERSATION.value, "mic-audio-data", "interrupt-signal"}
                and (client_uid in self.desktop.channels or client_uid in self.desktop.parents
                     or any(key in data for key in ("client_uid", "conf_uid", "context_id", "history_uid")))):
            context = self.client_contexts[client_uid]
            current = self._history_identity(context)
            expected = {"client_uid": client_uid, "conf_uid": current["conf_uid"],
                        "context_id": current["context_id"],
                        "history_uid": getattr(context, "history_uid", "") or ""}
            if getattr(context, "qt_profile_switching", False) or any(data.get(k) != v for k, v in expected.items()):
                await websocket.send_text(json.dumps({"type": "error", "message": "conversation_context_changed"}))
                return
        if role == "pet-presentation":
            if msg_type not in {"heartbeat", "request-init-config", "audio-play-start", "frontend-playback-complete"}:
                await websocket.send_text(json.dumps({"type": "error", "message": "Presentation role cannot control conversations."}))
                return
            if msg_type == "frontend-playback-complete":
                for output in self.primary_outputs.values():
                    output.acknowledge(client_uid, data.get("request_id"), data.get("status", "completed"), data.get("ended_segments"))
                return
            if msg_type == "audio-play-start":
                for output in tuple(self.primary_outputs.values()):
                    if output.request_id == data.get("request_id"):
                        output.observe_segment(client_uid, output.request_id, data.get("segment_id"), data.get("phase"))
                        break
                return
        elif not (role == "qt-primary" and msg_type == "frontend-playback-complete"):
            message_handler.handle_message(client_uid, data)
        if role == "qt-primary" and msg_type in MessageType.GROUP.value:
            return
        if role == "qt-primary" and msg_type in MessageType.HISTORY.value:
            await self._handle_fenced_history(websocket, client_uid, data)
            return
        if not msg_type:
            logger.warning("Message received without type")
            return

        handler = self._message_handlers.get(msg_type)
        if handler:
            await handler(websocket, client_uid, data)
        else:
            if msg_type != "frontend-playback-complete":
                logger.warning(f"Unknown message type: {msg_type}")

    async def _handle_group_operation(
        self, websocket: WebSocket, client_uid: str, data: dict
    ) -> None:
        """Handle group-related operations"""
        operation = data.get("type")
        target_uid = data.get(
            "invitee_uid" if operation == "add-client-to-group" else "target_uid"
        )

        if self.client_roles.get(target_uid) in {"qt-primary", "pet-presentation"}:
            return
        await handle_group_operation(
            operation=operation,
            client_uid=client_uid,
            target_uid=target_uid,
            chat_group_manager=self.chat_group_manager,
            client_connections=self.client_connections,
            send_group_update=self.send_group_update,
        )

    async def handle_disconnect(self, client_uid: str) -> None:
        """Handle client disconnection"""
        self._pet_initialized.discard(client_uid)
        await self.desktop.detach(client_uid)
        context = self.client_contexts.get(client_uid)
        reviews = getattr(getattr(context, "tool_executor", None), "reviews", None)
        if reviews:
            reviews.disconnect()
        for output in self.primary_outputs.values():
            output.disconnect(client_uid)
        departing = self.primary_outputs.pop(client_uid, None)
        if departing is not None:
            departing.end_notices()
        self._history_replies.pop(client_uid, None)
        group = self.chat_group_manager.get_client_group(client_uid)
        if group:
            await handle_group_interrupt(
                group_id=group.group_id,
                heard_response="",
                current_conversation_tasks=self.current_conversation_tasks,
                chat_group_manager=self.chat_group_manager,
                client_contexts=self.client_contexts,
                broadcast_to_group=self.broadcast_to_group,
            )

        await handle_client_disconnect(
            client_uid=client_uid,
            chat_group_manager=self.chat_group_manager,
            client_connections=self.client_connections,
            send_group_update=self.send_group_update,
        )

        # Clean up other client data
        self.client_connections.pop(client_uid, None)
        self.client_roles.pop(client_uid, None)
        self.client_contexts.pop(client_uid, None)
        self.received_data_buffers.pop(client_uid, None)
        self.pending_history_bootstrap.pop(client_uid, None)
        if client_uid in self.current_conversation_tasks:
            task = self.current_conversation_tasks[client_uid]
            gateway = self.desktop.gateway
            if task and not task.done() and gateway and any(item[0] is task for item in gateway.active.values()):
                # The old transport can go away. Keep the executor leased until
                # its original operation settles, even if Qt reconnects first.
                async def retire(owner):
                    await asyncio.gather(task, return_exceptions=True)
                    await owner.close()
                    self.primary_outputs.pop(client_uid, None)
                waiter = asyncio.create_task(retire(context))
                gateway.detached.add(waiter)
                waiter.add_done_callback(gateway.detached.discard)
                context = None
            elif task and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            self.current_conversation_tasks.pop(client_uid, None)

        if context and hasattr(context, "close"):
            try:
                await context.close()
            except Exception as exc:
                logger.warning("Session cleanup failed ({})", type(exc).__name__)

        logger.info(f"Client {client_uid} disconnected")
        message_handler.cleanup_client(client_uid)

    async def _cleanup_failed_connection(self, client_uid: str) -> None:
        """Clean up failed connection data"""
        self.client_connections.pop(client_uid, None)
        self.client_roles.pop(client_uid, None)
        self.client_contexts.pop(client_uid, None)
        self.received_data_buffers.pop(client_uid, None)
        self.pending_history_bootstrap.pop(client_uid, None)
        self.chat_group_manager.client_group_map.pop(client_uid, None)

        if client_uid in self.current_conversation_tasks:
            task = self.current_conversation_tasks[client_uid]
            if task and not task.done():
                task.cancel()
            self.current_conversation_tasks.pop(client_uid, None)

        message_handler.cleanup_client(client_uid)

    async def broadcast_to_group(
        self, group_members: list[str], message: dict, exclude_uid: str = None
    ) -> None:
        """Broadcasts a message to group members"""
        await broadcast_to_group(
            group_members=group_members,
            message=message,
            client_connections=self.client_connections,
            exclude_uid=exclude_uid,
        )

    async def send_group_update(self, websocket: WebSocket, client_uid: str):
        """Sends group information to a client"""
        group = self.chat_group_manager.get_client_group(client_uid)
        if group:
            current_members = self.chat_group_manager.get_group_members(client_uid)
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "group-update",
                        "members": current_members,
                        "is_owner": group.owner_uid == client_uid,
                    }
                )
            )
        else:
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "group-update",
                        "members": [],
                        "is_owner": False,
                    }
                )
            )

    async def _handle_interrupt(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle conversation interruption"""
        heard_response = data.get("text", "")
        context = self.client_contexts[client_uid]
        group = self.chat_group_manager.get_client_group(client_uid)

        if group and len(group.members) > 1:
            await handle_group_interrupt(
                group_id=group.group_id,
                heard_response=heard_response,
                current_conversation_tasks=self.current_conversation_tasks,
                chat_group_manager=self.chat_group_manager,
                client_contexts=self.client_contexts,
                broadcast_to_group=self.broadcast_to_group,
            )
        else:
            output = self.primary_outputs.get(client_uid)
            task = self.current_conversation_tasks.get(client_uid)
            if not output:
                if self.client_roles.get(client_uid) == "qt-primary":
                    return
                await handle_individual_interrupt(
                    client_uid=client_uid, current_conversation_tasks=self.current_conversation_tasks,
                    context=context, heard_response=heard_response,
                )
                return
            if not task or task.done() or data.get("speech_request_id", output.request_id) != output.request_id:
                return
            if output.identity and output.identity.get("history_uid") != context.history_uid:
                return
            # A primary interrupt carries no spoken transcript. Never trust a
            # client-supplied string as an answer or save it to agent memory.
            task.cancel()
            history = context.history_uid
            actor = context.character_config.conf_uid
            project_id = getattr(context.character_config, "active_project_id", "") or ""
            turn_id = output.turn_id
            # Retain the current request for its correlated Pet receipt.
            await output(json.dumps({"type": "control", "text": "interrupt"}))
            await output(json.dumps({"type": "speech-status", "status": "interrupted",
                                     "reason": "user_interrupt"}))
            if history and turn_id:
                from .chat_event_manager import store_history_event_async
                await store_history_event_async(
                    conf_uid=actor, notify=output,
                    history_uid=history, event_type="conversation_interrupted", status="interrupted",
                    title="已停止這一輪", compact_detail=False,
                    detail={"turn_id": turn_id, "project_id": project_id, "speech_request_id": output.request_id},
                )

    async def _handle_history_list_request(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle request for chat history list"""
        context = self.client_contexts[client_uid]
        histories = await asyncio.to_thread(get_history_list, context.character_config.conf_uid)
        await websocket.send_text(
            json.dumps({"type": "history-list", "histories": histories})
        )

    async def _handle_fetch_history(
        self, websocket: WebSocket, client_uid: str, data: dict
    ):
        """Handle fetching and setting specific chat history"""
        history_uid = data.get("history_uid")
        if not history_uid:
            return

        context = self.client_contexts[client_uid]
        messages = self._load_history_into_context(context, history_uid)
        await websocket.send_text(
            json.dumps({"type": "history-data", "history_uid": history_uid, "messages": messages})
        )

    async def _handle_create_history(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle creation of new chat history"""
        context = self.client_contexts[client_uid]
        force_new = bool(data.get("force_new"))
        is_bootstrap = self.pending_history_bootstrap.pop(client_uid, False)

        if is_bootstrap and not force_new:
            await self._resume_latest_history_or_create(websocket, context)
            return

        await self._create_history_for_context(websocket, context)

    async def _handle_delete_history(
        self, websocket: WebSocket, client_uid: str, data: dict
    ):
        # Unfenced legacy peers cannot authorize a destructive operation.
        await websocket.send_text(json.dumps({"type": "history-error", "error": "history_protocol_required"}))

    async def _handle_audio_data(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle incoming audio data"""
        audio_data = data.get("audio", [])
        if audio_data:
            self.received_data_buffers[client_uid] = np.append(
                self.received_data_buffers[client_uid],
                np.array(audio_data, dtype=np.float32),
            )

    async def _handle_raw_audio_data(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle incoming raw audio data for VAD processing"""
        context = self.client_contexts[client_uid]
        chunk = data.get("audio", [])
        if chunk:
            for audio_bytes in context.vad_engine.detect_speech(chunk):
                if audio_bytes == b"<|PAUSE|>":
                    await websocket.send_text(
                        json.dumps({"type": "control", "text": "interrupt"})
                    )
                elif audio_bytes == b"<|RESUME|>":
                    pass
                elif len(audio_bytes) > 1024:
                    # Detected audio activity (voice)
                    self.received_data_buffers[client_uid] = np.append(
                        self.received_data_buffers[client_uid],
                        np.frombuffer(audio_bytes, dtype=np.int16).astype(np.float32),
                    )
                    await websocket.send_text(
                        json.dumps({"type": "control", "text": "mic-audio-end"})
                    )

    async def _handle_conversation_trigger(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle triggers that start a conversation"""
        output = None
        if self.client_roles.get(client_uid) == "qt-primary":
            task = self.current_conversation_tasks.get(client_uid)
            previous = self.primary_outputs.get(client_uid)
            if task and not task.done() and getattr(previous, "ending", False):
                # Qt can answer before the final Pet frame has been delivered.
                # Only drain the closing task, never queue over an active turn.
                await asyncio.gather(task, return_exceptions=True)
                task = self.current_conversation_tasks.get(client_uid)
            gateway = self.desktop.gateway
            if not gateway and os.environ.get("KURO_PROJECTS_DIR"):
                await websocket.send_text(json.dumps({"type": "error", "message": "workspace_unavailable"}))
                return
            if gateway and data.get("type") in ("text-input", "mic-audio-end"):
                await gateway.qt(client_uid, data)
                return
            if task and not task.done():
                await websocket.send_text(json.dumps({"type": "error", "message": "Conversation turn is already active."}))
                return
            actor = self.client_contexts[client_uid].character_config.conf_uid
            if actor in self.desktop.paused:
                await websocket.send_text(json.dumps({"type": "error", "message": "agent_paused"}))
                return
            # A direct question takes precedence over this actor's optional work reading.
            reading = self.desktop.workspace.speaking.get(actor)
            if reading:
                reading.cancel()
                await asyncio.gather(reading, return_exceptions=True)
            output = PrimaryConversationOutput(
                websocket.send_text,
                lambda: self.desktop.recipients(actor),
                identity=({key: data[key] for key in ("client_uid", "conf_uid", "context_id", "history_uid")}
                          if "context_id" in data else None),
            )
            context = self.client_contexts[client_uid]
            executor = getattr(context, "tool_executor", None)
            if executor is not None:
                from kuro_launcher.tool_review import ToolReviews
                def identity():
                    if (self.client_contexts.get(client_uid) is not context or context.tool_executor is not executor
                            or getattr(context, "qt_profile_switching", False)
                            or self.client_roles.get(client_uid) != "qt-primary"):
                        return {}
                    current = self._history_identity(context)
                    return dict(client_uid=client_uid, context_id=current["context_id"], conf_uid=current["conf_uid"],
                                history_uid=context.history_uid or "")
                executor.reviews = ToolReviews.paired(
                    executor.reviews, data.get("review_verifier"), identity, websocket.send_text)
            if self.desktop.gateway:
                from .agent_workspace.voice import bind_turn
                bind_turn(self.desktop, output, actor=actor, history=context.history_uid,
                          request=output.request_id, source="proactive", kind="proactive")
            output.speech_lock = self.desktop.speech
            output.playback_lock = self.desktop.playback
            self.primary_outputs[client_uid] = output
        await handle_conversation_trigger(
            msg_type=data.get("type", ""),
            data=data,
            client_uid=client_uid,
            context=self.client_contexts[client_uid],
            websocket=websocket,
            client_contexts=self.client_contexts,
            client_connections=self.client_connections,
            chat_group_manager=self.chat_group_manager,
            received_data_buffers=self.received_data_buffers,
            current_conversation_tasks=self.current_conversation_tasks,
            broadcast_to_group=self.broadcast_to_group,
            individual_send=output,
        )

    async def _handle_fetch_configs(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle fetching available configurations"""
        context = self.client_contexts[client_uid]
        config_files = scan_config_alts_directory(context.system_config.config_alts_dir)
        await websocket.send_text(
            json.dumps({"type": "config-files", "configs": config_files})
        )

    async def _handle_config_switch(
        self, websocket: WebSocket, client_uid: str, data: dict
    ):
        """Handle switching to a different configuration"""
        config_file_name = data.get("file")
        if config_file_name:
            context = self.client_contexts[client_uid]
            await context.handle_config_switch(websocket, config_file_name)

    async def _handle_fetch_backgrounds(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle fetching available background images"""
        bg_files = scan_bg_directory()
        await websocket.send_text(
            json.dumps({"type": "background-files", "files": bg_files})
        )

    async def _handle_audio_play_start(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """
        Handle audio playback start notification
        """
        group_members = self.chat_group_manager.get_group_members(client_uid)
        if len(group_members) > 1:
            display_text = data.get("display_text")
            if display_text:
                silent_payload = prepare_audio_payload(
                    audio_path=None,
                    display_text=display_text,
                    actions=None,
                    forwarded=True,
                )
                await self.broadcast_to_group(
                    group_members, silent_payload, exclude_uid=client_uid
                )

    async def _handle_group_info(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle group info request"""
        await self.send_group_update(websocket, client_uid)

    async def _handle_init_config_request(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle request for initialization configuration"""
        context = self.client_contexts.get(client_uid) or self.desktop.presentation_context(client_uid)
        if not context:
            context = next(
                (ctx for uid, ctx in self.client_contexts.items()
                 if self.client_roles.get(uid) == "qt-primary"),
                self.default_context_cache,
            )

        await websocket.send_text(
            json.dumps(
                {
                    "type": "set-model-and-conf",
                    "model_info": context.live2d_model.model_info,
                    "character_name": getattr(context.character_config, "character_name", ""),
                    "conf_name": context.character_config.conf_name,
                    "conf_uid": context.character_config.conf_uid,
                    "client_uid": client_uid,
                }
            )
        )

        if self.client_roles.get(client_uid) == "pet-presentation":
            self._pet_initialized.add(client_uid)

    async def _handle_heartbeat(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle heartbeat messages from clients"""
        try:
            await websocket.send_json({"type": "heartbeat-ack"})
        except Exception as e:
            logger.error(f"Error sending heartbeat acknowledgment ({type(e).__name__})")
