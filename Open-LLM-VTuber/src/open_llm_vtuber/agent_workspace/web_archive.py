"""History is deleted only by the transcript owner. Folders remain Qt-owned."""
import asyncio
import json
from pathlib import Path
from .. import history_lifecycle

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


def resume_links(gateway):
    """Only finish committed erasures. Never replay the transcript writer at boot."""
    for row in gateway.store.db.execute("SELECT * FROM erasures").fetchall():
        try:
            _delete(gateway, row["actor"], dict(history=row["history"], project=row["project"],
                    confirmed=True), row["id"], recover=True)
        except Exception:
            # Keep the intent and block stale readback until the owner can retry.
            from loguru import logger
            logger.warning("History cleanup pending reconciliation")


def _delete(gateway, actor, payload, request, *, recover=False):
    expect(payload.keys() == {"history", "project", "confirmed"} and payload["confirmed"] is True
           and isinstance(payload["project"], str), "INVALID")
    history, project = payload["history"], payload["project"]
    if not recover:
        context = _idle(gateway, actor)
        expect(context.history_uid != history, "BUSY")
    store = gateway.store
    db = store.db
    intent = store.erasing(request)
    fresh = intent is None
    if not intent:
        check_history(actor, history)
    path = Path(chat_history_manager._get_safe_history_path(actor, history))
    if not path.parent.is_dir():
        raise WorkError("HISTORY_UNAVAILABLE")
    with history_lifecycle.locked(path):
        if recover and path.exists():
            return
        if not intent:
            check_history(actor, history)
            source = pack(history_lifecycle._signature(path))
    folders = _folders(gateway, actor, {"action": "list"})
    if not intent:
        expect(store.bindings(actor).get(history, "") == project, "CONFLICT")
        expect(not db.execute("""SELECT 1 FROM requests WHERE actor=? AND op IN ('ai.send','ai.stop')
               AND state IN ('unknown','pending') AND (history=? OR json_extract(result,'$.history')=?)""",
               (actor,history,history)).fetchone(), "BUSY")
        db.execute("INSERT INTO erasures VALUES(?,?,?,?,?,'prepared')",
                   (request, actor, history, project, source))
        intent = store.erasing(request)
    expect((intent["actor"], intent["history"], intent["project"]) == (actor, history, project), "CONFLICT")
    if intent["phase"] == "prepared":
        expect(store.bindings(actor).get(history, "") == project, "CONFLICT")
        if path.exists():
            try:
                deleted = chat_history_manager.delete_history(
                    actor, history, expected_source=json.loads(intent["source"]))
            except chat_history_manager.HistoryChanged:
                # Only a fresh preparation proves that this request never
                # crossed the commit point. Keep uncertain retries fenced.
                if fresh:
                    db.execute("DELETE FROM erasures WHERE id=? AND phase='prepared' AND source=?",
                               (request, intent["source"]))
                raise WorkError("CONFLICT") from None
            if not deleted:
                with history_lifecycle.locked(path):
                    if fresh and path.is_file() and pack(history_lifecycle._signature(path)) == intent["source"]:
                        db.execute("DELETE FROM erasures WHERE id=? AND phase='prepared'", (request,))
                raise WorkError("UNKNOWN")
        with history_lifecycle.locked(path):
            expect(not path.exists() and not path.with_suffix(".events.jsonl").exists(), "CONFLICT")
        chat_history_manager.reconcile_deleted(actor, path)
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM bindings WHERE actor=? AND history=?", (actor, history))
            db.execute("DELETE FROM preferences WHERE key=?", (pack(gateway.keys(actor, history)["conversation"]),))
            db.execute("""UPDATE requests SET result=NULL,state='deleted' WHERE actor=? AND
                       op IN ('ai.send','ai.stop') AND state IN ('done','cancelled','failed','finished','rejected')
                       AND (history=? OR json_extract(result,'$.history')=?) AND id<>?""",
                       (actor, history, history, request))
            db.execute("UPDATE erasures SET phase='folders' WHERE id=?", (request,))
    expect(not path.exists(), "CONFLICT")
    result = dict(ok=True, actor=actor, history=history, deleted=True, project=project)
    if history in folders["assignments"]:
        try:
            _folders(gateway, actor, dict(action="move", revision=folders["revision"], historyUid=history, folderId=""))
        except Exception:
            wake = getattr(gateway.desktop.workspace, "wake", None)
            if wake and not recover:
                wake.set()
            return dict(result, folderError="FOLDER_CLEANUP_UNCONFIRMED")
    with db:
        db.execute("BEGIN IMMEDIATE")
        store.save(request, result)
        db.execute("DELETE FROM erasures WHERE id=?", (request,))
    return result


async def handle(gateway, actor, action, payload, request, write):
    expect(actor in gateway.desktop.workspace.configurations(), "REJECTED")
    if action == "classifyReceipt":
        expect(not write and payload.keys() == {"request"}, "INVALID")
        return gateway.store.classification_receipt(actor, payload["request"])
    if action == "classifyHistory":
        expect(write and payload.keys() == {"history", "from", "to", "confirmed"}
               and payload["confirmed"] is True, "INVALID")
        history, previous, category = payload["history"], payload["from"], payload["to"]
        expect(previous in chat_history_manager.HISTORY_CATEGORIES
               and category in chat_history_manager.HISTORY_CATEGORIES and previous != category, "INVALID")
        _idle(gateway, actor)
        check_history(actor, history)
        try:
            chat_history_manager.classify_history(actor, history, previous, category)
        except chat_history_manager.HistoryChanged:
            raise WorkError("CONFLICT") from None
        except FileNotFoundError:
            raise WorkError("HISTORY_UNAVAILABLE") from None
        await gateway.changed(dict(actor=actor, history=history, request=request, state="classified"))
        return dict(ok=True, actor=actor, history=history, category=category, previous=previous,
                    project=gateway.store.binding(actor, history))
    if action == "deleteHistory":
        expect(write, "INVALID")
        result = _delete(gateway, actor, payload, request)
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
