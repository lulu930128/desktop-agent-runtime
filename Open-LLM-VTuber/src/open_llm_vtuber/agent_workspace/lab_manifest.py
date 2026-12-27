"""Complete per-publication evidence independent of the bounded model preview."""
from collections import Counter
from hashlib import sha256
import base64
import json
from contextlib import ExitStack
from . import space_files as files
from .records import expect


def describe(content):
    return {name:sha256(base64.b64decode(value,validate=True)).hexdigest()
            for name,value in content.items()}


def record(runs, stage, name, decoded, provenance):
    items = []
    seen = Counter()
    duplicate = 0
    with files._pin(stage):
        for parts,raw in decoded.items():
            with ExitStack() as stack:
                parent = files._walk(stack,stage,parts[:-1])
                path = stack.enter_context(files._pin(parent/parts[-1]))
                files._regular(path)
                expect(path.read_bytes()==raw,"artifact_mismatch")
                digest = sha256(raw).hexdigest()
                if seen[digest]:
                    duplicate += len(raw)
                seen[digest] += 1
                items.append(dict(path="/".join(parts),bytes=len(raw),sha256=digest))
    data = dict(version=1,run=name,stage=stage.name,outputs=items,
                duplicateBytes=duplicate,**provenance)
    raw = json.dumps(data,sort_keys=True)
    files._write_new(runs/(".manifest-"+name+".json"),raw)
    return sha256(raw.encode()).hexdigest()


def reconcile(folder, name, actor, project, receipt_hash):
    from .lab_runner import RUN
    expect(RUN.fullmatch(name),"invalid_run")
    with ExitStack() as stack:
        runs = files._walk(stack,folder,("Runs",))
        manifest = stack.enter_context(files._pin(runs/(".manifest-"+name+".json")))
        files._regular(manifest)
        raw = manifest.read_bytes()
        if sha256(raw).hexdigest()!=receipt_hash:
            return "unconfirmed"
        data = json.loads(raw)
        expect(data["actor"]==actor and data["project"]==project and data["run"]==name,"manifest_conflict")
        if not (runs/name).is_dir():
            return "staged" if (runs/(".pending-"+name[-12:])).is_dir() else "unconfirmed"
        output = files._walk(stack,runs,(name,))
        def members(folder, prefix=""):
            for child in folder.iterdir():
                with files._pin(child):
                    if child.is_dir():
                        yield from members(child,prefix+child.name+"/")
                    else:
                        files._regular(child)
                        yield prefix+child.name
        if set(members(output)) != {row["path"] for row in data["outputs"]}:
            return "changed"
        for item in data["outputs"]:
            parts = files._parts(item["path"])
            with ExitStack() as entry:
                parent = files._walk(entry,output,parts[:-1])
                path = entry.enter_context(files._pin(parent/parts[-1]))
                files._regular(path)
                if path.stat().st_size!=item["bytes"] or sha256(path.read_bytes()).hexdigest()!=item["sha256"]:
                    return "changed"
        return "published"
