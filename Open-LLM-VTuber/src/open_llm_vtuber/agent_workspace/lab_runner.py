"""Local autonomous lab only. No host mounts, daemon socket or host shell in the guest."""
import asyncio
import base64
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from uuid import uuid4

from . import space_files as files
from .records import WorkError, expect

DOCKER = (r"C:\Program Files\Docker\Docker\resources\bin\docker.exe", "--context", "desktop-linux")
IMAGE = "desktop-agent-lab:1"
LIMIT = 16 * 1024 * 1024
RUN = re.compile(r"\d{20}-[a-f0-9]{12}")
REQUIRED = ("list_personal_files", "read_personal_file", "save_personal_file", "create_personal_folder")
PROMPT = (
    " Implementation is optional. When you choose a Python experiment, prefer implement_python(project, source). "
    "Supply a bare project name and a complete Python program, not a command. This creates missing "
    "directories, saves a new source version, runs it offline, and returns artifact paths. "
    "Write results to out/ (already exists). artifacts[].verified=true means the host already "
    "read back and verified that file; check its text and finish. To revise a Python experiment "
    "call implement_python with the same project and updated complete code. Use previous/ ONLY "
    "inside Python, never as a personal tool path. For personal reads copy actorRelativePath exactly. "
    "Never repeat identical calls. "
    "For other projects save source under Projects/<name>/ first. To resume, see projects, read source "
    "and your last progress note. run_project(project, command) takes the bare project name and a "
    "Linux shell command (python, node, sh). It runs a fresh offline copy for up to 30s. "
    "Use stdout for feedback. Write durable generated files under out/ (16 MiB total). "
    "Latest successful saved outputs are available as previous/ on the next run. "
    "Use file tools for permanent source edits. Inspect exit status, fix errors and retest as useful. "
    "A saved manuscript is not execution evidence. No draft is required."
)


@contextmanager
def project_folder(actor, name):
    try:
        valid = len(files._parts(name)) == 1
    except WorkError:
        valid = False
    expect(valid, "invalid_project")
    with ExitStack() as stack:
        try:
            folder = files.pin_actor(stack, actor)
        except FileNotFoundError:
            raise WorkError("activity_space_unavailable") from None
        try:
            project = files._walk(stack, folder, ("Projects", name))
        except FileNotFoundError:
            raise WorkError("project_not_found") from None
        yield project


def snapshot(folder, references=None):
    content = {}
    remaining = LIMIT
    count = 0

    def visit(directory, prefix="", depth=0):
        nonlocal remaining, count
        expect(depth <= 24, "project_too_deep")
        for item in directory.iterdir():
            if not prefix and item.name.casefold() in {"runs", "previous", "out"}:
                continue
            count += 1
            expect(count <= 1024, "project_too_large")
            files._parts(item.name)
            relative = prefix + item.name
            with files._pin(item):
                if item.is_dir():
                    visit(item, relative + "/", depth + 1)
                else:
                    files._regular(item)
                    with item.open("rb") as stream:
                        raw = stream.read(remaining + 1)
                    remaining -= len(raw)
                    expect(remaining >= 0, "project_too_large")
                    content[relative] = base64.b64encode(raw).decode("ascii")

    visit(folder)
    runs = folder / "Runs"
    if runs.exists():
        with files._pin(runs):
            latest = max((p for p in runs.iterdir() if RUN.fullmatch(p.name)), default=None)
            if latest:
                remaining = LIMIT
                count = 0
                with files._pin(latest):
                    visit(latest, "previous/")
                    if references is not None:
                        references["previous"] = latest.name
    return content


def preview_kind(raw):
    """Only the optional model preview has a size budget. Publish bytes unchanged."""
    if len(raw) > 4096:
        return "large"
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "binary"
    if any(not c.isprintable() and not c.isspace() for c in text):
        return "binary"
    return "text"


def publish(folder, output, *, manifest=None, publication=None, checkpoint=None):
    """Treat even the guest protocol as untrusted. Publish only complete, fresh directories."""
    expect(isinstance(output, dict) and len(output) <= 512, "invalid_output")
    if not output:
        return None
    decoded = {}
    folded_paths = set()
    remaining = LIMIT
    for path, value in output.items():
        try:
            parts = files._parts(path)
            expect(len(parts) <= 24 and isinstance(value, str), "invalid_output")
            raw = base64.b64decode(value, validate=True)
        except (AttributeError, ValueError):
            raise WorkError("invalid_output") from None
        folded = tuple(part.casefold() for part in parts)
        expect(folded not in folded_paths, "invalid_output")
        folded_paths.add(folded)
        remaining -= len(raw)
        expect(remaining >= 0, "output_too_large")
        decoded[tuple(parts)] = raw
    expect(not any(path[:depth] in folded_paths for path in folded_paths
                   for depth in range(1, len(path))), "invalid_output")
    runs = folder / "Runs"
    runs.mkdir(exist_ok=True)
    with files._pin(runs):
        suffix = uuid4().hex[:12]
        stage = runs / (".pending-" + suffix)
        stage.mkdir()
        with files._pin(stage):
            for parts, raw in decoded.items():
                with ExitStack() as stack:
                    parent = stage
                    for part in parts[:-1]:
                        parent = parent / part
                        parent.mkdir(exist_ok=True)
                        stack.enter_context(files._pin(parent))
                    with (parent / parts[-1]).open("xb") as stream:
                        stream.write(raw)
        name = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f") + "-" + suffix
        if manifest is not None:
            with files._pin(stage):
                for parts, raw in decoded.items():
                    with ExitStack() as stack:
                        parent = files._walk(stack, stage, parts[:-1])
                        path = stack.enter_context(files._pin(parent / parts[-1]))
                        files._regular(path)
                        with path.open("rb") as stream:
                            expect(stream.read(len(raw) + 1) == raw, "artifact_mismatch")
                        if len(manifest) < 8:
                            manifest.append(dict(path="/".join(parts), bytes=len(raw), sha256=sha256(raw).hexdigest(),
                                                 publicationVerified=True, previewKind=preview_kind(raw)))
        if publication is not None:
            from .lab_manifest import record
            publication["manifestHash"] = record(runs, stage, name, decoded, publication)
            if checkpoint:
                checkpoint(publication["operation"],name,publication["manifestHash"],len(decoded))
        stage.rename(runs / name)
        return "Runs/" + name


async def sandbox(payload):
    name = "personal-lab-" + uuid4().hex
    guest = Path(__file__).with_name("lab_guest.py").read_text(encoding="utf-8-sig")
    process = await asyncio.create_subprocess_exec(
        *DOCKER, "run", "--rm", "-i", "--name", name, "--pull=never", "--network=none",
        "--user=65534:65534", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--read-only", "--tmpfs=/tmp:rw,nosuid,nodev,size=128m,mode=1777",
        "--memory=512m", "--memory-swap=512m", "--cpus=1", "--pids-limit=64",
        "--log-driver=none", "--env=HOME=/tmp", "--workdir=/tmp",
        *(f"--env={key}=" for name in ("HTTP_PROXY","HTTPS_PROXY","NO_PROXY","ALL_PROXY","FTP_PROXY")
          for key in (name, name.lower())),
        "--entrypoint=/usr/local/bin/python", IMAGE, "-I", "-B", "-c", guest,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)

    async def exchange():
        process.stdin.write(payload)
        await process.stdin.drain()
        process.stdin.close()
        response = bytearray()
        while chunk := await process.stdout.read(65536):
            response.extend(chunk)
            expect(len(response) <= 24 * 1024 * 1024, "output_too_large")
        expect(await process.wait() == 0, "lab_execution_failed")
        return json.loads(response)

    try:
        return await asyncio.wait_for(exchange(), 45)
    finally:
        if process.returncode is None:
            process.kill()
            await asyncio.to_thread(subprocess.run, [*DOCKER, "rm", "-f", name],
                                    capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
            while await process.stdout.read(65536):
                pass
            await process.wait()


async def execute(actor, project, command, guard, *, expected_source=None, job=None, operation=None, checkpoint=None):
    dispatched = False
    received = False

    def failed(reason, **fields):
        outcome = "failed" if received else "result_unknown" if dispatched else "not_sent"
        if reason == "project_not_found":
            fields["hint"] = ("No project was run. Use implement_python(project, source) now for Python. "
                              "Otherwise save source under Projects/<name>/ first.")
        elif reason == "invalid_project":
            fields["hint"] = "Use a single folder name, without Projects/ or a file path."
        elif reason == "command_failed":
            fields["hint"] = ("Check exit and log. The current directory is already the project root. "
                              "Use previous/ and out/ directly, never chdir to Projects/. Correct the source and retry.")
        return dict(ok=False, outcome=outcome, reason=reason, **fields)

    try:
        expect(0 < len(command) <= 8192 and "\0" not in command, "invalid_command")
        with project_folder(actor, project) as folder:
            from .lab_manifest import describe
            publication = dict(actor=actor, project=project, job=job, operation=operation, previous=None)
            content = await asyncio.to_thread(snapshot, folder, publication)
            publication["inputs"] = describe(content)
            if expected_source:
                entry = f"main_{expected_source[:16]}.py"
                if entry not in content or sha256(base64.b64decode(content[entry])).hexdigest() != expected_source:
                    return failed("revision_conflict")
            reason = guard()
            if reason:
                return failed(reason)
            dispatched = True
            result = await sandbox(json.dumps(dict(files=content, command=command)).encode())
            expect(isinstance(result, dict) and type(result.get("exit")) is int
                   and isinstance(result.get("log"), str), "invalid_lab_result")
            received = True
            code = result["exit"]
            reason = guard()
            if reason:
                return failed(reason, exit=code)
            log = result["log"][-3500:]
            if code:
                reason = "command_timeout" if code == 124 and "files" not in result else "command_failed"
                return failed(reason, exit=code, result=log)
            manifest = []
            location = publish(folder, result.get("files"), publication=publication, checkpoint=checkpoint, manifest=manifest)
            receipt = dict(ok=True, outcome="succeeded", exit=code, result=log)
            if location:
                receipt["manifestHash"] = publication["manifestHash"]
                receipt["outputs"] = f"Projects/{project}/{location}"
                receipt.update(artifacts=manifest, artifactCount=len(result["files"]))
            return receipt
    except WorkError as exc:
        return failed(str(exc))
    except (asyncio.TimeoutError, subprocess.TimeoutExpired):
        return failed("lab_timeout")
    except FileNotFoundError:
        if dispatched and not received:
            return dict(ok=False, outcome="not_sent", reason="lab_launcher_unavailable")
        return failed("project_path_unavailable")
    except PermissionError:
        return failed("output_write_denied" if received else "project_access_denied")
    except OSError:
        return failed("output_write_failed" if received else "lab_io_failed")
    except (ValueError, KeyError, RecursionError):
        return failed("invalid_lab_result")

