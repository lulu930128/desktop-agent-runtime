"""One owner view per logical client. Switching focus has no runtime effects."""
from __future__ import annotations

from threading import Event
from uuid import uuid4

from .qt_web_protocol import Rejected


class AgentViews:
    def __init__(self, port, controller, primary):
        self.port = port
        self.controller = controller
        self.primary = primary
        self.views = {}
        self.unread = set()
        self.last_answer = {}
        self.last_status = {}
        self.paused = set()
        self.pending = {}
        self.working = {}
        self.work_unread = 0

    def register(self, view):
        self.views[view.chat] = view
        view.agents = self

    def invalidate_workspace(self, view, payload):
        actor = view.chat.conf_uid
        if not actor or payload.get("actor") != actor or not view.chat.history_ready:
            return
        if view is not self.port.adapter:
            self.unread.add(actor)
            self.port.publish("onAgentStatus", {})
        # Invalidation only. Never append arbitrary event text to the transcript.
        self.port.publish("onWorkspaceChange", {key: payload[key] for key in
                          ("actor", "history", "request", "state") if isinstance(payload.get(key), str)})

    def route(self, view, name, value):
        if name == "onChatState":
            actor = view.chat.conf_uid
            previous = self.last_answer.get(actor)
            self.last_answer[actor] = view.latest_assistant
            if self.port.adapter is not view and view.latest_assistant and previous != view.latest_assistant:
                self.unread.add(actor)
            status = (actor, value.get("aiState"), view.chat.history_ready, view.chat.connected,
                      actor in self.unread)
            changed = self.last_status.get(view.chat) != status
            self.last_status[view.chat] = status
            if changed and self.port.adapter is not view:
                # Invalidate the roster, never forward another actor's conversation.
                self.port.publish("onAgentStatus", {})
        if self.port.adapter is view:
            self.port.publish(name, value)

    def release_inactive(self):
        self.pending = {k:v for k,v in self.pending.items() if v[1]()}

    def request(self, body, done, active):
        from .tool_review import sign_workspace
        if not self.primary.history_ready:
            raise Rejected("workspace_offline")
        self.release_inactive()
        rid = uuid4().hex
        owner = self.primary.client_uid
        signature = sign_workspace(owner, rid, body)
        change = "operation" in body and body["action"] != "receipt"
        self.pending[rid] = (done, active, owner, change)
        if not self.primary._send_json(dict(type="agent-work", request_id=rid, command=body, signature=signature)):
            self.pending.pop(rid, None)
            done(dict(ok=False, error="work_submission_unconfirmed", unknownResult=change))

    def disconnected(self):
        pending, self.pending = self.pending, {}
        for done, active, owner, change in pending.values():
            if active():
                done(dict(ok=False, error="workspace_disconnected", unknownResult=change))

    def workspace_event(self, payload):
        if self.primary.client_uid != payload.get("owner"):
            return
        if payload.get("type") == "agent-work-result":
            request = self.pending.pop(payload.get("request_id"), None)
            if request and request[1]() and request[2] == self.primary.client_uid:
                request[0](payload["result"])
            return
        prior = self.paused
        self.paused = set(payload["paused"])
        self.working = payload["working"]
        self.work_unread = payload["unread"]
        self.port.publish("onAgentWork", dict(unread=self.work_unread, working=self.working,
                                               changed=payload.get("changed"), paused=payload["paused"]))
        if prior != self.paused:
            self.port.publish("onChatState", self.port.adapter.chat_state())

    def status(self):
        from .agent_profiles import profile_issue
        active = self.port.adapter.chat
        clients = {view.chat.conf_uid: view for view in self.views.values() if view.chat.conf_uid and view.chat.connected}
        pets = getattr(self.controller, "pet_agents", {})
        roster = {item["agent_id"]: item for item in getattr(self.primary, "agent_roster", [])}
        items = []
        for actor, spec in getattr(self.controller, "desktop_agents", {}).items():
            channel = clients.get(actor)
            view = channel if channel and channel.chat.history_ready else None
            pet = pets.get(actor, {})
            row = roster.get(actor, {})
            issue = profile_issue(row)
            if issue:
                view = None
            renderer = pet.get("renderer") or {}
            capability = pet.get("capability") or {}
            items.append(dict(issue=issue,
                connected=bool(channel and channel.chat.connected), handshake=view is not None,
                rendererReady=None if spec.headless else renderer.get("available") is True,
                petConnected=None if spec.headless else renderer.get("wsConnected") is True,
                modelReady=None if spec.headless else capability.get("modelReady") is True,
                id=actor, name=spec.aliases[0] if spec.aliases else row.get("name", actor),
                ready=view is not None, active=bool(view and view.chat is active),
                state=view.activity() if view else row.get("status", "offline"),
                paused=actor in self.paused, unread=actor in self.unread, working=self.working.get(actor, 0),
                visible=pet.get("visible"), presentation=pet.get("presentationInstance"),
                petState="headless" if spec.headless else capability.get("state", "unavailable"),
                reasoning=getattr(view.chat, "reasoning", {}) if view else {},
                headless=spec.headless, model=view.chat.effective_model if view else "",
                project=view.chat.active_project_id if view else "", local=spec.local_only,
            ))
        return dict(ok=True, agents=items, workUnread=self.work_unread)

    def lookup(self, actor):
        if any(row.get("agent_id") == actor and row.get("status") == "unavailable"
               for row in getattr(self.primary, "agent_roster", [])):
            raise Rejected("agent_unavailable")
        for view in self.views.values():
            if view.chat.history_ready and view.chat.conf_uid == actor:
                return view
        raise Rejected("agent_unavailable")

    def focus(self, actor):
        view = self.lookup(actor)
        current = self.port.adapter
        if current is view:
            return self.status()
        if (current.capture_identity or current.profile_wait or
                current.history_wait and current.history_wait["method"] != "getHistories"):
            raise Rejected("agent_operation_pending")
        c = self.controller
        characters = [key for key, rec in c.character_records.items() if rec.conf_uid == actor]
        projects = [key for key, rec in c.project_records.items() if rec.project_id == view.chat.active_project_id]
        if len(characters) != 1 or len(projects) != 1:
            raise Rejected("agent_profile_unavailable")
        if not c.lifecycle.lock.acquire(blocking=False):
            raise Rejected("lifecycle_busy")
        try:
            current.scope_cancelled.set()
            current.scope_cancelled = Event()
            view.identity()
            view.revision = max(view.revision, current.revision) + 1
            view.memory_read = view.memory_snapshot = view.runtime_snapshot = None
            self.port.adapter = self.port.broker.adapter = view
            self.unread.discard(actor)
            c.set_selected_character(characters[0])
            c.set_selected_project(projects[0])
            c.focused_client_uid = view.chat.client_uid
            c.llm_model, c.thinking_power = view.chat.effective_model, view.chat.thinking_power
            c.set_outfit(getattr(c, "actor_outfits", {}).get(actor, "normal"))
        finally:
            c.lifecycle.lock.release()
        self.port.publish("onChatState", view.chat_state())
        self.port.refresh_status()
        return self.status()

    def present(self, actor, visible, instance):
        if actor not in getattr(self.controller, "desktop_agents", {}) or not instance:
            raise Rejected("agent_unavailable")
        return self.controller.run_pet_command("show-pet" if visible else "hide-pet", {
            "agentId": actor, "expectedPresentation": instance,
        })
