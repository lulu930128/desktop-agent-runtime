"""Qt-only boundary for the authenticated local workspace. No renderer credentials."""
from __future__ import annotations

import http.client
import json
import os
import re
from pathlib import Path
from uuid import UUID, uuid4

from .qt_web_protocol import Rejected, error, object_fields, string

# The renderer has no generic HTTP, send, deviceAck, or Pet command capability.
_FIELDS = {
    "roles": "", "history": "actor q project", "get": "actor history page revision before",
    "receipt": "actor history request", "projects": "", "tools": "actor",
    "settings": "actor project history", "memories": "actor history project q",
    "tasks": "actor job", "stop": "actor request", "toolRefresh": "actor server reconnect",
    "projectUpdate": "action actor history project revision patch folderId",
    "settingsUpdate": "actor scope project history patch revision",
}
_VOICE = {
    "status": "", "focus": "history project", "pin": "history project", "unpin": "",
    "settings": "mode remote background_enabled watched_tasks urgent_tasks",
    "policy": "history project foreground background reset", "read": "task version",
    "lookup": "summary_id", "stop": "request", "play": "history message_id",
}


def valid_id(value):
    try:
        return isinstance(value, str) and value == str(UUID(value))
    except ValueError:
        return False


def validate_workspace(command):
    object_fields(command, {"op", "args", "id"}, {"op", "args"})
    op = string(command["op"], 40)
    args = command["args"]
    object_fields(args, args if isinstance(args, dict) else ())
    action = args.get("action", "")
    if not isinstance(action, str):
        raise Rejected("invalid_action")
    if op == "voice" and action in _VOICE:
        fields = "actor action device " + _VOICE[action]
        write = action not in {"status", "lookup"}
        if args.get("device") != "desktop":
            raise Rejected("invalid_device")
        if action == "read":
            object_fields(args, fields.split(), {"actor", "task", "version"})
    elif op in _FIELDS:
        fields = _FIELDS[op]
        write = op in {"stop", "projectUpdate", "settingsUpdate", "toolRefresh"}
    else:
        raise Rejected("invalid_workspace_operation")
    object_fields(args, fields.split())
    if write != ("id" in command) or write and not valid_id(command["id"]):
        raise Rejected("invalid_workspace_id")
    if op == "settingsUpdate":
        if args.get("scope") == "device":
            from .qt_workspace_device import validate_appearance
            validate_appearance(args.get("patch"))
        elif args.get("scope") not in ("global", "role", "project", "conversation"):
            raise Rejected("invalid_settings_scope")
        else:
            object_fields(args.get("patch"), {"model", "thinking", "style", "voice"})
    if op == "projectUpdate":
        if action not in {"create", "update", "bind", "upgrade"}:
            raise Rejected("invalid_project_action")
        if action == "upgrade":
            object_fields(args, {"actor","action","folderId","revision"}, {"actor","folderId","revision"})
        elif action != "bind":
            object_fields(args.get("patch"), "name icon actor model thinking instructions tools memory references style path voice".split())
        elif "patch" in args:
            raise Rejected("invalid_binding")
    for key, val in args.items():
        if op == "get" and key == "revision":
            string(val, 256)
        elif key in {"before", "page"}:
            if (type(val) is not int or val < 1 or (key == "page" and val > 120)
                    or (key == "before" and (not args.get("revision") or val > 2**53-1))):
                raise Rejected("invalid_page")
        elif key in {"version", "revision"}:
            if type(val) is not int or val < 0:
                raise Rejected("invalid_version")
        elif key in {"remote", "background_enabled", "reset", "reconnect"}:
            if type(val) is not bool:
                raise Rejected("invalid_flag")
        elif key in {"watched_tasks", "urgent_tasks"}:
            if not isinstance(val, list) or len(val) > 256:
                raise Rejected("invalid_tasks")
            for item in val:
                string(item)
        elif key != "patch":
            string(val, 512, empty=key in {"project", "q"})
    if len(json.dumps(command, ensure_ascii=False)) > 200000:
        raise Rejected("workspace_size")
    return write


def check_scope(command, identity):
    args = command["args"]
    if command["op"] == "history":
        return  # Read-only search across registered actors. Selection still requires focusAgent.
    if command["op"] == "voice" and args["action"] == "read":
        # The desktop inbox spans actors. Gateway verifies the task's actor and
        # event version. The broker still fences the submitting view's identity.
        return
    if (args.get("actor", identity["actor"]) != identity["actor"]
            or args.get("history", identity["history"]) != identity["history"]):
        raise Rejected("workspace_context_changed")
    if command["op"] == "voice" and args["action"] in {"focus", "pin", "play"}:
        if not args.get("history") or not args.get("actor"):
            raise Rejected("workspace_identity_required")


def workspace_call(controller, command):
    """Fixed IPv4 loopback, no proxies, redirect following, retries or raw exceptions."""
    port = controller.cfg.llm_port
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=14)
    try:
        token = (Path(os.environ["LOCALAPPDATA"]) / "Kuro" / "workspace.token").read_text(encoding="utf-8").strip()
        if not token:
            return error("OFFLINE")
        body = json.dumps({**command, "op": "ai." + command["op"]}, allow_nan=False).encode()
        connection.request("POST", "/launcher/workspace", body, {
            "Content-Type": "application/json", "Authorization": "Bearer " + token, "X-Kuro-Source": "qt"})
        response = connection.getresponse()
        limit = 10 * 1024 * 1024
        raw = response.read(limit + 1)
        if len(raw) > limit:
            return error("WORKSPACE_RESPONSE_TOO_LARGE", unknown="id" in command)
        data = json.loads(raw)
        if response.status == 200 and isinstance(data, dict):
            return {"ok": True, "data": data}
        code = data.get("error") if isinstance(data, dict) else None
        if not isinstance(code, str) or not re.fullmatch("[a-zA-Z0-9_.-]{1,96}", code):
            code = "UNKNOWN"
        return error(code, unknown="id" in command and (code == "UNKNOWN" or response.status >= 500))
    except (KeyError, ValueError, OSError, http.client.HTTPException):
        return error("WORKSPACE_UNCONFIRMED", unknown="id" in command)
    finally:
        connection.close()


def device_ack(controller, actor, request, result, *, operation=None):
    return workspace_call(controller, {"op": "deviceAck", "id": operation or str(uuid4()),
                                       "args": dict(actor=actor, request=request, **result)})
