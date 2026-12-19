"""Local autonomous lab only. No host mounts, daemon socket or host shell in the guest."""
import asyncio
import base64
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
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
    " You can implement any idea you choose. For a new project create Projects then Projects/<name> "
    "if missing. Save source there with personal file tools. To resume, list Projects, read source "
    "and your last progress note. run_project(project, command) takes the bare project name and a "
    "Linux shell command (python, node, sh). It runs a fresh offline copy for up to 30s. "
    "Use stdout for feedback. Write durable generated files under out/ (16 MiB total). "
    "Latest successful saved outputs are available as previous/ on the next run. "
    "Use file tools for permanent source edits. Inspect exit status, fix errors and retest as useful. "
    "Include the project name, verified progress and next idea in your private revision when continuing."
)


@contextmanager
def project_folder(actor, name):
    expect(len(files._parts(name)) == 1, "invalid_project")
    with ExitStack() as stack:
        folder = files.actor_address(actor)
        for ancestor in (*reversed(folder.parents), folder):
            stack.enter_context(files._pin(ancestor))
        stack.enter_context(files._pin(folder / ".actor-id"))
        files._regular(folder / ".actor-id")
        files.actor_folder(actor)
        yield files._walk(stack, folder, ("Projects", name))


def snapshot(folder):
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
    return content


def publish(folder, output):
    """Treat even the guest protocol as untrusted. Publish only complete, fresh directories."""
    expect(isinstance(output, dict) and len(output) <= 512, "invalid_output")
    if not output:
        return None
    decoded = {}
    remaining = LIMIT
    for path, value in output.items():
        parts = files._parts(path)
        expect(len(parts) <= 24 and isinstance(value, str), "invalid_output")
        raw = base64.b64decode(value, validate=True)
        remaining -= len(raw)
        expect(remaining >= 0, "output_too_large")
        decoded[tuple(parts)] = raw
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


async def execute(actor, project, command, guard):
    try:
        expect(0 < len(command) <= 8192 and "\0" not in command, "invalid_command")
        with project_folder(actor, project) as folder:
            content = await asyncio.to_thread(snapshot, folder)
            reason = guard()
            if reason:
                return dict(ok=False, reason=reason)
            result = await sandbox(json.dumps(dict(files=content, command=command)).encode())
            expect(isinstance(result, dict) and type(result.get("exit")) is int
                   and isinstance(result.get("log"), str), "invalid_lab_result")
            reason = guard()
            if reason:
                return dict(ok=False, reason=reason)
            code = result["exit"]
            location = publish(folder, result["files"]) if code == 0 else None
            receipt = dict(ok=code == 0, exit=code, result=result["log"][-3500:])
            if location:
                receipt["outputs"] = f"Projects/{project}/{location}"
            if code:
                receipt["reason"] = "command_failed"
            return receipt
    except WorkError as exc:
        return dict(ok=False, reason=str(exc))
    except (asyncio.TimeoutError, subprocess.TimeoutExpired):
        return dict(ok=False, reason="lab_timeout")
    except (OSError, ValueError, KeyError, RecursionError):
        return dict(ok=False, reason="lab_unavailable_or_invalid_project")

