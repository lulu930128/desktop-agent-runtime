"""Authenticated work commands. The existing Workspace remains the only scheduler."""
from uuid import UUID

from kuro_launcher.agent_work_contract import check

from .records import expect, WorkError


# New native-only commands must never become Web operations implicitly.
READS = {"life","lifePreview", "overview", "profile", "receipt", "detail", "highlight"}
WRITES = {"lifeSave","lifeControl","lifePlan","lifeExport", "create", "cancel", "pause", "resume", "seen", "readAloud", "pauseAgent", "restartAgent", "restore"}


def _options(gateway):
    desktop = gateway.desktop
    live = {row["id"]: row for row in gateway.roles()["roles"]}
    actors = []
    for key, config in desktop.workspace.configurations().items():
        role = live.get(key, {})
        actors.append(dict(id=key, name=role.get("name") or config.character_config.character_name or key,
                           status=role.get("status", "offline"), paused=key in desktop.paused))
    return dict(actors=actors, paused=sorted(desktop.paused), modes=["research", "discuss", "group", "explore"],
                sources=["auto", "arxiv", "openalex", "crossref"],
                reasoning=["auto", "none", "minimal", "low", "medium", "high", "xhigh", "max", "on", "off"])


def _command(actor, action, payload, request, write):
    expect(action in (WRITES if write else READS), "INVALID")
    expect(not {"actor", "action"}.intersection(payload), "INVALID")
    body = dict(payload, action=action)
    if action.startswith("life") or action in ("overview", "profile", "pauseAgent", "restartAgent", "restore"):
        body["actor"] = actor
    try:
        if write:
            expect("operation" not in payload, "INVALID")
            body["operation"] = UUID(request).hex
        elif action == "receipt":
            operation = payload.get("operation")
            expect(isinstance(operation, str), "INVALID")
            value = UUID(operation)
            expect(operation in (value.hex, str(value)), "INVALID")
            body["operation"] = value.hex
        expect(check(body) == write, "INVALID")
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise WorkError("INVALID") from None
    return body


def _scope(journal, actor, job):
    # Steps are also the owner's membership index for damaged/cancellable jobs.
    member = journal.db.execute("SELECT 1 FROM steps WHERE job=? AND actor=? LIMIT 1", (job, actor)).fetchone()
    expect(member, "REJECTED")


def _restart_owner(gateway, actor):
    desktop = gateway.desktop
    owners = [uid for uid, channels in desktop.channels.items() if actor in channels]
    if not owners and actor in desktop.peers():
        owners = list(desktop.channels)
    expect(len(owners) == 1, "OFFLINE" if not owners else "CONFLICT")
    owner = owners[0]
    uid = desktop.channels[owner].get(actor)
    expect(actor not in gateway.active and actor not in gateway.refreshing and actor not in desktop.workspace.speaking,
           "BUSY")
    expect(owner in gateway.host.client_connections, "OFFLINE")
    if uid:
        verified, context = gateway.target(actor)
        expect(verified == uid and not getattr(context, "qt_profile_switching", False)
               and gateway.host._is_client_idle_for_switch(uid)[0], "BUSY")
    return owner


async def handle(gateway, actor, action, payload, request, write):
    workspace = gateway.desktop.workspace
    known = workspace.configurations()
    expect(actor in known, "REJECTED")
    if action == "health":
        expect(not write and not payload, "INVALID")
        from .web_health import health
        return await health(gateway, actor)
    journal = workspace.journal
    expect(journal and not workspace.failure and not workspace.stopping, "OFFLINE")
    if action in ("library", "revision", "workspace"):
        expect(not write, "INVALID")
        from .web_observation import read
        return await read(journal, actor, action, payload)
    if action == "options":
        expect(not write and not payload, "INVALID")
        return _options(gateway)
    body = _command(actor, action, payload, request, write)
    if action == "highlight":
        return dict(ok=True, highlight=journal.highlight(actor))
    if action == "create":
        expect(actor in body["actors"] and set(body["actors"]) <= set(known), "REJECTED")
    for field in ("job", "parent"):
        if field in body:
            _scope(journal, actor, body[field])
    if action == "receipt":
        # The journal also contains native operations. An actorless native
        # receipt must not become an oracle for another role's private commands.
        row = gateway.store.db.execute("SELECT actor,state FROM requests WHERE id=? AND op='ai.workWrite'",
                                       (str(UUID(body["operation"])),)).fetchone()
        if row:
            expect(row["actor"] == actor, "REJECTED")
        result = journal.receipt(body["operation"])
        prior = result["receipt"]
        if prior and prior.get("job"):
            _scope(journal, actor, prior["job"])
        elif prior and prior.get("actor"):
            expect(prior["actor"] == actor, "REJECTED")
        elif prior:
            # Never use a rejected claim with a colliding UUID to authorize
            # reading a different, actorless native receipt.
            expect(row and row["state"] != "rejected", "REJECTED")
        if prior:
            result["receipt"] = dict(prior, operation=body["operation"])
        return result
    owner = _restart_owner(gateway, actor) if action == "restartAgent" else None
    try:
        result = await workspace.execute_authorized(owner, body)
    except WorkError as exc:
        code = str(exc)
        if code in {"growth_version_changed", "growth_base_changed", "work_operation_conflict",
                    "group_continued", "work_final", "work_not_paused", "handoff_not_ready"}:
            raise WorkError("CONFLICT") from None
        if code in ("model_result_unknown", "finish_receipt_first"):
            raise WorkError("UNKNOWN") from None
        raise WorkError("REJECTED") from None
    if not result.get("ok"):
        raise WorkError("UNKNOWN")
    if write:
        result = dict(result, operation=body["operation"])
    return result
