"""Local lab conveniences. Only PersonalTurn dispatches mutations and reserves runs."""
from __future__ import annotations

from hashlib import sha256

from ..mcpp.privacy import safe_text
from . import lab_workspace, space_files
from .records import WorkError, decode


async def ensure_parents(turn, parents):
    if len(parents) - 2 > 24:
        return lab_workspace.failure("project_too_deep")
    # The server may truncate large listings. Never infer absence from a missing entry.
    for depth in range(1, len(parents) + 1):
        path = "/".join(parents[:depth])
        listed = await turn.call("list_personal_files", dict(path=path))
        if listed["ok"]:
            continue
        if listed.get("reason") != "personal_path_unavailable":
            return listed
        created = await turn.call("create_personal_folder", dict(path=path), _parent=True)
        if not created["ok"]:
            return created
        if created.get("replay"):
            return lab_workspace.failure("personal_path_unavailable")


async def implement(turn, args, ordinal):
    project, source = args["project"], args["source"]
    try:
        if len(space_files._parts(project)) != 1 or safe_text(project) != project:
            raise WorkError("invalid_project")
    except WorkError:
        return lab_workspace.failure("invalid_project", hint="Give one bare project name without a path.")
    if not source.strip() or "\0" in source:
        return lab_workspace.failure("invalid_source", hint="Send a nonempty complete Python program.")
    # Stable across checkpoint recovery. Neither a path nor a shell command comes from the model.
    digest = sha256(source.encode("utf8")).hexdigest()
    entry = f"main_{digest[:16]}.py"
    path = f"Projects/{project}/{entry}"
    command = dict(project=project, command=f"python {entry}")
    prior = turn.source_receipt(command, digest)
    if prior:
        return dict(prior, sourcePath=path, sourceSha256=digest)
    written = await turn.call("save_personal_file", dict(path=path, text=source))
    if not written["ok"] and written.get("reason") != "personal_destination_exists":
        return written
    read = await turn.call("read_personal_file", dict(path=path))
    if not read["ok"]:
        return read
    if read["sha256"] != digest:
        return lab_workspace.failure("revision_conflict")
    run = await turn.call("run_project", command, ordinal=ordinal, _source=digest)
    return dict(run, sourcePath=path, sourceSha256=digest)


async def with_readback(turn, run, *, implementation=False):
    """Read a small text preview via the original actor tool, never from the guest log."""
    if not run.get("ok"):
        return run
    if implementation:
        run = dict(run, executionSucceeded=True)
    if not run.get("artifacts"):
        if implementation:
            return dict(run, ok=False, outcome="failed", reason="no_artifact", artifactCount=0,
                        hint="Python exited normally. To publish a result, write a file under out/ and revise the source.")
        return run
    artifacts = [dict(a, actorRelativePath=run["outputs"] + "/" + a["path"]) for a in run["artifacts"]]
    first = artifacts[0]
    if first["previewKind"] == "text":
        read = await turn.call("read_personal_file", dict(path=first["actorRelativePath"]))
        if read["ok"] and read["sha256"] == first["sha256"]:
            first.update(verified=True, text=read["result"][:800], partial=len(read["result"]) > 800)
        else:
            first.update(verified=False, reason=read.get("reason", "artifact_mismatch"))
            if implementation:
                return dict(run, ok=False, outcome="failed", reason="artifact_readback_failed",
                            artifacts=artifacts, hint="Python exited normally. File published, text preview failed. "
                            "Check actorRelativePath or revise the source.")
    return dict(run, artifacts=artifacts)


def context(journal, actor):
    """Small private resumption index. File names indicate availability, never execution."""
    try:
        listed = space_files.operate(actor, "list", "Projects")["entries"]
    except (OSError, WorkError):
        return []
    projects = {e["name"].casefold(): dict(project=e["name"], state="no_run_receipt")
                for e in listed if e["kind"] == "folder"
                and safe_text(e["name"]) == e["name"]}
    if not projects:
        return []
    rows = journal.db.execute("""
        SELECT i.result, json_remove(r.result,'$.result') FROM commands i JOIN commands r ON r.operation='personal:'||i.digest
        JOIN steps s ON s.job=json_extract(i.result,'$.job') AND s.seq=json_extract(i.result,'$.seq')
        JOIN jobs j ON j.id=s.job AND j.mode='explore'
        WHERE i.operation GLOB 'lab-run:*' AND s.actor=? AND json_extract(i.result,'$.actor')=?
          AND j.actors=json_array(?) ORDER BY i.rowid DESC""", (actor, actor, actor))
    ordered = {}
    for index, raw in rows:
        ref, run = decode(index), decode(raw)
        key = ref["project"].casefold()
        if key not in projects:
            continue
        project = projects[key]
        if key not in ordered:
            ordered[key] = project
            project.update(job=ref["job"], exit=run.get("exit"), reason=run.get("reason"),
                           state=run.get("outcome", "succeeded" if run.get("ok") else "result_unknown"))
            if ref.get("entry"):
                project["sourcePath"] = f'Projects/{project["project"]}/{ref["entry"]}'
        if (run.get("exit") == 0 and run.get("outputs") and "published" not in project
                and "previousUnverified" not in project):
            if not run.get("artifacts") or not (run.get("ok") or run.get("executionSucceeded")):
                # A newer publication replaced the guest's previous/ even if preview failed.
                project["previousUnverified"] = run["outputs"]
                continue
            project["published"] = dict(job=ref["job"], folder=run["outputs"], artifacts=[
                dict(a, actorRelativePath=run["outputs"] + "/" + a["path"],
                     guestInput="previous/" + a["path"]) for a in run["artifacts"][:3]])
    for key, project in projects.items():
        ordered.setdefault(key, project)
    return list(ordered.values())[:6]
