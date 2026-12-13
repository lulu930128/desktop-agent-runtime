"""Private Qt sidebar organization. Never modify conversations or runtime profiles."""
from contextlib import closing
from pathlib import Path
import sqlite3
import unicodedata
from uuid import uuid4

from .qt_web_protocol import Rejected


def history_projects(root: Path, actor: str, command: dict) -> dict:
    path = root / "local_state" / "history-projects.sqlite3"
    action = command["action"]
    if action == "list" and not path.exists():
        return {"ok": True, "revision": 0, "folders": [], "assignments": {}}
    path.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN" if action == "list" else "BEGIN IMMEDIATE")
        if action != "list":
            db.execute("CREATE TABLE IF NOT EXISTS revisions(actor TEXT PRIMARY KEY, version INTEGER NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS folders(
                actor TEXT, id TEXT, name TEXT NOT NULL, normalized TEXT NOT NULL,
                PRIMARY KEY(actor,id), UNIQUE(actor,normalized))""")
            db.execute("""CREATE TABLE IF NOT EXISTS assignments(
                actor TEXT, history TEXT, folder TEXT NOT NULL, PRIMARY KEY(actor,history),
                FOREIGN KEY(actor,folder) REFERENCES folders(actor,id) ON DELETE CASCADE)""")
        row = db.execute("SELECT version FROM revisions WHERE actor=?", (actor,)).fetchone()
        revision = row[0] if row else 0
        folder = command.get("folderId", "")
        if action != "list":
            if command["revision"] != revision:
                raise Rejected("project_changed")
            if folder and not db.execute("SELECT 1 FROM folders WHERE actor=? AND id=?", (actor, folder)).fetchone():
                raise Rejected("project_changed")
            if action in ("create", "rename"):
                name = command["name"].strip()
                normalized = unicodedata.normalize("NFKC", name).casefold()
                if db.execute("SELECT 1 FROM folders WHERE actor=? AND normalized=? AND id<>?",
                              (actor, normalized, folder)).fetchone():
                    raise Rejected("project_duplicate")
                if action == "create":
                    folder = uuid4().hex
                    db.execute("INSERT INTO folders VALUES(?,?,?,?)", (actor, folder, name, normalized))
                else:
                    db.execute("UPDATE folders SET name=?,normalized=? WHERE actor=? AND id=?",
                               (name, normalized, actor, folder))
            elif action == "move":
                history = command["historyUid"]
                db.execute("DELETE FROM assignments WHERE actor=? AND history=?", (actor, history))
                if folder:
                    db.execute("INSERT INTO assignments VALUES(?,?,?)", (actor, history, folder))
            elif action == "remove":
                removed = db.execute("DELETE FROM folders WHERE actor=? AND id=? AND name=?",
                                     (actor, folder, command["name"]))
                if removed.rowcount != 1:
                    raise Rejected("project_changed")
            else:
                raise Rejected("invalid_project_action")
            revision += 1
            db.execute("INSERT OR REPLACE INTO revisions VALUES(?,?)", (actor, revision))
        folders = db.execute("SELECT id,name FROM folders WHERE actor=? ORDER BY rowid", (actor,))
        assignments = db.execute("SELECT history,folder FROM assignments WHERE actor=?", (actor,))
        return {"ok": True, "revision": revision, "folderId": folder,
                "folders": [{"id": key, "name": name} for key, name in folders],
                "assignments": dict(assignments)}
