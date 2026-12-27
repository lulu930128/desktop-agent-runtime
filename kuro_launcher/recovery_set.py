"""Offline v2 memory + three-store recovery drill. Never adopt or dispatch.

Call only on isolated or quiesced inputs. The memory owner may finish durable
History intents during backup. Use a fresh destination per collection. A receipt
attests to the observed interval, never to a distributed transaction.
"""
from contextlib import ExitStack, closing
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
from typing import Callable

from open_llm_vtuber import history_lifecycle, memory_maintenance as memory
from open_llm_vtuber.agent_workspace import space_files
from open_llm_vtuber.character_memory_migration import file_digest
from open_llm_vtuber.character_memory_repository import store_lock
from . import data_snapshot as stores, runtime_revision
from .agent_work_contract import SPACE_ACTORS
from .presentation import presentation_descriptor
from .qt_web_release import RELEASE_PIN, VerifiedOwnerBundle
from .utils import read_yaml_file

WORK = "agent-work/workspace.sqlite3"
GATEWAY = "agent-work/workspace.workspace.sqlite3"
VT = "Open-LLM-VTuber"
FORMAT = "kuro.recovery.v1"
ORDER = ["compatible-source", "separate-assets", "memory-v2", "stores",
         "read-only-reconciliation", "isolated-consumers", "external-reconciliation"]


def _digest(data):
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _plain(path):
    if path.resolve(strict=True) != path.absolute() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("redirected or unavailable member")
    return path


def _write(path, value):
    with path.open("x", encoding="utf8") as output:
        json.dump(value, output, sort_keys=True, allow_nan=False)
        output.flush()
        os.fsync(output.fileno())


def _file(source, relative, plan):
    digest = file_digest(_plain(source))
    if plan is not None:
        if relative.anchor or ".." in relative.parts or any(":" in p for p in relative.parts):
            raise ValueError("unsafe asset destination")
        if plan.setdefault(relative, (source, digest)) != (source, digest):
            raise ValueError("conflicting asset sources")
    return digest


def _model(vt, character, plan=None):
    config = _plain(character.yaml_path)
    cc = read_yaml_file(config)["character_config"]
    if (cc["conf_uid"], cc["live2d_model_name"]) != (character.conf_uid, character.live2d_model_name):
        raise ValueError("profile mismatch")
    catalog = _plain(vt / "model_dict.json")
    model = vt / "live2d-models" / presentation_descriptor(vt, character)["modelPath"]
    if not model.resolve().is_relative_to((vt / "live2d-models").absolute()):
        raise ValueError("redirected model")
    refs = json.loads(_plain(model).read_bytes())["FileReferences"]
    if not refs.get("Moc") or not refs.get("Textures"):
        raise ValueError("incomplete model")
    names = {refs["Moc"], *refs["Textures"]}
    names.update(refs[k] for k in ("DisplayInfo", "Physics", "Pose", "UserData") if refs.get(k))
    names.update(item["File"] for item in refs.get("Expressions", []))
    for group in refs.get("Motions", {}).values():
        for item in group:
            names.add(item["File"])
            if item.get("Sound"):
                names.add(item["Sound"])
    files = {}
    for name in sorted(names):
        target = model.parent / name
        if not target.resolve().is_relative_to(model.parent) or not _plain(target).stat().st_size:
            raise ValueError("invalid model dependency")
        files[name] = _file(target, target.relative_to(vt.parent), plan)
    return dict(profile=_file(config, Path("characters") / config.name, plan),
                catalog=_file(catalog, catalog.relative_to(vt.parent), plan),
                model=_file(model, model.relative_to(vt.parent), plan),
                dependencyCount=len(files), dependencies=_digest(files))


def _space(actor, plan=None):
    # No file contents or user-selected paths leave the private owner.
    hashes = {}

    def visit(directory, root):
        for item in directory.iterdir():
            with space_files._pin(item):
                if item.is_dir():
                    visit(item, root)
                else:
                    space_files._regular(item)
                    relative = item.relative_to(root)
                    hashes[relative.as_posix()] = _file(
                        item, Path("AgentSpaces") / SPACE_ACTORS[actor] / relative, plan)

    with ExitStack() as stack:
        folder = space_files.pin_actor(stack, actor)
        visit(folder, folder)
    return dict(files=len(hashes), sha256=_digest(hashes))


@dataclass(frozen=True)
class OwnerAssets:
    """Use Launcher CharacterRecords and the read-only lifecycle publication audit.

    Bind KURO_AGENT_SPACES_ROOT in the isolated caller, never change it here.
    The operator supplies separately preserved assets for revalidation.
    """
    root: Path
    characters: tuple
    publication_evidence: Callable

    def evidence(self, work, *, plan=None, legacy=False):
        actors = {record.conf_uid: record for record in self.characters}
        if set(actors) != set(SPACE_ACTORS) or len(self.characters) != len(actors):
            raise ValueError("expected both distinct actor profiles")
        missing = {}

        def observe(key, read, *args):
            try:
                return read(*args)
            except Exception as exc:
                missing[key] = type(exc).__name__
                return None

        qt = self.root / "assets/qt-owner" / RELEASE_PIN.fingerprint
        bundle = observe("signedQt", VerifiedOwnerBundle.load, qt, RELEASE_PIN)
        if bundle and plan is not None:
            for name in (*bundle.assets, "candidate-manifest.json", "owner-build.json"):
                path = qt / name.lstrip("/")
                _file(path, path.relative_to(self.root), plan)
        models = {k: observe(f"profileModel/{k}", _model, self.root / VT, c, plan) for k, c in actors.items()}
        spaces = {k: observe(f"AgentSpaces/{k}", _space, k, plan) for k in actors}
        with closing(stores.readonly(work)) as db:
            db.execute("BEGIN")
            publications = self.publication_evidence(db)
            expected = db.execute("SELECT count(*) FROM commands WHERE operation LIKE 'lab-run:%'").fetchone()[0]
        if expected != len(publications):
            raise ValueError("incomplete publication audit")
        failures = sum(p.get("confirmedFailure") is True and p["issues"] in (
            ["missing_checkpoint"], ["missing_checkpoint", "project_not_found"]) for p in publications)
        if legacy:
            publications = [{k:v for k,v in p.items() if k != "confirmedFailure"} for p in publications]
        summary = dict(count=expected, unverified=sum(p["decision"] != "keep" for p in publications),
                       digest=_digest(publications))
        if not legacy:
            summary.update(confirmedFailures=failures, unverified=summary["unverified"] - failures)
        return dict(action="copy-required", qt=bundle.pin.fingerprint if bundle else None,
                    qtManifest=bundle.pin.manifest_sha256 if bundle else None,
                    models=models, spaces=spaces, missing=missing,
                    publications=summary)


def _evidence(assets, work, *, plan=None, expected=None):
    if assets is None:
        return dict(action="copy-required", missing=["AgentSpaces", "profiles", "models", "signedQt"])
    try:
        legacy = expected is not None and "confirmedFailures" not in expected.get("publications", {})
        return assets.evidence(work, plan=plan, legacy=legacy)
    except Exception as exc:
        # An absent optional owner must not hide an otherwise usable DB backup.
        return dict(action="copy-required", error=type(exc).__name__)


def _memory_files(vt):
    # Read only. Calling memory._sources for post-backup comparison would
    # implicitly recover intents and change the very data being compared.
    return {p.relative_to(vt).as_posix(): file_digest(_plain(p))
            for _, pattern, _ in memory._ARCHIVE_PATHS for p in vt.glob(pattern)}


def _pending(vt):
    return sum(1 for marker in (history_lifecycle.PENDING, ".append-pending/*.json", "*.events.pending")
               for _ in vt.glob("chat_history/*/" + marker))


def _bindings(db, members):
    rows = db.execute("SELECT actor,history FROM bindings")
    missing = sum(f"chat_history/{actor}/{uid}.json" not in members for actor, uid in rows)
    return dict(missingBindings=missing, requests=dict(db.execute(
        "SELECT state,count(*) FROM requests GROUP BY state")),
        erasures=db.execute("SELECT count(*) FROM erasures").fetchone()[0])


def _versions(dbs, state):
    versions = {}
    for key, db in dbs.items():
        info = _plain(state / key).stat()
        versions[key] = [info.st_dev, info.st_ino, stores.pragma(db, "data_version")]
    return versions


def _revision():
    # Restrict fingerprints to local owners. Do not inspect remote MCP roots.
    return runtime_revision.inventory(Path(__file__).resolve().parents[1],
                                      ("launcher", "conversation", "core", "qtBundle"))


def _capture(root, folder, assets):
    state, vt = root / "local_state", root / VT
    if vt.resolve(strict=True) != vt:
        raise ValueError("redirected memory root")
    archive = folder / "memory.zip"
    started = time.time()
    with ExitStack() as stack:
        dbs = {k: stack.enter_context(closing(stores.readonly(state / k))) for k in stores.STORES}
        begin = _versions(dbs, state)
        source = _revision()
        evidence = _evidence(assets, state / WORK)
        backup = memory.backup(vt, archive)
        version, members = memory._verify_archive(archive)
        if version != 2 or backup["workspace"]:
            raise ValueError("duplicate work authority")
        memory_at = time.time()
        snapshot = stores.snapshot(state, folder / "stores", keep_restore=False)
        with closing(stores.readonly(folder / "stores" / Path(GATEWAY).name)) as db:
            links = _bindings(db, members)
        changed = []
        after = _evidence(assets, state / WORK)
        if after != evidence:
            changed.append("assets")
        source_end = _revision()
        if source_end != source:
            changed.append("source")
        if members != _memory_files(vt) or _pending(vt):
            changed.append("memory")
        end = _versions(dbs, state)
        changed.extend(k for k in dbs if begin[k] != end[k])
    issues = []
    if not all(source.values()):
        issues.append("source-unverified")
    if links["missingBindings"]:
        issues.append("missing-history")
    if "publications" not in evidence or evidence.get("missing"):
        issues.append("assets-unverified")
    elif evidence["publications"]["unverified"]:
        issues.append("publication-unverified")
    return dict(startedAt=started, finishedAt=time.time(), memoryAt=memory_at,
                skewSeconds=snapshot["verifiedAt"] - memory_at, storesAt=snapshot["verifiedAt"],
                sourceStart=source, sourceEnd=source_end, versionsStart=begin, versionsEnd=end,
                memory=backup, storesSha256=file_digest(folder / "stores/verified.json"),
                links=links, assets=evidence, changed=changed, issues=issues)


def _publish(path, value):
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        _write(staged, value)
        os.replace(staged, path)


def create_recovery_set(root, destination, *, assets=None, resume=False):
    """Capture one observation window. Resume after drift with the same inputs.

    A failed window preserves diagnostics only. Never hold up an active writer
    by retrying continuously. Quiesce via the original owners before adoption.
    """
    root, destination = Path(root).absolute(), Path(destination).absolute()
    if destination.resolve() != destination or root.resolve(strict=True) != root:
        raise ValueError("redirected recovery path")
    path = destination / "collection.json"
    identity = _digest([str(root), root.stat().st_dev, root.stat().st_ino])
    if resume:
        _plain(path)
        _plain(path.with_suffix(".json.lock"))
    else:
        destination.mkdir()
    with store_lock(path):
        if resume:
            receipt = json.loads(_plain(path).read_bytes())
            if (receipt.get("format") != FORMAT or receipt.get("root") != identity
                    or receipt.get("resume") is not True or "selected" in receipt):
                raise ValueError("not resumable")
        else:
            receipt = dict(format=FORMAT, root=identity, order=ORDER, attempts=[], status="partial",
                           resume=True, adoption="quiesce-and-reconcile-required",
                           archived=[], rebuild=["History index", "memory index"],
                           external={"Memory Core": "reconnect-and-reconcile", "Google": "reauthorize-and-reconcile",
                                     "Central Voice": "reconnect", "machine credentials": "reauthorize"},
                           postBackup="unverified", dispatch=False)
            _publish(path, receipt)
        attempt = len(receipt["attempts"]) + 1
        candidate = destination / f"attempt-{attempt}"
        if candidate.exists():
            # Interrupted between the two atomic renames. Do not create a
            # second backup or silently switch to a newer observation.
            record = json.loads(_plain(candidate / "ready.json").read_bytes())
            if record["root"] != identity or record["attempt"] != attempt or record["changed"]:
                raise ValueError("interrupted publication conflict")
            _check_members(candidate, record)
            _verified_stores(candidate)
        else:
            with tempfile.TemporaryDirectory(dir=destination) as tmp:
                folder = Path(tmp) / "candidate"
                folder.mkdir()
                try:
                    record = _capture(root, folder, assets)
                except Exception as exc:
                    if str(exc) not in {"concurrent commit, retry group",
                                        "Source changed during backup; retry with a consistent source"}:
                        receipt["attempts"].append(dict(error=type(exc).__name__, at=time.time()))
                        _publish(path, receipt)
                        raise
                    record = dict(changed=["stores" if "commit" in str(exc) else "memory"], at=time.time())
                if not record["changed"]:
                    record.update(root=identity, attempt=attempt)
                    _write(folder / "ready.json", record)
                    folder.rename(candidate)
                else:
                    record = {k: v for k, v in record.items() if k not in ("assets", "memory", "storesSha256")}
        receipt["attempts"].append(record)
        if not record["changed"]:
            receipt.update(selected=attempt, resume=False, archived=["memory-v2", *stores.STORES],
                           status="partial" if record["issues"] else "observed-stable")
        _publish(path, receipt)
    return receipt


def _selected(source):
    source = Path(source).absolute()
    receipt = json.loads(_plain(source / "collection.json").read_bytes())
    selected = receipt.get("selected")
    if (receipt.get("format") != FORMAT or type(selected) is not int or selected < 1
            or len(receipt["attempts"]) != selected or receipt["attempts"][-1]["changed"]):
        raise ValueError("no stable recovery attempt")
    record = receipt["attempts"][-1]
    folder = source / f"attempt-{selected}"
    if json.loads(_plain(folder / "ready.json").read_bytes()) != record:
        raise ValueError("recovery publication mismatch")
    return folder, record, _check_members(folder, record)


def _check_members(folder, record):
    if (file_digest(_plain(folder / "memory.zip")) != record["memory"]["sha256"]
            or file_digest(_plain(folder / "stores/verified.json")) != record["storesSha256"]):
        raise ValueError("recovery member mismatch")
    version, members = memory._verify_archive(folder / "memory.zip")
    if version != 2:
        raise ValueError("duplicate work authority")
    return members


def _verified_stores(folder):
    proof = json.loads((folder / "stores/verified.json").read_bytes())["stores"]
    if set(proof) != set(stores.STORES):
        raise ValueError("incomplete backup")
    for key, expected in proof.items():
        stores.verify_member(folder / "stores" / Path(key).name, expected)
    return proof


def _restore_assets(assets, work, expected, staging, issues):
    """Use only files selected by the original owners. No recursive source copy."""
    plan = {}
    observed = _evidence(assets, work, plan=plan, expected=expected)
    if observed != expected:
        issues.append("assets-changed")
        return 0
    if not plan or observed.get("missing") or "publications" not in observed:
        return 0
    if any(staging.is_relative_to(src.parent) for src, _ in plan.values()):
        raise ValueError("restore overlaps asset source")
    for relative, (src, digest) in plan.items():
        target = staging / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with _plain(src).open("rb") as stream, target.open("xb") as out:
            shutil.copyfileobj(stream, out)
        if file_digest(target) != digest:
            raise ValueError("asset changed during restore")
    VerifiedOwnerBundle.load(staging / "assets/qt-owner" / RELEASE_PIN.fingerprint, RELEASE_PIN)
    return len(plan)


def restore_separate_assets(source, destination, *, assets):
    """Verify the original receipt and extract assets without duplicating any store."""
    destination = Path(destination).absolute()
    if os.path.lexists(destination) or destination.resolve() != destination:
        raise ValueError("new isolated destination required")
    folder, record, _ = _selected(source)
    _verified_stores(folder)
    issues = list(record["issues"])
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        staging = Path(tmp) / "assets-only"
        work = folder / "stores" / Path(WORK).name
        count = _restore_assets(assets, work, record["assets"], staging, issues)
        if not count:
            raise ValueError("assets missing or changed")
        staging.rename(destination)
    return dict(restoredAssets=count, issues=issues, dispatch=False, storesCopied=0,
                collection=file_digest(Path(source) / "collection.json"))


def restore_recovery_set(source, destination, *, assets=None):
    """Extract to a fresh isolated tree and reconcile before exposing it."""
    destination = Path(destination).absolute()
    if destination.exists():
        raise FileExistsError("preserve existing restore")
    if destination.resolve() != destination:
        raise ValueError("redirected restore")
    folder, record, members = _selected(source)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        staging = Path(tmp) / "drill"
        staging.mkdir()
        info = memory.restore(folder / "memory.zip", staging / VT)
        if info["archive_version"] != 2 or _memory_files(staging / VT) != members:
            raise ValueError("restored memory mismatch")
        state = staging / "local_state"
        dbs = stores.restore_stores(folder / "stores", state)
        with closing(stores.readonly(state / GATEWAY)) as db:
            links = _bindings(db, members)
        if links != record["links"] or file_digest(folder / "stores/verified.json") != record["storesSha256"]:
            raise ValueError("restored association mismatch")
        issues = list(record["issues"])
        if _revision() != record["sourceEnd"]:
            issues.append("source-changed")
        copied = _restore_assets(assets, state / WORK, record["assets"], staging, issues)
        result = dict(restoredAt=time.time(), collection=file_digest(Path(source) / "collection.json"),
                      memory=info, links=links, stores={k: v["digest"] for k, v in dbs["stores"].items()},
                      issues=issues, restoredAssets=copied, postBackup="unverified", dispatch=False)
        _write(staging / "restored.json", result)
        staging.rename(destination)
    return result


_OPERATIONS = {
    WORK: {"commands": ("operation", None), "jobs": ("id", "state"),
           "steps": (("job", "seq"), "state")},
    GATEWAY: {"requests": ("id", "state"), "erasures": ("id", "phase")},
    "core/work.sqlite3": {
        "schedule_google_operations": ("id", None),
        "schedule_notification_deliveries": ("id", "state"),
        "schedule_mutations": ("key", None),
        "schedule_occurrences": (("item_id", "original_date"), "state"),
    },
}


def _operations(db, table, key, field):
    fields = (key,) if isinstance(key, str) else key
    rows = {}
    cursor = db.execute(f'SELECT * FROM "{table}"')
    names = [column[0] for column in cursor.description]
    for values in cursor:
        row = dict(zip(names, values))
        identity = tuple(row[name] for name in fields)
        if None in identity or identity in rows:
            raise ValueError("ambiguous operation")
        item = dict(digest=_digest(row), state=row.get(field))
        if table == "schedule_google_operations":
            item["state"] = json.loads(row["payload"]).get("state")
        elif table == "commands":
            command = json.loads(row["result"])
            if row["operation"].startswith("mcp:open:"):
                # An in-flight call could already have taken effect.
                item.update(state="unknown", oid=command["oid"])
            elif isinstance(command, dict):
                item["state"] = command.get("state") or command.get("reason") or command.get("outcome")
        rows[identity] = item
    return rows


def _operation_delta(previous, current, table, fields):
    before, after = (_operations(db, table, *fields) for db in (previous, current))
    result = dict(added=[], removed=[], changed=[], unknownBefore=[], unknownAfter=[])
    for identity in sorted(before.keys() | after.keys()):
        old, new = before.get(identity), after.get(identity)
        item = dict(id=identity[0] if len(identity) == 1 else list(identity), before=old, after=new)
        if old != new:
            category = "added" if not old else "removed" if not new else "changed"
            result[category].append(item)
        for name, record in (("unknownBefore", old), ("unknownAfter", new)):
            if record and str(record["state"]).lower().endswith("unknown"):
                result[name].append(item)
    return result


def post_backup_delta(source, root, *, assets=None):
    """Read-only drift observation. An unchanged digest never authorizes replay."""
    folder, record, members = _selected(source)
    root = Path(root).absolute()
    if record["root"] != _digest([str(root), root.stat().st_dev, root.stat().st_ino]):
        raise ValueError("different source root")
    previous = _verified_stores(folder)
    state = root / "local_state"
    started = time.time()
    with ExitStack() as stack:
        dbs = {k:stack.enter_context(closing(stores.readonly(state/k))) for k in stores.STORES}
        begin = _versions(dbs, state)
        expected = record["assets"]
        snapshot = _evidence(assets, state / WORK, expected=expected) if assets else None
        current = _memory_files(root / VT)
        result = {}
        for key, db in dbs.items():
            path = folder / "stores" / Path(key).name
            with closing(stores.readonly(path)) as archived:
                archived.execute("BEGIN")
                old_hashes = previous[key].get("tableDigests")
                if old_hashes is None:
                    old_hashes = stores.inspect(archived, key)["tableDigests"]
                db.execute("BEGIN")
                live = stores.inspect(db, key)
                operations = {name: _operation_delta(archived, db, name, fields)
                              for name, fields in _OPERATIONS[key].items()}
                db.rollback()
            before, after = previous[key]["counts"], live["counts"]
            rows = {k: after.get(k, 0) - before.get(k, 0)
                    for k in after.keys() | before.keys() if before.get(k) != after.get(k)}
            new_hashes = live["tableDigests"]
            result[key] = dict(changed=previous[key]["digest"] != live["digest"], rows=rows,
                               changedTables=sorted(k for k in old_hashes.keys() | new_hashes.keys()
                                                    if old_hashes.get(k) != new_hashes.get(k)),
                               operations=operations)
        pending = _pending(root / VT)
        drift = ["memory"] if pending or current != _memory_files(root / VT) else []
        asset_delta = None
        if snapshot is not None:
            if snapshot != _evidence(assets, state / WORK, expected=expected):
                drift.append("assets")
            asset_delta = dict(verified=(snapshot == expected and "assets" not in drift
                                         and "publications" in snapshot and not snapshot.get("missing")),
                               changed=sorted(k for k in expected.keys() | snapshot.keys()
                                              if snapshot.get(k) != expected.get(k)))
        end = _versions(dbs, state)
        drift.extend(k for k in dbs if begin[k] != end[k])
    return dict(at=time.time(), startedAt=started, stores=result, pendingHistory=pending, assets=asset_delta,
                collection=file_digest(Path(source) / "collection.json"), changedDuringRead=drift,
                added=len(current.keys() - members.keys()),
                removed=len(members.keys() - current.keys()),
                rewritten=sum(members[k] != current[k] for k in members.keys() & current.keys()),
                external="unverified", dispatch=False)
