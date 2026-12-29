"""Feature-off Work UI protocol. No Qt, storage, socket or service ownership."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from threading import Event

CONTRACT = "kuro.qt.work.v1"
METHODS = frozenset(("workspace", "agentWork", "getAgents", "focusAgent", "presentAgent", "schedule", "getState", "getData", "getChatState", "getChatHistory",
    "getProfile", "applyProfile", "getHistories", "createHistory", "selectHistory", "historyProjects", "historyPage",
    "deleteHistory", "getMemories", "memoryAction", "getTools", "sendText",
    "refreshMail", "getMailMessage", "control", "closeWindow", "minimizeWindow",
    "toggleMaximizeWindow", "getWindowState", "startWindowMove", "startWindowResize",
    "getAssistantSettings", "updateAssistantSettings", "updateToolPolicy",
    "updateReasoning", "getChatSpeechSettings", "updateChatSpeechSettings", "getPlayback", "changePlayback",
    "getVoiceControls", "resolveVoiceControls", "previewVoiceControls", "updateVoiceControls"))
WINDOW_EDGES = frozenset(("top", "bottom", "left", "right",
                         "top-left", "top-right", "bottom-left", "bottom-right"))
IDENTITY_KEYS = {"actor", "history", "context", "client", "revision"}
MAX_BYTES = 12 * 1024 * 1024


class Rejected(ValueError):
    pass


def error(code, *, unknown=False):
    return {"ok": False, "error": code, "unknownResult": unknown, "retry": False}


def object_fields(value, allowed, required=()):
    if not isinstance(value, dict) or set(value) - set(allowed) or set(required) - set(value):
        raise Rejected("invalid_fields")


def string(value, limit=160, *, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()) or "\x00" in value:
        raise Rejected("invalid_string")
    return value


def attachments(values):
    if not isinstance(values, list) or len(values) > 6:
        raise Rejected("attachments_limit")
    total = 0
    mime_kinds = {"image/png": "image", "image/jpeg": "image", "image/webp": "image",
                  "text/plain": "text", "application/pdf": "binary", "audio/wav": "audio", "audio/x-wav": "audio"}
    for item in values:
        object_fields(item, {"kind", "name", "size", "mime_type", "data"}, {"kind", "name", "size", "mime_type", "data"})
        string(item["name"], 240)
        mime = item["mime_type"]
        if not isinstance(mime, str) or mime_kinds.get(mime) != item["kind"]:
            raise Rejected("attachment_type_unsupported")
        if type(item["size"]) is not int or not 0 < item["size"] <= 4 * 1024 * 1024:
            raise Rejected("attachment_size")
        data = string(item["data"], 6 * 1024 * 1024)
        prefix = f"data:{mime};base64,"
        if not data.startswith(prefix):
            raise Rejected("attachment_data_url")
        try:
            raw = base64.b64decode(data[len(prefix):], validate=True)
        except ValueError as exc:
            raise Rejected("attachment_encoding") from exc
        if len(raw) != item["size"]:
            raise Rejected("attachment_size_mismatch")
        total += len(raw)
    if total > 8 * 1024 * 1024:
        raise Rejected("attachments_total_limit")


def validate(method, p):
    """Return whether a command changes state (separate from native confirmation)."""
    if method not in METHODS:
        raise Rejected("unsupported_method")
    if method == "workspace":
        from .qt_workspace import validate_workspace
        return validate_workspace(p)
    if method == "agentWork":
        from .agent_work_contract import check
        try:
            return check(p)
        except (TypeError, ValueError, OverflowError):
            raise Rejected("invalid_work_command") from None
    if method == "getAgents":
        object_fields(p, set())
        return False
    if method in {"focusAgent", "presentAgent"}:
        fields = {"actor"} if method == "focusAgent" else {"actor", "visible", "instance"}
        object_fields(p, fields, fields)
        string(p["actor"])
        if method == "presentAgent":
            string(p["instance"])
            if type(p["visible"]) is not bool:
                raise Rejected("invalid_visibility")
        return True
    if method == "historyPage":
        keys = {"page", "revision", "query"}
        object_fields(p, keys, keys)
        if type(p["page"]) is not int or p["page"] < -1:
            raise Rejected("invalid_history_page")
        string(p["revision"], 64, empty=True)
        if not isinstance(p["query"], str):
            raise Rejected("invalid_history_query")
        return True
    if method == "historyProjects":
        fields = {"list": set(), "create": {"name"}, "rename": {"folderId", "name"},
                  "remove": {"folderId", "name"}, "move": {"folderId", "historyUid"}}
        action = p.get("action") if isinstance(p, dict) else None
        if not isinstance(action, str) or action not in fields:
            raise Rejected("invalid_project_action")
        required = fields[action] | ({"action"} if action == "list" else {"action", "revision"})
        object_fields(p, required, required)
        if action == "list":
            return False
        if type(p["revision"]) is not int or p["revision"] < 0:
            raise Rejected("invalid_revision")
        if "name" in p and not string(p["name"], 60).isprintable():
            raise Rejected("invalid_project_name")
        if "folderId" in p and not (action == "move" and p["folderId"] == ""):
            if not re.fullmatch("[0-9a-f]{32}", string(p["folderId"])):
                raise Rejected("invalid_folder")
        if "historyUid" in p:
            string(p["historyUid"], 300)
        return True
    if method == "startWindowResize":
        object_fields(p, {"edge"}, {"edge"})
        if not isinstance(p["edge"], str) or p["edge"] not in WINDOW_EDGES:
            raise Rejected("invalid_window_edge")
        return False
    if method == "updateAssistantSettings":
        from kuro_core.assistant_settings import validate_settings
        object_fields(p, {"settings", "expectedRevision"}, {"settings", "expectedRevision"})
        validate_settings(p["settings"])
        if not isinstance(p["expectedRevision"], str) or not re.fullmatch(r"[a-f0-9]{64}", p["expectedRevision"]):
            raise Rejected("assistant_settings_revision_required")
        return True
    if method == "changePlayback":
        fields = {"action", "instanceId", "revision"}
        if isinstance(p, dict) and p.get("action") == "set-playback":
            fields.update(("volume", "restore", "commit"))
        object_fields(p, fields, fields)
        string(p["instanceId"])
        if type(p["revision"]) is not int or p["revision"] < 0:
            raise Rejected("invalid_playback_revision")
        if p["action"] == "set-playback":
            if (type(p["volume"]) is not int or not 0 <= p["volume"] <= 100
                    or type(p["restore"]) is not int or not 1 <= p["restore"] <= 100
                    or type(p["commit"]) is not bool):
                raise Rejected("invalid_playback_volume")
        elif p["action"] not in ("preview-voice", "stop-preview"):
            raise Rejected("invalid_playback_action")
        return True
    if method == "getVoiceControls":
        object_fields(p, set())
        return False
    if method in {"resolveVoiceControls", "previewVoiceControls", "updateVoiceControls"}:
        from .voice_controls import validate_controls
        fields = {"settings", "expectedRevision", "actor"}
        object_fields(p, fields, fields)
        string(p["actor"])
        if not re.fullmatch(r"[a-f0-9]{64}", string(p["expectedRevision"], 64)):
            raise Rejected("voice_revision_required")
        if p["settings"] is not None:
            if not isinstance(p["settings"], dict):
                raise Rejected("invalid_voice_controls")
            validate_controls(p["settings"])
        return method != "resolveVoiceControls"
    if method == "updateChatSpeechSettings":
        from .config import validate_chat_speech_settings
        object_fields(p, {"settings", "expectedRevision"}, {"settings", "expectedRevision"})
        validate_chat_speech_settings(p["settings"])
        if not isinstance(p["expectedRevision"], str) or not re.fullmatch(r"[a-f0-9]{64}", p["expectedRevision"]):
            raise Rejected("chat_speech_revision_required")
        return True
    if method == "updateToolPolicy":
        from .tool_policy_settings import validate_change
        validate_change(p)
        return True
    if method in {"applyProfile"}:
        object_fields(p, {"character_id", "project_id", "model", "thinking_power"},
                      {"character_id", "project_id", "model", "thinking_power"})
        for value in p.values(): string(value, 300)
        return True
    if method == "updateReasoning":
        keys = {"model", "level", "expectedRevision"}
        object_fields(p, keys, keys)
        string(p["level"], 16, empty=True)
        string(p["model"], 300)
        string(p["expectedRevision"], 64)
        return True
    if method == "sendText":
        if "reasoning_effort" in p:
            string(p["reasoning_effort"], 16)
        object_fields(p, {"text", "attachments", "reasoning_effort"}, {"text", "attachments"})
        string(p["text"], 32000, empty=True)
        attachments(p["attachments"])
        if not p["text"].strip() and not p["attachments"]: raise Rejected("empty_message")
        return True
    if method in {"selectHistory", "deleteHistory", "getHistories", "getMailMessage"}:
        keys = {"messageId"} if method == "getMailMessage" else {"historyUid", "historyTitle"}
        object_fields(p, keys)
        for value in p.values(): string(value, 300, empty=method == "getHistories")
        if method in {"selectHistory", "deleteHistory"} and not p.get("historyUid"):
            raise Rejected("history_required")
        return method in {"selectHistory", "deleteHistory"}
    if method == "memoryAction":
        object_fields(p, {"action", "payload"}, {"action", "payload"})
        action, body = p["action"], p["payload"]
        fields = {"add": {"content"}, "status": {"entry_id", "status", "content_digest"},
                  "delete": {"entry_id", "content_digest"}, "compact": set(), "source":{"entry_id","content_digest"}, "review": {"entries","status"}, "revise":{"entry_id","content_digest","content"}, "reprocess": set(), "backup": set(), "restore": set(), "formation": {"categories","scope"}}
        if not isinstance(action, str) or action not in fields: raise Rejected("memory_action_unsupported")
        object_fields(body, fields[action])
        if action == "formation":
            if (body.get("scope") not in {"global_user","project","character"} or not isinstance(body.get("categories"),list)
                    or any(not isinstance(v,str) or v not in {"preference","experience","goal"} for v in body["categories"])):
                raise Rejected("invalid_formation_scope")
        if action == "review":
            rows = body.get("entries")
            if not isinstance(rows,list) or not rows or body.get("status") not in {"active","disabled"}:
                raise Rejected("invalid_review_selection")
            for row in rows:
                object_fields(row,{"entry_id","content_digest"},{"entry_id","content_digest"})
                string(row["entry_id"])
                string(row["content_digest"],128)
            if len({r["entry_id"] for r in rows}) != len(rows):
                raise Rejected("duplicate_review_id")
        if action in {"add","revise"}: string(body.get("content"), 260)
        if action in {"status", "delete","revise","source"}: string(body.get("entry_id"))
        if "content_digest" in body: string(body["content_digest"], 128)
        if action == "status" and body.get("status") not in {"active", "disabled"}: raise Rejected("memory_status")
        return action != "source"
    if method == "schedule":
        object_fields(p, {"action", "payload"}, {"action", "payload"})
        action, body = p["action"], p["payload"]
        if action == "calendar":
            object_fields(body, {"action","account","calendarId","eventId","etag","scope","originalStartTime",
                                 "changes","operationId","desktopReminders","intervalMinutes","start","end","source","selected","draftId"}, {"action"})
            if body["action"] not in ("connect","disconnect","preferences","sync","window","get","receipt","create","update","cancel","refresh","preview","transfer","compare","rollback","withdraw"):
                raise Rejected("calendar_action_denied")
            return body["action"] not in ("get","receipt","window","sync","refresh","preview","compare")
        if action == "materialize": raise Rejected("materialize_owned_by_core_scheduler")
        if action == "notification-action":
            object_fields(body, {"action", "id", "until", "preferences", "confirmed", "expectedRevision", "idempotencyKey"}, {"action", "expectedRevision", "idempotencyKey"})
            if body["action"] not in {"dismiss", "snooze", "preferences"}: raise Rejected("notification_delivery_owned_by_qt")
            fields = {"dismiss": {"action", "id"}, "snooze": {"action", "id", "until"}, "preferences": {"action", "preferences"}}[body["action"]]
            object_fields(body, fields | {"expectedRevision", "idempotencyKey", "confirmed"}, fields | {"expectedRevision", "idempotencyKey"})
            if body["action"] != "preferences": string(body["id"], 100)
            if body["action"] == "snooze": string(body["until"], 80)
            if body["action"] == "preferences":
                object_fields(body["preferences"], {"timezone", "quietEnabled", "quietStart", "quietEnd"}, {"timezone", "quietEnabled", "quietStart", "quietEnd"})
                if type(body["preferences"]["quietEnabled"]) is not bool: raise Rejected("invalid_boolean")
                for key in ("timezone", "quietStart", "quietEnd"): string(body["preferences"][key], 80)
            string(body["expectedRevision"], 64); string(body["idempotencyKey"])
            if not re.fullmatch(r"[a-f0-9]{64}", body["expectedRevision"]): raise Rejected("notification_revision_required")
            body.pop("confirmed", None)
            return True
        fields = {"status": set(), "notifications": {"cursor"}, "view": {"start", "end", "timezone", "limit", "offset"},
                  "item": {"id"}, "prepare": {"item"}, "mutate": {"action", "idempotencyKey", "id", "expectedRevision", "item", "scope", "occurrenceDate", "confirmed"}}
        if not isinstance(action, str) or action not in fields: raise Rejected("schedule_action_unsupported")
        object_fields(body, fields[action])
        if action == "notifications" and "cursor" in body: string(body["cursor"], 200)
        if action == "item": string(body.get("id"))
        if action == "view":
            for key in ("start", "end", "timezone"): string(body.get(key), 80)
            for key, maximum in (("limit", 200), ("offset", 100000)):
                if key in body and (type(body[key]) is not int or not 0 <= body[key] <= maximum): raise Rejected("schedule_bounds")
        if action in {"prepare", "mutate"} and "item" in body:
            if not isinstance(body["item"], dict): raise Rejected("schedule_item")
        if action == "prepare" and set(body) != {"item"}: raise Rejected("schedule_item")
        if action == "mutate":
            string(body.get("idempotencyKey"))
            if body.get("action") not in {"create", "update", "cancel", "complete", "skip", "reopen"}: raise Rejected("schedule_mutation")
            if body["action"] != "create":
                string(body.get("id"))
                if type(body.get("expectedRevision")) is not int or body["expectedRevision"] < 1: raise Rejected("schedule_revision_required")
            # A renderer-supplied confirmed:true is never authority.
            body.pop("confirmed", None)
            return True
        return False
    if method == "control":
        if "reasoning_effort" in p:
            if p.get("action") != "mic-submit":
                raise Rejected("invalid_reasoning_target")
            string(p["reasoning_effort"], 16)
        object_fields(p, {"action", "payload", "reasoning_effort"}, {"action", "payload"})
        string(p["action"], 80)
        object_fields(p["payload"], {"enabled", "outfitId", "expressionId"})
        if "enabled" in p["payload"] and type(p["payload"]["enabled"]) is not bool: raise Rejected("invalid_boolean")
        return p["action"] != "interrupt"
    object_fields(p, set())
    return method == "createHistory"


def requires_confirmation(method, payload):
    # Ordinary chat/create/select use the explicit UI action + downstream policy.
    return (method == "memoryAction" and payload.get("action") != "source"
            or method == "historyProjects" and payload["action"] == "remove"
            or method in {"deleteHistory", "applyProfile", "updateAssistantSettings", "updateToolPolicy"}
            or method == "schedule" and (payload.get("action") in {"mutate", "notification-action"}
                or payload.get("action") == "calendar" and payload["payload"]["action"] in
                   {"connect","disconnect","preferences","create","update","cancel","transfer","rollback","withdraw"})
            or method == "control" and payload.get("action") not in {
                "interrupt", "set-outfit", "set-expression", "show-pet", "arrange-pet",
                "restore-placement", "reset-pet-position", "move-next-display", "retry-pet-model",
                "set-force-ignore-mouse", "set-game-mode"})


@dataclass
class Pending:
    request: dict
    started: float
    mutation: bool  # Fences unrelated desktop edits until the owner responds.
    changes_state: bool  # Includes separately reconciled playback and workspace commands.
    timed_out: bool = False
    cancelled: Event = field(default_factory=Event)


class Completion:
    """One dispatch lifetime, also consulted before starting queued owner work."""
    def __init__(self, broker, rid, pending):
        self.broker, self.rid, self.pending = broker, rid, pending

    def active(self):
        return not self.pending.cancelled.is_set()

    def __call__(self, result):
        if self.active(): self.broker.complete(self.rid, result)


class RequestBroker:
    """Called only on the GUI thread. Worker completions must be queued to that thread."""
    def __init__(self, adapter, confirm, emit, *, clock=time.monotonic, timeout=20, watch=None):
        self.adapter, self.confirm, self.emit = adapter, confirm, emit
        self.clock, self.timeout = clock, timeout
        self.pending = {}
        self.seen = set()
        self.web_sequences = {}
        self.closed = False
        self.mutation_pending = False
        self.uncertain = False
        self.calendar_unknown = None
        self.watch = watch

    def _deferred_switch(self, pending):
        return (pending.request["method"] == "applyProfile"
                and getattr(self.adapter, "has_pending_switch", False))

    def _update_watch(self):
        if self.watch:
            # A deferred profile switch may still settle after a visible timeout.
            self.watch(any(not row.timed_out or self._deferred_switch(row)
                           for row in self.pending.values()))

    def response(self, request, result):
        if self.closed: return
        self.emit({"contract": CONTRACT, "id": request.get("id"),
                   "expected": request.get("expected"), "identity": self.adapter.identity(), "result": result})

    def submit(self, raw):
        request = {}
        owns_pending = False
        try:
            if self.closed: raise Rejected("bridge_closed")
            if not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_BYTES: raise Rejected("request_size")
            request = json.loads(raw)
            object_fields(request, {"contract", "id", "expected", "method", "payload"}, {"contract", "id", "expected", "method", "payload"})
            if request["contract"] != CONTRACT: raise Rejected("contract_mismatch")
            rid = string(request["id"], 80)
            if not re.fullmatch(r"[A-Za-z0-9_-]+", rid): raise Rejected("request_id")
            # OwnerTransport sends monotonically numbered IDs on one ordered Qt channel.
            # Remember the high-water mark so polling cannot exhaust the replay set.
            web = re.fullmatch(r"web-([a-f0-9-]{36})-([1-9][0-9]*)", rid)
            if rid in self.seen or (web and int(web[2]) <= self.web_sequences.get(web[1],0)):
                # A duplicate must not complete/release an in-flight mutation.
                # Its original correlated response (or timeout) remains authoritative.
                if rid in self.pending: return
                raise Rejected("duplicate_request_no_replay")
            if not web or web[1] not in self.web_sequences:
                if len(self.seen)+len(self.web_sequences) >= 10000: raise Rejected("session_request_limit")
            if web:self.web_sequences[web[1]]=int(web[2])
            else:self.seen.add(rid)
            if len(self.pending) >= 12: raise Rejected("busy")
            if request["method"] == "hello":
                object_fields(request["payload"], set())
                self.response(request, {"ok": True, "identity": self.adapter.identity()})
                return
            object_fields(request["expected"], IDENTITY_KEYS, IDENTITY_KEYS)
            for key in ("actor", "client", "context", "history"): string(request["expected"][key], 300, empty=True)
            if type(request["expected"]["revision"]) is not int or request["expected"]["revision"] < 0: raise Rejected("invalid_revision")
            if request["expected"] != self.adapter.identity(): raise Rejected("stale_context")
            changes_state = validate(request["method"], request["payload"])
            # Pet serializes playback with instance/revision checks. Its result
            # can be read back without fencing unrelated chat mutations.
            # Workspace mutations have their own signed operation/receipt journal.
            mutation = changes_state and request["method"] not in {"changePlayback", "previewVoiceControls", "agentWork", "workspace"}
            if mutation and (self.mutation_pending or self.uncertain): raise Rejected("busy_or_unknown_result")
            # Validate owner-specific scopes before displaying any confirmation.
            prepared = self.adapter.prepare(request["method"], copy.deepcopy(request["payload"]))
            self.pending[rid] = Pending(
                request, float("inf") if requires_confirmation(request["method"], prepared) else self.clock(),
                mutation=mutation, changes_state=changes_state,
            )
            owns_pending = True
            if mutation:
                self.mutation_pending = True
            if requires_confirmation(request["method"], prepared):
                accepted = self.confirm(request["method"], copy.deepcopy(prepared))
                # Native modal dialogs run a nested event loop. Quit may have
                # closed this broker while the confirmation was visible.
                if self.closed or rid not in self.pending: return
                if not accepted:
                    self.complete(rid, {"ok": False, "cancelled": True, "error": "cancelled"})
                    return
                if request["expected"] != self.adapter.identity():
                    self.complete(rid, error("confirmation_context_changed"))
                    return
            self.pending[rid].started = self.clock()
            self._update_watch()
            self.adapter.dispatch(request["method"], prepared, Completion(self, rid, self.pending[rid]))
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            code = str(exc) if isinstance(exc, Rejected) else "invalid_request"
            if isinstance(request, dict) and isinstance(request.get("id"), str) and request["id"] in self.pending:
                if owns_pending: self.complete(request["id"], error(code))
            else:
                self.response(request if isinstance(request, dict) else {}, error(code))

    @staticmethod
    def _calendar_body(request):
        payload = request["payload"]
        if request["method"] == "schedule" and payload.get("action") == "calendar":
            return payload["payload"]
        return {}

    def _mark_unknown(self, pending):
        self.uncertain = True
        body = self._calendar_body(pending.request)
        if body.get("action") in ("create", "update", "cancel","withdraw") and body.get("operationId"):
            self.calendar_unknown = pending.request

    def _settle_calendar(self, request, result):
        original = self.calendar_unknown
        if not original or request["expected"] != original["expected"] or not result.get("ok"):
            return
        query, body = self._calendar_body(request), self._calendar_body(original)
        receipt = result.get("calendar")
        if query.get("action") != "receipt" or not isinstance(receipt, dict):
            return
        op = body["operationId"]
        digest = hashlib.sha256(json.dumps(dict(body, confirmed=True), ensure_ascii=False,
                                          sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if (query.get("operationId") != op or receipt.get("operationId") != op.lower()
                or (receipt.get("state")!="withdrawn" if body["action"]=="withdraw" else receipt.get("digest") != digest)):
            return
        if not ((receipt.get("state") in ("accepted","applied") and receipt.get("applied") is True)
                or (receipt.get("state") in ("failed","withdrawn","draft","queued","retryable") and receipt.get("applied") is False)):
            return
        late = self.pending.get(original["id"])
        if late and late.timed_out:
            self.pending.pop(original["id"])
            self.mutation_pending = False
        self.calendar_unknown = None
        self.uncertain = False

    def complete(self, rid, result):
        pending = self.pending.pop(rid, None)
        if pending is None or self.closed: return
        self._update_watch()
        pending.cancelled.set()
        if pending.mutation: self.mutation_pending = False
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            result = error("invalid_owner_result", unknown=pending.changes_state)
        try:
            if len(json.dumps(result, allow_nan=False).encode("utf-8")) > MAX_BYTES:
                result = error("owner_result_too_large", unknown=pending.changes_state)
        except (TypeError, ValueError):
            result = error("invalid_owner_result", unknown=pending.changes_state)
        if result.get("unknownResult") and pending.mutation: self._mark_unknown(pending)
        if (pending.mutation and self._calendar_body(pending.request).get("action") in ("create","update","cancel")
                and isinstance(result.get("calendar"),dict) and result["calendar"].get("state")=="unknown"):
            self._mark_unknown(pending)
        if pending.timed_out: return  # Never overwrite a visible unknown result with late success.
        current = self.adapter.identity()
        created_history = (pending.request["method"] == "sendText" and not pending.request["expected"]["history"]
            and result.get("createdHistory") is True and bool(current["history"])
            and all(pending.request["expected"][k] == current[k] for k in ("actor", "context", "client")))
        initial_history = (pending.request["method"] == "getHistories" and not pending.request["expected"]["history"]
            and result.get("historyUid") == current["history"]
            and all(pending.request["expected"][k] == current[k] for k in ("actor", "context", "client")))
        if (result.get("ok") and pending.request["method"] in {"createHistory", "selectHistory", "deleteHistory"}
                and any(pending.request["expected"][key] != current[key] for key in ("client", "actor", "context"))):
            result = error("stale_history_completion", unknown=pending.changes_state)
        elif (result.get("ok") and not created_history and not initial_history and pending.request["expected"] != current
                and pending.request["method"] not in {"createHistory", "selectHistory", "deleteHistory", "applyProfile", "focusAgent"}):
            result = error("stale_completion", unknown=pending.changes_state)
        if result.get("unknownResult") and pending.mutation: self._mark_unknown(pending)
        self._settle_calendar(pending.request, result)
        self.response(pending.request, result)

    def expire(self):
        if self.closed: return
        for pending in list(self.pending.values()):
            deferred = self._deferred_switch(pending)
            if deferred:
                # A lost HTTP receipt can be resolved by the launcher after
                # the WS change. Only settle this particular deferred switch.
                outcome = self.adapter.profile_outcome()
                if outcome is not None:
                    self.adapter.abandon("applyProfile")
                    if pending.timed_out:
                        self.uncertain = False
                    self.complete(pending.request["id"], outcome)
                    continue
            calendar = pending.request["method"] == "schedule" and pending.request["payload"].get("action") == "calendar"
            # Preview wraps the existing 180 s synthesis, normal Qt deadline and 5 s Pet command.
            limit = {"applyProfile": 95, "previewVoiceControls": 180 + self.timeout + 5}.get(
                pending.request["method"], 75 if calendar else self.timeout)
            if not pending.timed_out and self.clock() - pending.started >= limit:
                pending.timed_out = True
                pending.cancelled.set()
                if pending.mutation: self._mark_unknown(pending)
                abandon = getattr(self.adapter, "abandon", None)
                if callable(abandon) and not deferred:
                    abandon(pending.request["method"])
                unknown = pending.changes_state
                self.response(pending.request, error("timeout_result_unknown" if unknown else "read_timeout", unknown=unknown))
                if not pending.mutation: self.pending.pop(pending.request["id"], None)
        self._update_watch()

    def close(self):
        if self.closed: return
        self.closed = True
        for pending in self.pending.values(): pending.cancelled.set()
        self.pending.clear()
        self._update_watch()
        close = getattr(self.adapter, "close", None)
        if callable(close): close()
