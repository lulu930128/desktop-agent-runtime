"""Single-tool policy switches from the authenticated owner workspace.

remoteUpdate is a distinct, device-authorized Web operation. The legacy update
contract still requires a matching signed Qt decision for old clients.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import re

from kuro_launcher.tool_policy_settings import ToolPolicySettings, validate_change
from kuro_launcher.tool_review import VERIFY_ENV, ToolReviews
from ..mcpp.privacy import safe_text
from ..mcpp.tool_identity import split_identity, legacy_name
from ..mcpp.tool_policy_manager import _default_policy_path
from .receipts import digest
from .records import WorkError, expect, decode

# Gateway aborts at 30s, Next at 35s. Reserve 5s for transport, inventory CAS and readback.
REVIEW_SECONDS = 25


def _settings():
    canonical = Path(__file__).resolve().parents[3] / "tool_policy.json"
    expect(_default_policy_path().absolute() == canonical, "REJECTED")
    return ToolPolicySettings(canonical)


def _session(gateway, actor):
    uid, context = gateway.target(actor)
    expect(not getattr(context, "qt_profile_switching", False), "BUSY")
    identity = dict(client_uid=uid, conf_uid=actor, history_uid=context.history_uid or "",
                    context_id=gateway.host._history_identity(context)["context_id"])
    executor = context.tool_executor
    reviews = getattr(executor, "reviews", None)
    socket = gateway.host.client_connections.get(uid)
    # Never pair on behalf of Web. Only the existing Qt transport has the private signer.
    if not (isinstance(reviews, ToolReviews) and os.environ.get(VERIFY_ENV) and socket
            and reviews.identity() == identity and reviews.send == socket.send_text):
        reviews = None
    return identity, executor, reviews


def _reviews(identity, reviews):
    pending, receipts = [], []
    if reviews:
        for key, (message, future) in reviews.pending.items():
            if not future.done() and message["identity"] == identity:
                pending.append(dict(id=key, tool=message["review"]["tool"]))
        for key, record in reversed(list(reviews.receipts.items())[-30:]):
            receipts.append(dict(id=key, status=record.get("status"), reason=record.get("reason_code")))
    return dict(actor=identity["conf_uid"], confirmation_available=bool(reviews),
                pending=pending, receipts=receipts)


def _list(settings, identity, executor, reviews):
    inventory = executor.inventory() if executor else {}
    policy = settings.read(inventory)
    # The native editor may materialize an inherited owner-service toggle. Do not
    # materialize unknown tools, legacy aliases or non-owner grants.
    _, _, configured = settings._load()
    expect(configured.digest == policy["digest"], "CONFLICT")
    live = {row["name"]: row for row in inventory.get("tools", [])}
    for tool in policy["tools"]:
        name = tool["name"]
        tool.pop("description", None)
        tool["label"] = safe_text(tool["label"] or name, limit=512)
        service, wire = split_identity(name)
        tool["editable"] = bool(service and wire and (name in configured.tools or (
            name in live and service in configured.owner_services and legacy_name(name) not in configured.tools)))
        tool["discovered"] = name in live
        if name in configured.tools:
            tool["mode"] = configured.tools[name].get("mode", configured.default_mode)
    # Include the discovery snapshot: a schema change invalidates pending approvals.
    revision = digest([identity, policy["digest"], live, bool(reviews)])
    result = {k: policy[k] for k in ("tools", "digest", "runtime_adoption", "restart_required", "default_mode")}
    return dict(result, actor=identity["conf_uid"], confirmation_available=bool(reviews),
                remote_confirmation=True, review_seconds=REVIEW_SECONDS, revision=revision), inventory


async def _update(gateway, actor, settings, payload, request, *, remote=False):
    identity, executor, reviews = _session(gateway, actor)
    expect(remote or reviews, "REJECTED")
    expect(not (reviews and reviews.pending) and gateway.host._is_client_idle_for_switch(identity["client_uid"])[0], "BUSY")
    info, _ = _list(settings, identity, executor, reviews)
    expect(payload["revision"] == info["revision"], "CONFLICT")
    name, enabled = payload["name"], payload["enabled"]
    tool = next((row for row in info["tools"] if row["name"] == name), None)
    expect(tool and tool["editable"] and tool["enabled"] is not enabled, "REJECTED")
    change = dict(name=name, enabled=enabled, expectedDigest=info["digest"])
    validate_change(change)
    result = dict(actor=actor, request=request, name=name, enabled=enabled,
                  channel="device" if remote else "qt")
    review_id, decision = None, "approved"
    if not remote:
        preview = {"影響": "所有角色共用，僅變更此開關，不執行工具。原有權限與參數限制仍適用。",
                   "操作": "啟用" if enabled else "停用", "工具": name, "原政策": tool["mode"],
                   "來源": "私人 Web", "版本": info["revision"],
                   "期限": f"送出後 {REVIEW_SECONDS} 秒內須收到桌面簽核。逾時不套用，遲到的決定無效。"}
        deadline = asyncio.get_running_loop().time() + REVIEW_SECONDS
        try:
            review_id, decision = await asyncio.wait_for(
                reviews.request("MCP 政策設定", change, preview, info["digest"], info["revision"], request),
                REVIEW_SECONDS)
        except asyncio.TimeoutError:
            return dict(result, persisted=False, decision="expired")
        if asyncio.get_running_loop().time() >= deadline:
            return dict(result, persisted=False, decision="expired")
        if decision != "approved":
            return dict(result, persisted=False, decision=decision, review=review_id)
        expect(reviews.receipts.get(review_id, {}).get("status") == "approved", "REJECTED")
    current, current_executor, paired = _session(gateway, actor)
    expect(current == identity and executor is current_executor and paired is reviews, "CONFLICT")
    expect(gateway.host._is_client_idle_for_switch(identity["client_uid"])[0], "BUSY")
    check, inventory = _list(settings, current, executor, paired)
    expect(check["revision"] == info["revision"], "CONFLICT")
    # No await between the identity check and native writer's lock / digest CAS.
    saved = settings.update(change, confirmed=True, inventory=inventory)
    try:
        after, _ = _list(settings, current, executor, paired)
        expect(after["digest"] == saved["digest"] and any(
            row["name"] == name and row["enabled"] is enabled for row in after["tools"]), "UNKNOWN")
    except Exception:
        raise WorkError("UNKNOWN") from None
    return dict(result, review=review_id, decision=decision,
                persisted=saved["persisted"], saved_digest=saved["digest"],
                runtime_adoption=after["runtime_adoption"], restart_required=after["restart_required"])


async def handle(gateway, actor, action, payload, request, write) -> dict:
    expect(isinstance(payload, dict), "INVALID")
    if not write:
        expect(action in ("list", "reviews") and not payload, "INVALID")
        session = _session(gateway, actor)
        if action == "reviews":
            report = _reviews(session[0], session[2])
            report["changes"] = []
            rows = gateway.store.db.execute(
                "SELECT id,state,result,updated FROM requests WHERE actor=? AND op='ai.toolPolicyWrite' "
                "ORDER BY rowid DESC LIMIT 30", (actor,))
            for row in rows:
                result = decode(row["result"]) if row["result"] else {}
                state = "unknown" if result.get("error") == "UNKNOWN" else row["state"]
                report["changes"].append(dict(request=row["id"], state=state, at=row["updated"],
                    **{k: result[k] for k in ("name", "enabled", "persisted", "decision", "channel", "saved_digest")
                       if k in result}))
            return report
    else:
        expect(action in ("update", "remoteUpdate") and request and payload.keys() == {"name", "enabled", "revision", "confirmed"}
               and isinstance(payload["name"], str) and 0 < len(payload["name"]) <= 512
               and type(payload["enabled"]) is bool and isinstance(payload["revision"], str)
               and re.fullmatch("[a-f0-9]{64}", payload["revision"]), "INVALID")
        expect(payload["confirmed"] is True, "REJECTED")
    try:
        settings = _settings()
        if not write:
            return _list(settings, *session)[0]
        expect(not getattr(gateway, "_policy_pending", False), "BUSY")
        gateway._policy_pending = True
        try:
            return await _update(gateway, actor, settings, payload, request, remote=action == "remoteUpdate")
        finally:
            gateway._policy_pending = False
    except WorkError:
        raise
    except (ValueError, FileExistsError) as exc:
        if str(exc) == "tool_policy_readback_unverified":
            raise WorkError("UNKNOWN") from None
        raise WorkError("CONFLICT") from None
    except (OSError, RuntimeError):
        raise WorkError("UNKNOWN" if write else "OFFLINE") from None
