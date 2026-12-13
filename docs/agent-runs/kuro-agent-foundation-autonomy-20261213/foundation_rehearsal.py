"""Read-only live owner check and offline restore to a disposable private directory.

Run with --rehearse. This does not start a provider or dispatcher, copy tokens,
change a user policy, or replace any live DB. Print aggregate information only.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
LLM = ROOT / "Open-LLM-VTuber"
sys.path[:0] = [str(ROOT), str(LLM / "src")]
os.environ["KURO_MEMORY_ENCODER_DIR"] = str(LLM / "cache/companion-e8f8c211") if "--semantic" in sys.argv else ""
os.environ["KURO_MEMORY_RERANKER_DIR"] = str(LLM / "cache/recall-1427fd65") if "--semantic" in sys.argv else ""


def read_only(path):
    db = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA query_only=1")
    return db


def check(db):
    assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert not db.execute("PRAGMA foreign_key_check").fetchall()
    digest = hashlib.sha256()
    for statement in db.iterdump():
        digest.update(statement.encode())
        digest.update(b"\0")
    return digest.digest()


def rehearse_db(original, folder):
    archive = folder / (original.name + ".backup")
    target = folder / original.name
    assert not archive.exists() and not target.exists()
    with closing(read_only(original)) as db, closing(sqlite3.connect(archive)) as copy:
        db.execute("BEGIN")
        expected = check(db)
        db.backup(copy)
        assert check(copy) == expected
    with closing(read_only(archive)) as db, closing(sqlite3.connect(target)) as restored:
        db.backup(restored)
        assert check(restored) == expected
    return target


def core(folder):
    from kuro_core.calendar_store import _v5_objects
    from kuro_core.storage import KuroCoreStore
    from kuro_core.schedule_store import ScheduleStore
    from kuro_core.schedule_notifications import ScheduleNotifications
    path = ROOT / "local_state/core/work.sqlite3"
    with closing(read_only(path)) as db:
        objects = list(_v5_objects())
        assert db.execute("PRAGMA user_version").fetchone() == (5,)
        for key, ddl in objects:
            row = db.execute("SELECT sql FROM sqlite_master WHERE name=?", (key,)).fetchone()
            assert row[0].split() == ddl.split()
        generation, = db.execute("SELECT version FROM schedule_generation WHERE id=1").fetchone()
        assert type(generation) is int and generation >= 0
        audit = db.execute("SELECT json_extract(payload,'$.action'),count(*) "
                           "FROM schedule_notification_audit GROUP BY 1").fetchall()
        work = db.execute("SELECT count(*) FROM schedule_visible").fetchone()[0]
        ops = db.execute("SELECT count(*) FROM schedule_google_operations").fetchone()[0]
    target = rehearse_db(path, folder)
    KuroCoreStore(target).initialize()
    assert KuroCoreStore(target).schema_version() == 5
    notifications = ScheduleNotifications(ScheduleStore(target), "Asia/Taipei")
    instant = datetime.now(timezone.utc).isoformat()
    def count():
        with closing(read_only(target)) as db:
            return db.execute("SELECT count(*) FROM schedule_notification_audit").fetchone()[0]
    before = count()
    notifications.tick(now=instant)
    first = count()
    for _ in range(100):
        notifications.tick(now=instant)
    assert first == count()
    return dict(schema=5, definitions=len(objects), visible=work, generation=generation, operations=ops,
                audit=dict(audit), restore=True, firstScan=first-before, next100=count()-first)


def workspace(folder):
    from open_llm_vtuber.agent_workspace.store import Journal
    target = rehearse_db(ROOT / "local_state/agent-work/workspace.sqlite3", folder)
    with closing(Journal(target)) as owner:
        details = [owner.detail(row[0]) for row in owner.db.execute("SELECT id FROM jobs")]
        assert not any(d.get("problem") for d in details)
        return dict(restored=True, readable=len(details), states=dict(Counter(d["state"] for d in details)),
                    **{name:owner.db.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
                    for name in ("jobs", "steps", "events", "commands", "growth", "evidence")})


def memories(folder, projects):
    from open_llm_vtuber import memory_maintenance as maintenance
    from open_llm_vtuber.personal_experience import _checked_receipt
    from open_llm_vtuber.character_memory_repository import CharacterMemoryRepository, SharedNamespace

    # Rehearsal only. No recovery or staging is performed on the original.
    if (any(LLM.glob("chat_history/*/.append-pending/*.json"))
            or any(LLM.glob("chat_history/*/.history-pair.pending"))):
        raise RuntimeError("history_in_progress")
    actors = sorted({p.parent.name for p in LLM.glob("chat_history/*/*.json")} |
                    {p.parent.name for p in LLM.glob("memories/characters/*/long_term.json")})
    restored = folder / "history"
    result = maintenance.rebuild_copy(LLM, restored, actors, projects=projects)
    assert result["published"] and not result["failed"]
    inventory = maintenance._sources(LLM)
    assert {p.relative_to(LLM) for p in inventory} == {p.relative_to(restored) for p in maintenance._sources(restored)}
    for p in inventory:
        assert p.read_bytes() == (restored / p.relative_to(LLM)).read_bytes()
    repo = CharacterMemoryRepository(root=restored / "memories")
    validated = 0
    for path in repo.root().glob("**/long_term.json"):
        actor = (path.parent.name if path.parent.parent.name == "characters"
                 else SharedNamespace(path.parent.relative_to(repo.root()).as_posix()))
        assert repo.store_path(actor) == path
        repo.load(actor)
        validated += 1
    from uuid import UUID
    # UUID punctuation in filenames is not the original, signed source ID.
    turns = {}
    for path in restored.glob("chat_history/*/*.json"):
        for item in json.loads(path.read_bytes()):
            if item.get("central_grant") and item.get("role") == "human":
                key = path.parent.name, UUID(item["turn_id"])
                assert key not in turns
                turns[key] = item["turn_id"]
    receipts = Counter()
    for path in restored.glob("chat_history/*/.formation-receipts/*.json"):
        directory = path.parent.parent
        turn = turns.pop((directory.name, UUID(path.stem)), None)
        if turn is None:
            receipts["source_not_in_snapshot"] += 1
            continue
        receipt = _checked_receipt(directory / ".formation-pending/experience", directory.name, turn)
        receipts[receipt["status"]] += 1
    orphans = sum(not p.with_suffix("").with_suffix(".json").exists()
                  for p in restored.glob("chat_history/*/*.events.jsonl"))
    with closing(read_only(restored / "memories/conversation_history.sqlite3")) as index:
        episodes = index.execute("SELECT count(*) FROM conversation_messages WHERE role='episode'").fetchone()[0]
        vectors = index.execute("SELECT count(*) FROM semantic_vectors").fetchone()[0]
        assert not index.execute("SELECT 1 FROM conversation_messages WHERE "
            "json_extract(message_json,'$.central_grant') IS NOT NULL OR "
            "json_type(message_json,'$.experience_refs') IS NOT NULL LIMIT 1").fetchone()
        if "--semantic" in sys.argv:
            from open_llm_vtuber.memory_semantics import local_encoder
            from open_llm_vtuber.memory_rerank import local_reranker
            assert local_encoder() and local_reranker() and vectors == episodes
    return dict(identical=len(inventory), memoryStores=validated, indexed=result["indexed_sources"],
                episodes=episodes, vectors=vectors,
                selectedWithoutReceipt=len(turns),
                failed=result["failed"], orphanEvents=orphans, receipts=dict(receipts),
                waiting=len(list(restored.glob("chat_history/*/.formation-pending/**/*.json"))))


def archive(folder):
    """Use the Qt maintenance owner and the configured live sources. No adoption."""
    from kuro_launcher.config import load_config
    from kuro_launcher.qt_controller import QtLauncherController
    from open_llm_vtuber import history_lifecycle as lifecycle
    from open_llm_vtuber import memory_maintenance as maintenance

    controller = QtLauncherController.__new__(QtLauncherController)
    cfg = controller.cfg = load_config(ROOT / "kuro_launcher.settings.yaml")
    controller.log = lambda *_: None
    controller.reload_profiles()
    assert cfg.open_llm_dir == LLM and cfg.agent_work_file == ROOT / "local_state/agent-work/workspace.sqlite3"
    if (any(LLM.glob("chat_history/*/.append-pending/*.json")) or
            any(LLM.glob("chat_history/*/" + lifecycle.PENDING))):
        raise RuntimeError("history_in_progress")
    selection = dict(archive=folder / "archive.zip", destination=folder / "checked",
                     expected_conf_uid=controller.selected_character().conf_uid)
    with closing(read_only(cfg.agent_work_file)) as live:
        live.execute("BEGIN")
        expected = check(live)
        exported = controller.maintain_memories("backup", selection)
        assert maintenance.file_digest(selection["archive"]) == exported["sha256"]
    assert exported["workspace"] and exported["archive_version"] == 3
    report = controller.maintain_memories("restore", selection)
    target = selection["destination"]
    assert report["workspace"] and report["verified"] and report["files"] == exported["files"]
    members = maintenance._sources(target)
    assert len(members) + 1 == report["files"]
    assert all(maintenance.file_digest(p) == maintenance.file_digest(LLM / p.relative_to(target)) for p in members)
    snapshot = target / maintenance._WORK_MEMBER
    assert list(snapshot.parent.iterdir()) == [snapshot]
    with closing(read_only(snapshot)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        assert check(db) == expected
        counts = {name: db.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
                  for name in ("jobs", "steps", "events", "commands", "growth", "evidence", "pauses")}
    assert list(snapshot.parent.iterdir()) == [snapshot]
    return dict(report, identicalSources=len(members), identicalWork=counts, activated=False)


def main():
    from loguru import logger
    logger.remove()
    from kuro_launcher.project_manager import list_project_definitions
    from kuro_launcher.tool_policy_settings import ToolPolicySettings
    projects = list_project_definitions(ROOT / "projects")
    policy = LLM / "tool_policy.json"
    _, data, checked = ToolPolicySettings(policy)._load()
    assert checked.valid
    print(json.dumps(dict(projects=[(p.project_id, p.schema_version, p.revision) for p in projects],
                    policyTools=len(data["tools"]), settingsLock=policy.with_name(policy.name+".settings.lock").exists())))
    with tempfile.TemporaryDirectory(prefix="kuro-restore-check-") as name:
        folder = Path(name)
        checks = (("core", core), ("work", workspace),
                  ("memory", lambda root: memories(root, [p.project_id for p in projects])))
        if "--archive" in sys.argv:
            checks = (("archive", archive),)
        for key, fn in checks:
            try:
                print(json.dumps({key: fn(folder)}), flush=True)
            except Exception as exc:
                import traceback
                frames = traceback.extract_tb(exc.__traceback__)
                print(json.dumps({key: type(exc).__name__, "stage": [(f.name, f.lineno) for f in frames[-4:]]}))
                return 1
    assert not folder.exists()
    print("rehearsal_complete")
    return 0


if __name__ == "__main__":
    if "--rehearse" not in sys.argv:
        raise SystemExit("Use --rehearse only for the authorized local check")
    sys.exit(main())
