"""History is deleted only by the transcript owner. Folders remain Qt-owned."""
import asyncio

from kuro_launcher.history_projects import history_projects
from kuro_launcher.qt_web_protocol import Rejected, validate

from .. import chat_history_manager
from .records import WorkError, expect
from .store import pack
from .turns import check_history


def _idle(gateway, actor):
    uid, context = gateway.target(actor)
    expect(actor not in gateway.active and actor not in gateway.refreshing
           and not getattr(context, "qt_profile_switching", False)
           and gateway.host._is_client_idle_for_switch(uid)[0], "BUSY")
    return context


def _folders(gateway, actor, command):
    try:
        return history_projects(gateway.archive_root, actor, command)
    except Rejected as exc:
        if str(exc) in {"project_changed", "project_duplicate"}:
            raise WorkError("CONFLICT") from None
        raise WorkError("INVALID") from None


def _delete(gateway, actor, payload):
    expect(payload.keys() == {"history", "project", "confirmed"} and payload["confirmed"] is True
           and isinstance(payload["project"], str), "INVALID")
    history = payload["history"]
    context = _idle(gateway, actor)
    check_history(actor, history)
    # Qt only accepts history-deleted replies to its own fenced requests.
    # Never leave it selecting an erased history or silently change its view.
    expect(context.history_uid != history, "BUSY")
    folders = _folders(gateway, actor, {"action": "list"})
    # Stage bookkeeping first. If SQLite is unavailable or the transcript
    # owner refuses, leave bindings and replay records intact.
    db = gateway.store.db
    with db:
        db.execute("BEGIN IMMEDIATE")
        expect(gateway.store.bindings(actor).get(history, "") == payload["project"], "CONFLICT")
        db.execute("DELETE FROM bindings WHERE actor=? AND history=?", (actor, history))
        db.execute("DELETE FROM preferences WHERE key=?", (pack(gateway.keys(actor, history)["conversation"]),))
        # Keep UUIDs and digests as tombstones. A redelivered send cannot
        # recreate the erased conversation or run its tools a second time.
        db.execute("UPDATE requests SET result=NULL,state='deleted' WHERE actor=? AND history=? AND op='ai.send'",
                   (actor, history))
        expect(chat_history_manager.delete_history(actor, history), "UNKNOWN")
    result = dict(ok=True, actor=actor, history=history, deleted=True)
    if history in folders["assignments"]:
        try:
            _folders(gateway, actor, dict(action="move", revision=folders["revision"], historyUid=history, folderId=""))
        except Exception:
            # The transcript owner has committed. A concurrent Qt edit must
            # not turn a successful delete into another destructive attempt.
            result["folderError"] = "FOLDER_CLEANUP_UNCONFIRMED"
    return result


async def handle(gateway, actor, action, payload, request, write):
    expect(actor in gateway.desktop.workspace.configurations(), "REJECTED")
    if action == "deleteHistory":
        expect(write, "INVALID")
        result = _delete(gateway, actor, payload)
        await gateway.changed(dict(actor=actor, history=result["history"], request=request, state="deleted"))
        return result
    expect("action" not in payload, "INVALID")
    command = dict(payload, action=action)
    try:
        changes = validate("historyProjects", command)
    except Rejected:
        raise WorkError("INVALID") from None
    expect(changes == write, "INVALID")
    if action == "move":
        _idle(gateway, actor)
        check_history(actor, payload["historyUid"])
        # Classification never changes the engineering prompt binding.
        return _folders(gateway, actor, command)
    return await asyncio.to_thread(_folders, gateway, actor, command)
