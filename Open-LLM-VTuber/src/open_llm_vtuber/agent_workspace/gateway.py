"""Only the authenticated loopback route and native Qt dispatch enter here."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from copy import deepcopy
import re
from uuid import uuid4, UUID

from loguru import logger

from .. import chat_history_manager as history_owner
from . import controls
from .projects import Projects
from .receipts import Receipts, digest, token_at
from .records import expect, WorkError
from .store import pack
from .turns import Turns, check_history, history_view, timeline

FAMILIES = ("work", "archive", "memory", "toolPolicy", "calendar", "speech", "media")
FAMILY_OPS = {f"ai.{family}{verb}": family for family in FAMILIES for verb in ("Read", "Write")}
WRITES = {"ai.projectUpdate", "ai.settingsUpdate", "ai.deviceAck", "ai.toolRefresh", "ai.send", "ai.stop"}
WRITES.update(f"ai.{family}Write" for family in FAMILIES)


def family_module(family):
    """Only the selected owner is required to be installed."""
    try:
        if family == "work":
            from . import web_work as module
        elif family == "archive":
            from . import web_archive as module
        elif family == "memory":
            from . import web_memory as module
        elif family == "toolPolicy":
            from . import web_toolpolicy as module
        elif family == "calendar":
            from . import web_calendar as module
        elif family == "speech":
            from . import web_speech as module
        elif family == "media":
            from . import web_media as module
        else:
            raise WorkError("INVALID")
    except ImportError:
        raise WorkError("OFFLINE") from None
    return module


class Gateway(Turns, controls.Controls):
    def __init__(self, desktop, path, projects, token_path):
        self.desktop = desktop
        self.host = desktop.host
        self.projects = Projects(projects)
        # The existing launcher keeps history-projects.sqlite3 under local_state
        # even if the user configured a separate directory for project files.
        directory = Path(path).parent
        self.archive_root = (directory.parent.parent if directory.parts[-2:] == ("local_state", "agent-work")
                             else self.projects.root.parent)
        self.token = token_at(token_path)
        self.store = Receipts(path)
        self.active = {}
        self.turn_listeners = {}
        self.refreshing = set()
        self.detached = set()
        self.task_versions = {}
        if self.store.db.execute("SELECT 1 FROM erasures").fetchone():
            from .web_archive import resume_links
            resume_links(self)

    @classmethod
    def open(cls, desktop, journal):
        return cls(desktop, journal.path.with_suffix(".workspace.sqlite3"),
                   Path(os.environ["KURO_PROJECTS_DIR"]), Path(os.environ["LOCALAPPDATA"]) / "Kuro/workspace.token")

    async def close(self):
        pending = [t for t, _, _ in self.active.values()]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, *self.detached, return_exceptions=True)
        from .voice import shutdown
        await shutdown(self.desktop)
        self.store.db.close()

    def target(self, actor):
        found = [(uid, ctx) for uid, ctx in self.host.client_contexts.items()
                 if self.host.client_roles.get(uid) == "qt-primary" and ctx.character_config.conf_uid == actor
                 and self.desktop.channels.get(self.desktop.parents.get(uid, uid), {}).get(actor) == uid]
        expect(len(found) == 1, "OFFLINE" if not found else "CONFLICT")
        return found[0]

    def roles(self):
        roles = []
        for row in self.desktop.status():
            actor = row["agent_id"]
            ctx = self.host.client_contexts.get(row.get("client_uid"))
            running = self.active.get(actor)
            roles.append(dict(id=actor, name=row.get("name") or actor, model=row.get("model"),
                              busy=bool(row.get("busy") or running), status=row["status"],
                              history=getattr(ctx, "history_uid", "") or "",
                              request=running[1]["id"] if running else None, paused=bool(row.get("paused")),
                              voice=row.get("voice"), live2d=row.get("live2d"), provider=row.get("provider"),
                              persona=row.get("persona"), policy=row.get("policy_revision")))
        return dict(roles=roles, qt=bool(self.desktop.channels), active=None)

    def project(self, actor, history, args):
        key = args.get("project", "")
        if history:
            check_history(actor, history)
            key = self.store.bindings(actor).get(history, "")
            expect(args.get("project", key) == key, "CONFLICT")
        return self.projects.read(key) if key else None

    def folders(self, actors):
        from kuro_launcher.history_projects import history_projects
        result = []
        for actor in actors:
            data = history_projects(self.archive_root, actor, {"action": "list"})
            for folder in data["folders"]:
                histories = [h for h, key in data["assignments"].items() if key == folder["id"]]
                result.append(dict(folder, actor=actor, revision=data["revision"], histories=histories))
        return result

    def upgrade(self, actor, args):
        expect(args.keys() <= {"action", "actor", "folderId", "revision", "patch"}
               and isinstance(args.get("folderId"), str) and re.fullmatch("[0-9a-f]{32}", args["folderId"])
               and type(args.get("revision")) is int and args["revision"] >= 0, "INVALID")
        expect(actor in self.desktop.workspace.configurations(), "REJECTED")
        uid, context = self.target(actor)
        expect(self.host._is_client_idle_for_switch(uid)[0] and not getattr(context, "qt_profile_switching", False),
               "BUSY")
        folder = next((f for f in self.folders([actor]) if f["id"] == args["folderId"]), None)
        expect(folder and args["revision"] == folder["revision"], "CONFLICT")
        histories = folder["histories"]
        expect(histories, "CONFLICT")
        patch = args.get("patch", {})
        expect(patch.get("actor", actor) == actor and patch.get("name", folder["name"]) == folder["name"], "INVALID")
        expect(actor not in self.active and actor not in self.refreshing, "BUSY")
        db = self.store.db
        project = None
        try:
            # Take the binding lease before publishing a definition. Qt owns
            # the separate classification DB, so recheck its revision as well.
            with db:
                db.execute("BEGIN IMMEDIATE")
                bindings = self.store.bindings(actor)
                for history in histories:
                    check_history(actor, history)
                    expect(not bindings.get(history), "CONFLICT")
                existing = set(self.projects.definitions())
                project = self.projects.write("", {**patch, "name": folder["name"], "actor": actor}, None)
                expect(folder in self.folders([actor]), "CONFLICT")
                for history in histories:
                    self.store.bind(actor, history, project["id"])
        except Exception:
            if project is None:
                raise
            # The owner has rolled back, or the commit outcome is uncertain.
            # Reacquire the lease and retire only this unchanged, unused ID.
            key = project["id"]
            try:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    expect(key not in existing and project["revision"] == 1
                           and not self.store.bound(key) and self.projects.read(key) == project, "UNKNOWN")
                    self.project_update(actor, "", dict(action="delete", project=key, revision=project["revision"]))
            except Exception:
                logger.warning("Workspace upgrade needs reconciliation for project {}", key)
                raise WorkError("UNKNOWN") from None
            raise WorkError("CONFLICT") from None
        return dict(project=project, histories=histories)

    def project_update(self, actor, history, args):
        action, key = args["action"], args.get("project", "")
        patch = args.get("patch", {})
        expect(isinstance(patch, dict), "INVALID")
        if action == "upgrade":
            return self.upgrade(actor, args)
        if patch.get("actor"):
            expect(isinstance(patch["actor"], str) and patch["actor"] in self.desktop.workspace.configurations(),
                   "REJECTED")
        if action == "bind":
            self.target(actor)
            check_history(actor, history)
            expect("project" in args, "INVALID")
            expect(actor not in self.active or self.active[actor][1]["history"] != history, "BUSY")
            project = self.projects.read(key) if key else None
            self.store.bind(actor, history, key)
            return dict(project=project, history=history)
        expect(action in ("create", "update", "delete") and (action == "create") == (not key), "INVALID")
        if action == "delete":
            for binding in self.store.bound(key):
                try:
                    check_history(*binding)
                except WorkError:
                    continue
                raise WorkError("PROJECT_IN_USE")
            expect(not any(getattr(ctx.character_config, "active_project_id", "") == key
                           for ctx in self.host.client_contexts.values()), "PROJECT_IN_USE")
        item = self.projects.write(key, patch, args.get("revision"), delete=action == "delete")
        return dict(project=item)

    async def history(self, actor, args):
        category = args.get("category", "normal")
        expect(category in (*history_owner.HISTORY_CATEGORIES, "all"), "INVALID")
        bindings = self.store.bindings(actor)
        try:
            rows = await asyncio.to_thread(
                history_owner.history_summaries, actor, category=category, query=args.get("q", ""),
                include=lambda key: "project" not in args or args["project"] == bindings.get(key, ""))
        except history_owner.HistoryChanged:
            raise WorkError("CONFLICT") from None
        expect(bindings == self.store.bindings(actor), "CONFLICT")
        latest = self.store.latest(actor)
        items = []
        for row in rows:
            key = row["uid"]
            project = bindings.get(key, "")
            last = latest.get(key, {})
            items.append(dict(id=key, category=row["category"], title=row["title"], at=row["timestamp"], project=project,
                              request=last.get("request"), state=last.get("state")))
        return dict(histories=items)

    async def conversation(self, actor, history, args=None):
        args = args or {}
        paged = bool({"page", "revision", "before"}.intersection(args))
        options = dict(size=None)
        project = self.store.binding(actor, history)
        running = self.active.get(actor)
        live = deepcopy(running[1]) if running and running[1]["history"] == history else None
        if paged:
            size, previous, before = args.get("page", 60), args.get("revision", ""), args.get("before")
            expect(type(size) is int and 1 <= size <= 120 and isinstance(previous, str) and len(previous) <= 256
                   and (before is None or (type(before) is int and before > 0 and previous)), "INVALID")
            latest = self.store.latest(actor, history)
            options.update(size=size, previous=previous, before=before,
                           receipts=digest([project, latest, live]))
        view = await asyncio.to_thread(history_view, actor, history, **options)
        expect(self.store.binding(actor, history) == project, "CONFLICT")
        rows = view["timeline"]
        result = dict(actor=actor, history=history, project=project, receipts=[], timeline=rows)
        if paged:
            result.update(view)
            if view["mode"] == "unchanged":
                return result
            receipts = self.store.turns(actor, history, turn_ids=[row["turn"] for row in rows],
                                        latest=latest.get("id"))
        else:
            receipts = self.store.turns(actor, history)
        from kuro_launcher.tool_policy_settings import tool_action
        for receipt in receipts:
            if live and receipt.get("request") == live["request"]:
                receipt.update(live)
            for tool in receipt.get("tools", []):
                tool.setdefault("label", tool_action(tool["name"]))
        turns = {r["turn"]: r for r in receipts}
        # Keep request identities even outside the recent receipt window.
        metadata = ({key: (r["request"], r.get("tools", [])) for key, r in turns.items()} if paged
                    else self.store.turn_metadata(actor, history))
        for row in rows:
            entry = metadata.get(row["turn"])
            if entry:
                row["request"] = entry[0]
                if row["role"] == "ai" and row["turn"] not in turns:
                    row["tools"] = [dict(t, label=t.get("label") or tool_action(t["name"])) for t in entry[1]]
            record = turns.get(row["turn"])
            if record and row["role"] == "ai" and (not live or record["request"] != live["request"]):
                record["text"] = row["content"]
        result["receipts"] = receipts
        return result

    async def receipt(self, actor, request):
        running = self.active.get(actor)
        if running and running[1]["id"] == request:
            return dict(running[1])
        result = self.store.receipt(actor, request)
        answer = (await asyncio.to_thread(history_view, actor, result["history"], turn=result["turn"]))["answer"]
        result["text"] = answer["content"] if answer else ""
        return result

    def notify_task(self, key):
        from .voice import notify
        journal = self.desktop.workspace.journal
        job = journal.job(key)
        if not job["actors"] or job["mode"] == "explore":
            return
        latest = journal.db.execute("SELECT MAX(rowid) FROM events WHERE job=?", (key,)).fetchone()[0]
        version = latest or job["updated"]
        status = job["state"]
        previous = self.task_versions.get(key)
        if previous and previous[0] == version and previous[1] == job["unread"]:
            return
        self.task_versions[key] = (version, job["unread"])
        if status == "queued" and previous:
            status = "resumed"
        notify(self.desktop, actor=job["actors"][0], task=key, history="",
               version=version, status=status, source="proactive",
               read=job["state"] == "completed" and not job["unread"])

    async def voice(self, actor, history, args, local):
        from .voice import validate_call, voice_call
        try:
            action = validate_call(args, local=local, owner=True)
            if action == "settings" and ("urgent_tasks" in args or "watched_tasks" in args):
                try:
                    from .web_speech import validate_task_settings
                except ImportError:
                    raise WorkError("OFFLINE") from None
                validate_task_settings(self, args)
        except ValueError as exc:
            raise WorkError(str(exc) if re.fullmatch("[A-Z_]+", str(exc)) else "INVALID") from None
        message = None
        if action in ("pin", "play", "focus") and history:
            project = self.project(actor, history, args)
            args = dict(args, project=project["id"] if project else "")
        if action == "policy":
            self.project(actor, history, args)
        if action == "play":
            rows = await asyncio.to_thread(timeline, actor, history)
            message = next((m["content"] for m in rows if m["message_id"] == args["message_id"]
                            and m["role"] == "ai" and (m["completion"] == "complete" or (local and m["completion"] != "interrupted"))), None)
            expect(message, "UNKNOWN")
        try:
            if action == "read":
                expect(args.keys() <= {"action", "task", "version", "device", "actor"}
                       and isinstance(args.get("task"), str) and type(args.get("version")) is int, "INVALID")
            if action == "read" and args["task"] in self.task_versions:
                key = args["task"]
                version, unread = self.task_versions[key]
                journal = self.desktop.workspace.journal
                latest = journal.db.execute("SELECT MAX(rowid) FROM events WHERE job=?", (key,)).fetchone()[0]
                expect(args["version"] == version == latest, "CONFLICT")
                expect(not actor or actor in journal.job(key)["actors"], "CONFLICT")
                # Validate the notification owner's exact version before persisting seen.
                result = await voice_call(self.desktop, args, local=local, owner=True)
                if unread:
                    journal.execute(dict(action="seen", job=key, operation=uuid4().hex),
                                    set(self.desktop.workspace.configurations()), {})
                    self.desktop.workspace.touch(key)
                return result
            return await voice_call(self.desktop, args, local=local, owner=True, message=message)
        except ValueError as exc:
            raise WorkError(str(exc) if re.fullmatch("[A-Z_]+", str(exc)) else "INVALID") from None

    async def call(self, payload, *, local=False, native=None):
        expect(isinstance(payload, dict) and payload.keys() <= {"op", "args", "id"}, "INVALID")
        op, args, request = payload["op"], payload["args"], payload.get("id")
        expect(isinstance(op, str), "INVALID")
        expect(isinstance(args, dict) and not {"local", "source", "owner", "target"}.intersection(args), "INVALID")
        expect(all(isinstance(args.get(k, ""), str) for k in ("actor", "history", "project", "q", "request")), "INVALID")
        actor, history = args.get("actor", ""), args.get("history", "")
        write = op in WRITES or (op == "ai.voice" and args.get("action", "status") not in ("status", "lookup"))
        # Local telemetry is a replaceable preference, not an operation journal.
        if local and op == "ai.deviceAck" and args.get("request") == "":
            write = False
        if op in FAMILY_OPS:
            expect(args.keys() == {"actor", "action", "payload"} and actor
                   and isinstance(args["action"], str) and args["action"].strip()
                   and isinstance(args["payload"], dict) and (write or "id" not in payload), "INVALID")
        if op == "ai.toolPolicyWrite" and args["action"] == "remoteUpdate":
            expect(not local and native is None, "REJECTED")
        if op == "ai.send" and not local:
            expect(native is None and args.keys() <= {"actor", "history", "project", "message", "media", "turn", "settingsVersion", "renderer"}, "INVALID")
            expect(args.get("renderer", "web-v1") == "web-v1", "INVALID")
        if write:
            expect(isinstance(request, str) and re.fullmatch(r"[0-9a-f-]{36}", request)
                   and request == str(UUID(request)), "INVALID")
            signature = digest([local, op, args, {k: v for k, v in (native or {}).items()
                               if k in ("type", "images", "files", "reasoning_effort")}])
            replay = self.store.replay(request, signature)
            if replay is not None:
                if op in ("ai.send", "ai.stop"):
                    return await self.receipt(actor, request if op == "ai.send" else args["request"])
                return replay
            if not self.store.erasing(request):
                self.store.claim(request, signature, op, actor, history, action=args.get("action"))
        try:
            result = await self.dispatch(op, args, actor, history, request, local, native)
        except WorkError as exc:
            if write and self.store.erasing(request):
                self.store.save(request, None, "unknown")
            elif op == "ai.toolPolicyWrite" and str(exc) == "UNKNOWN":
                # A readback can fail after publication. Never turn this into a
                # definitive rejection or repeat the same writer on replay.
                self.store.save(request, None, "unknown")
            elif write:
                self.store.save(request, dict(error=str(exc)), "rejected")
            raise
        except BaseException:
            if write:
                self.store.save(request, None, "unknown")
            raise
        if op in ("ai.settingsUpdate", "ai.projectUpdate") and hasattr(self.desktop, "_desktop_voice"):
            self.desktop._desktop_voice.invalidate()
        if write and op != "ai.send":
            self.store.save(request, dict(result, text="") if op == "ai.stop" else result)
        return result

    async def dispatch(self, op, args, actor, history, request, local, native):
        if op == "ai.roles":
            return self.roles()
        if op == "ai.projects":
            definitions = self.projects.definitions()
            items = [self.projects.read(key, definitions) for key in definitions]
            try:
                folders = await asyncio.to_thread(self.folders, tuple(self.desktop.workspace.configurations()))
            except Exception:
                return dict(projects=items, folders=[], folderError="FOLDERS_UNAVAILABLE")
            return dict(projects=items, folders=folders)
        if op == "ai.projectUpdate":
            return self.project_update(actor, history, args)
        if actor:
            expect(actor in self.desktop.workspace.configurations(), "REJECTED")
        if op in FAMILY_OPS:
            module = family_module(FAMILY_OPS[op])
            result = await module.handle(self, actor, args["action"], args["payload"], request, op in WRITES)
            expect(isinstance(result, dict), "UNKNOWN")
            return result
        if op == "ai.tasks":
            result = await controls.tasks(self.desktop.workspace.journal, self.store, actor, args.get("job"))
            if result.get("detail", {}).get("request"):
                result["detail"] = await self.receipt(result["detail"]["actor"], args["job"])
            return result
        if op == "ai.voice":
            return await self.voice(actor, history, args, local)
        expect(actor, "INVALID")
        if op == "ai.receipt":
            if local and history:
                # Qt polls an exact pending request, not the whole transcript.
                # A terminal receipt triggers the normal revision read in the view.
                running = self.active.get(actor)
                item = (running[1] if running and running[1]["id"] == args["request"]
                        else self.store.receipt(actor, args["request"]))
                expect(item["history"] == history, "UNKNOWN")
                progress = {k: item[k] for k in ("actor", "history", "request", "state", "progress",
                                                "source", "error", "updated") if k in item}
                if item.get("source") == "web" and item["state"] == "pending":
                    progress["text"] = item.get("text", "")
                return progress
            return await self.receipt(actor, args["request"])
        if op == "ai.stop":
            running = self.active.get(actor)
            if running and running[1]["id"] == args["request"]:
                running[0].cancel()
                await asyncio.gather(running[0], return_exceptions=True)
            return await self.receipt(actor, args["request"])
        if op == "ai.get":
            return await self.conversation(actor, history, args)
        if op == "ai.history":
            return await self.history(actor, args)
        if op == "ai.send":
            from . import turn_models
            if "origin" in args:
                expect(local and not history and args["origin"] == "acceptance", "INVALID")
            expect(not local or not {"turn", "settingsVersion"}.intersection(args), "INVALID")
            uid, context = self.target(actor)
            catalog = await turn_models.choices(actor, context, probe="turn" in args, local_source=local)
            expect(self.target(actor)[1] is context, "CONFLICT")
            # Validate before consuming attachment IDs or creating a history.
            project = self.project(actor, history, args)
            config = self.settings(actor, history, project, context, catalog)
            turn_models.validate(args, config, catalog)
            if "media" in args:
                ids = args["media"]
                expect(not local and native is None and isinstance(ids, list) and 1 <= len(ids) <= 6
                       and all(isinstance(item, str) and item for item in ids) and len(set(ids)) == len(ids)
                       and isinstance(args.get("message"), str) and len(args["message"]) <= 131072, "INVALID")
                uid, context = self.target(actor)
                expect(self.host._is_client_idle_for_switch(uid)[0] and not getattr(context, "qt_profile_switching", False)
                       and actor not in self.active and actor not in self.refreshing, "BUSY")
                expect(actor not in self.desktop.paused, "PAUSED")
                self.project(actor, history, args)
                web_media = family_module("media")
                native = await web_media.resolve(self, actor, args["media"], request)
                expect(isinstance(native, dict) and native.keys() <= {"images", "files"}
                       and (native.get("images") or native.get("files")), "INVALID")
            if local and actor in self.active:
                from .voice import before_question
                await before_question(self.desktop, actor, self.active[actor][1]["id"])
                if native:
                    uid, ctx = self.target(actor)
                    expect(uid == native["client_uid"] and ctx.history_uid == history
                           and ctx.qt_history_context_id == native["context_id"], "STALE")
            expect(self.target(actor)[1] is context, "CONFLICT")
            return self.start(actor, history, args, request, local, native, catalog=catalog)
        uid, context = self.target(actor)
        if op == "ai.deviceAck":
            expect(local, "DENIED")
            return self.ack(actor, args)
        if op == "ai.tools":
            if context.tool_manager and actor not in self.active and actor not in self.refreshing:
                self.refreshing.add(actor)
                try:
                    await context.tool_manager.refresh_changed()
                finally:
                    self.refreshing.discard(actor)
            from ..mcpp import tool_usage
            return tool_usage.project(controls.tools(context), actor)
        if op == "ai.toolRefresh":
            expect(actor not in self.refreshing and actor not in self.active and
                   self.host._is_client_idle_for_switch(uid)[0], "BUSY")
            self.refreshing.add(actor)
            try:
                result = await controls.refresh(context, args["server"], args.get("reconnect", False))
                expect(self.host.client_contexts.get(uid) is context, "STALE")
                from ..mcpp import tool_usage
                return tool_usage.project(result, actor)
            finally:
                self.refreshing.discard(actor)
        project = self.project(actor, history, args)
        if op == "ai.memories":
            return await asyncio.to_thread(controls.memories, actor, history, project["id"] if project else "",
                                           args.get("q", ""))
        if op in ("ai.settings", "ai.settingsUpdate"):
            from . import turn_models
            prompt_view = args.get("view") == "prompts"
            if "view" in args:
                expect(op == "ai.settings" and not local and prompt_view, "INVALID")
            patch = args.get("patch")
            if isinstance(patch, dict) and "coreInstructions" in patch:
                expect(op == "ai.settingsUpdate" and not local, "INVALID")
            changing = (args.get("scope") != "device" and isinstance(patch, dict)
                        and bool({"model", "thinking"}.intersection(patch)))
            catalog = await turn_models.choices(actor, context, probe=op == "ai.settings" or changing,
                                               local_source=local)
            expect(self.target(actor)[1] is context, "CONFLICT")
            project = self.project(actor, history, args)
            if op == "ai.settingsUpdate":
                if args.get("scope") == "selection":
                    expect(not local and catalog["managed"] and "settingsVersion" in args
                           and changing and set(patch) == {"model", "thinking"}
                           and ((patch["model"] is None and patch["thinking"] is None)
                                or (isinstance(patch["model"], str) and patch["model"]
                                    and isinstance(patch["thinking"], str) and patch["thinking"])), "INVALID")
                if "settingsVersion" in args:
                    current = self.settings(actor, history, project, context, catalog)
                    expect(args["settingsVersion"] == current["version"], "CONFLICT")
                if changing and patch.get("model"):
                    expect(not catalog["fixed"] or patch["model"] == catalog["current"], "MODEL_UNAVAILABLE")
                    turn_models.check_model(catalog, patch["model"], patch.get("thinking") or None)
                project = await self.update(actor, history, project, args, request)
            return dict(self.settings(actor, history, project, context, catalog, include_core=prompt_view),
                        capabilities=catalog, renderer="web-v1")
        raise WorkError("INVALID")

    async def qt(self, uid, data):
        context = self.host.client_contexts[uid]
        args = dict(actor=context.character_config.conf_uid, message=data.get("text", ""),
                    history=context.history_uid or "")
        if "project_id" in data:
            args["project"] = data["project_id"]
        if data["type"] == "mic-audio-end":
            import numpy as np
            data = dict(data, audio=self.host.received_data_buffers[uid])
            self.host.received_data_buffers[uid] = np.array([])
        try:
            result = await self.call(dict(op="ai.send", id=data.get("request_id") or str(uuid4()), args=args),
                                     local=True, native=data)
            if result["state"] != "pending":
                await self.changed(result)
        except Exception as exc:
            code = str(exc) if isinstance(exc, WorkError) else "UNKNOWN"
            await self.host.client_connections[uid].send_text(pack(dict(type="error", message=code)))
