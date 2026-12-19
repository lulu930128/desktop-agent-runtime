"""Private workspace management over the same History and memory owners as Qt."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import re
from uuid import uuid4

from .. import character_memory_manager as memory
from .. import chat_history_manager, memory_formation, memory_maintenance
from ..character_memory_lifecycle import entry_status, review_digest
from ..character_memory_migration import file_digest
from ..character_memory_repository import CharacterMemoryRepository, memory_namespaces, scope_visible
from ..mcpp.privacy import safe_text
from .receipts import digest, now
from .records import WorkError, expect
from .web_relationships import known_time, provenance, timeline

_READ = {"list": set(), "maintenance": set(), "source": {"entry", "revision"}, "timeline": set()}
_WRITE = {
    "add": {"scope", "content"}, "revise": {"entry", "content"}, "status": {"entry", "status"},
    "delete": {"entry"}, "review": {"entries", "status"}, "formation": {"scope", "categories"},
    "compact": set(), "backup": set(), "restore": {"backup"}, "reprocess": {"history"},
}


def _text(value, limit=300):
    return isinstance(value, str) and 0 < len(value) <= limit and value.strip() and "\0" not in value


def _validate(action, body, request, write):
    actions = _WRITE if write else _READ
    expect(isinstance(action, str) and action in actions and isinstance(body, dict), "INVALID")
    required = actions[action] | ({"revision", "confirmed"} if write else set())
    optional = {"project", "history"} | ({"q"} if action == "list" else set())
    if action == "timeline":
        optional.update(("offset", "knownAt", "checkStates", "stateOffset", "stateAt"))
        expect(type(body.get("checkStates", False)) is bool, "INVALID")
        if "stateAt" in body or "stateOffset" in body:
            expect(body.get("checkStates") and "stateAt" in body and "stateOffset" in body, "INVALID")
            expect(type(body["stateOffset"]) is int and 0 <= body["stateOffset"] <= 2**53 - 1, "INVALID")
        offset = body.get("offset", 0)
        expect(type(offset) is int and 0 <= offset <= 2**53 - 1, "INVALID")
    expect(required <= body.keys() <= required | optional, "INVALID")
    if write:
        expect(request and body["confirmed"] is True, "REJECTED")
    for key in ("project", "history", "entry", "backup", "scope", "status", "content", "revision"):
        if key in body:
            expect(_text(body[key], 260 if key == "content" else 300), "INVALID")
    if "revision" in body:
        expect(re.fullmatch("[a-f0-9]{64}", body["revision"]), "INVALID")
    if "backup" in body:
        expect(re.fullmatch("[a-f0-9]{32}", body["backup"]), "INVALID")
    if "q" in body:
        expect(isinstance(body["q"], str) and len(body["q"]) <= 200 and "\0" not in body["q"], "INVALID")
    if "status" in body:
        expect(body["status"] in ("active", "disabled"), "INVALID")
    if "entries" in body:
        ids = body["entries"]
        expect(isinstance(ids, list) and 1 <= len(ids) <= 50 and all(_text(v) for v in ids)
               and len(set(ids)) == len(ids), "INVALID")
    if "categories" in body:
        values = body["categories"]
        expect(isinstance(values, list) and len(values) <= 3
               and all(v in ("preference", "experience", "goal") for v in values)
               and len(set(values)) == len(values), "INVALID")
    if "scope" in body:
        scope = body["scope"]
        expect(scope in ("global_user", "character") or (scope == "project" and body.get("project"))
               or (action == "add" and scope == "thread" and body.get("history")), "INVALID")


def _origin(entry):
    evidence = entry.get("evidence") or {}
    return evidence.get("character_id"), entry.get("source_history_uid"), evidence.get("turn_id")


class Snapshot:
    """Resolve IDs against canonical stores, never against an index hit or a client digest."""
    def __init__(self, actor, project, history):
        self.actor, self.project, self.history = actor, project, history
        self.repo = CharacterMemoryRepository()
        self.rule = memory_formation.read_policy(self.repo, actor, project)
        self.entries, self.digests = {}, {}
        stores = {}
        owners = {}
        for namespace in memory_namespaces(actor, project):
            store = self.repo.load(namespace)
            stores[namespace] = store.disk_digest
            for entry in store["entries"]:
                key = entry["id"]
                expect(_text(key), "CONFLICT")
                if key in owners:
                    # The compact owner can merge identical duplicates in one namespace.
                    expect(owners[key] == namespace and self.digests[key] == review_digest(entry), "CONFLICT")
                    continue
                owners[key] = namespace
                self.digests[key] = review_digest(entry)
                scope, owner = entry.get("scope_level") or "character", entry.get("scope_id")
                if scope_visible(namespace, scope, owner, project, history):
                    self.entries[key] = (entry, scope, namespace == actor)
        self.revision = digest([actor, project, history, self.rule, stores])

    def get(self, key):
        expect(key in self.entries, "CONFLICT")
        return self.entries[key][0]

    def listing(self, query):
        # Retain the original ranked, time-aware lookup. Also find inactive records by text.
        hits = memory.list_character_memories(self.actor, history_uid=self.history, project_id=self.project,
                                              query_text=query, max_entries=150) if query else []
        ranked = [row["id"] for row in hits if row["id"] in self.entries]
        remaining = sorted(self.entries, key=lambda k: self.get(k).get("updated_at") or "", reverse=True)
        ranked.extend(k for k in remaining if query.casefold() in self.get(k)["content"].casefold())
        rows = []
        as_of = datetime.now(timezone.utc)
        for key in dict.fromkeys(ranked):
            row, scope, local = self.entries[key]
            rows.append(dict(id=key, text=safe_text(row["content"]), status=entry_status(row), scope=scope,
                             actor=self.actor if local else "", project=self.project if scope == "project" else "",
                             history=self.history if scope == "thread" else "",
                             hasSource=all(_origin(row)) and _origin(row)[0] == self.actor,
                             updated=row.get("updated_at"), kind=row.get("memory_type"),
                             **provenance(row, self.entries, as_of)))
        rule = self.rule or {}
        return dict(actor=self.actor, project=self.project, history=self.history, revision=self.revision,
                    memories=rows, total=len(self.digests),
                    formation=dict(scope=rule.get("scope", "character"), categories=rule.get("categories", [])))

    def source(self, key):
        row = self.get(key)
        actor, history, turn = _origin(row)
        if not all((actor, history, turn)) or actor != self.actor:
            return None
        record = chat_history_manager.read_memory_source(Path.cwd(), actor, history, turn)
        if not record or record["project_id"] != self.project:
            return None
        if self.entries[key][1] == "thread" and record["history"] != self.history:
            return None
        return dict(history=record["history"], observed_at=record["observed_at"], text=safe_text(record["text"]))

    def apply(self, action, body):
        actor, project = self.actor, self.project
        if action == "formation":
            memory_formation.configure_policy(self.repo, actor, project, categories=body["categories"],
                                              scope=body["scope"], expected_digest=review_digest(self.rule) if self.rule else "")
            return dict(changed=self.rule != memory_formation.read_policy(self.repo, actor, project))
        if action == "add":
            scope = body["scope"]
            # The owner's upsert can reactivate a pending/disabled duplicate. Require its own review.
            matches = [row for row, level, _ in self.entries.values() if level == scope]
            expect(not memory._find_existing(matches, memory._clean_text(body["content"])), "CONFLICT")
            return dict(changed=memory.add_character_memory(actor, body["content"], scope_level=scope,
                        project_id=project, history_uid=self.history if scope == "thread" else ""))
        if action == "compact":
            changed, removed = memory.compact_character_memories(actor, expected_digests=self.digests, project_id=project)
            return dict(changed=changed, removed=removed)
        if action == "review":
            ids = body["entries"]
            expect(all(entry_status(self.get(key)) == "pending_confirmation" for key in ids), "CONFLICT")
            unresolved = []
            for key in ids:
                try:
                    applied = memory.update_character_memory_status(actor, key, body["status"], project_id=project,
                                                                   expected_digest=self.digests[key])
                except (ValueError, OSError):
                    applied = False
                if not applied:
                    unresolved.append(key)
            count = len(ids) - len(unresolved)
            return dict(changed=count > 0, applied=count, unresolved=unresolved)
        key = body["entry"]
        status = entry_status(self.get(key))
        expected = self.digests[key]
        if action == "revise":
            expect(status == "active", "CONFLICT")
            changed = memory.revise_character_memory(actor, project, key, body["content"], expected_digest=expected)
        elif action == "status":
            expect(status in ("disabled", "active") and status != body["status"], "CONFLICT")
            changed = memory.update_character_memory_status(actor, key, body["status"], expected_digest=expected,
                                                            project_id=project)
        else:
            expect(action == "delete", "INVALID")
            changed = memory.delete_character_memory(actor, key, expected_digest=expected, project_id=project)
        return dict(changed=changed)


def _archive_dir():
    base = Path(os.environ["LOCALAPPDATA"])
    path = base / "Kuro" / "memory-backups"
    expect(path.is_absolute() and path.resolve() == path, "REJECTED")
    path.mkdir(parents=True, exist_ok=True)
    return path


async def _maintenance(gateway, snapshot, action, body):
    root = Path.cwd()
    actor, project = snapshot.actor, snapshot.project
    expect(snapshot.repo.root().absolute() == root / "memories", "OFFLINE")
    if action == "reprocess":
        outcome = await asyncio.to_thread(memory_maintenance.backfill, actor, project=project,
                                          histories=[snapshot.history], apply=True)
        return dict(changed=outcome["sources"] > outcome["failed"],
                    **{k: outcome[k] for k in ("sources", "failed", "remaining", "job_id")})
    key = ("memory-backups", actor)
    if action == "maintenance":
        processing = await asyncio.to_thread(memory_maintenance.processing_status, root, actor, project)
        backups = [dict(id=k, created=row["created"], files=row["files"])
                   for k, row in gateway.store.read(key).items()]
        return dict(processing=processing, backups=sorted(backups, key=lambda x: x["created"], reverse=True))
    directory = _archive_dir()
    identity = uuid4().hex
    if action == "backup":
        workspace = getattr(gateway.desktop.workspace.journal, "path", None)
        result = await asyncio.to_thread(memory_maintenance.backup, root, directory / (identity + ".zip"),
                                         workspace=workspace)
        rows = gateway.store.read(key)
        rows[identity] = dict(created=now(), files=result["files"], sha256=result["sha256"])
        gateway.store.put(key, rows)
        return dict(changed=True, backup=identity, **result)
    record = gateway.store.read(key).get(body["backup"])
    archive = directory / (body["backup"] + ".zip")
    expect(record and archive.resolve() == archive and archive.is_file(), "CONFLICT")
    expect(await asyncio.to_thread(file_digest, archive) == record["sha256"], "CONFLICT")
    result = await asyncio.to_thread(memory_maintenance.restore, archive, directory / ("restore-" + identity))
    return dict(changed=True, copy=identity, **result)


async def handle(gateway, actor, action, payload, request, write) -> dict:
    _validate(action, payload, request, write)
    if not write:
        return await _dispatch(gateway, actor, action, payload, write)
    # Multiple actors can touch the same personal/project namespace. Serialize the
    # Web read-check-apply interval; the repository still fences external writers.
    if not hasattr(gateway, "_memory_changes"):
        gateway._memory_changes = asyncio.Lock()
    expect(not gateway._memory_changes.locked(), "BUSY")
    async with gateway._memory_changes:
        return await _dispatch(gateway, actor, action, payload, write)


async def _dispatch(gateway, actor, action, payload, write):
    uid, context = gateway.target(actor)
    expect(not getattr(context, "qt_profile_switching", False), "BUSY")
    history, project = payload.get("history", ""), payload.get("project", "")
    gateway.project(actor, history, {"project": project})

    def recheck():
        current_uid, current = gateway.target(actor)
        expect(current is context and current_uid == uid and not getattr(current, "qt_profile_switching", False),
               "CONFLICT")
        gateway.project(actor, history, {"project": project})

    try:
        if action == "timeline":
            offset = payload.get("offset", 0)
            known_at = known_time(payload["knownAt"]) if "knownAt" in payload else None
            state_at = known_time(payload["stateAt"]) if "stateAt" in payload else None
            expect(not state_at or not known_at or state_at == known_at, "INVALID")
            # Only identify configured scopes that are still in the catalogue.
            try:
                available = set(await asyncio.to_thread(gateway.projects.definitions))
            except (AttributeError, OSError, ValueError, WorkError):
                available = set()
            page = await asyncio.to_thread(timeline, actor, project, offset, known_at,
                                           payload.get("checkStates", False), state_at, payload.get("stateOffset", 0))
            if "configured" in page:
                page["configured"] = [key for key in page["configured"] if not key or key in available]
            recheck()
            if known_at:
                page["knownAt"] = payload["knownAt"]
            return dict(actor=actor, history=history, project=project, offset=offset, **page)
        snapshot = await asyncio.to_thread(Snapshot, actor, project, history)
        if action not in ("list", "maintenance"):
            expect(snapshot.revision == payload["revision"], "CONFLICT")
        recheck()
        if action == "list":
            result = await asyncio.to_thread(snapshot.listing, payload.get("q", "").strip())
            recheck()
            return result
        if action == "source":
            result = await asyncio.to_thread(snapshot.source, payload["entry"])
            recheck()
            if result and gateway.store.bindings(actor).get(result["history"], "") != project:
                result = None
            return dict(source=result)
        if action in ("maintenance", "backup", "restore", "reprocess"):
            return await _maintenance(gateway, snapshot, action, payload)
        return await asyncio.to_thread(snapshot.apply, action, payload)
    except WorkError:
        raise
    except ValueError:
        raise WorkError("CONFLICT") from None
    except OSError:
        raise WorkError("UNKNOWN" if write else "OFFLINE") from None
