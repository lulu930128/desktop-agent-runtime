"""Local Windows desktop transport. No listener, controller or settings loaded by import."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import time
from contextlib import closing, contextmanager

import pywintypes
import win32com.client
import win32api
import win32event
import win32file
import win32pipe
import win32process
import win32security
import win32ts

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ROOT / "kuro_launcher.settings.yaml"
SESSION = win32ts.ProcessIdToSessionId(os.getpid())
INSTANCE = r"Local\KuroDesktopAgentLauncher"
PIPE = f"KuroDesktop.v1.{SESSION}." + hashlib.sha256(str(ROOT).lower().encode()).hexdigest()[:20]
LIMIT = 16384
ACTIONS = {"status", "start", "stop", "show", "hide", "pet-start", "pet-stop"}


class Refused(RuntimeError):
    """Only fixed, public reason codes may be passed here."""


def user(pid):
    with closing(win32api.OpenProcess(0x1000, False, pid)) as process:
        with closing(win32security.OpenProcessToken(process, 8)) as token:
            return win32security.GetTokenInformation(token, win32security.TokenUser)[0]


def check_desktop():
    shell = ctypes.windll.user32.GetShellWindow()
    if not SESSION or not shell:
        raise Refused("no_interactive_desktop")
    pid = win32process.GetWindowThreadProcessId(shell)[1]
    if win32ts.ProcessIdToSessionId(pid) != SESSION or user(pid) != user(os.getpid()):
        raise Refused("desktop_identity_mismatch")


def instance_present():
    try:
        win32event.OpenMutex(0x100000, False, INSTANCE).Close()
        return True
    except pywintypes.error as exc:
        if exc.winerror == 2:
            return False
        raise


def remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError
    return left


@contextmanager
def exclusive(deadline):
    # Span the no-owner gap of restart. Status never waits on this mutex.
    with closing(win32event.CreateMutex(None, False, INSTANCE + "Command")) as handle:
        if win32event.WaitForSingleObject(handle, min(int(remaining(deadline)*1000), 0xfffffffe)) not in (0, 128):
            raise TimeoutError
        try:
            yield
        finally:
            win32event.ReleaseMutex(handle)


def frame(value):
    data = json.dumps(value, allow_nan=False).encode() + b"\n"
    if len(data) > LIMIT:
        raise Refused("frame_too_large")
    return data


def exchange(pid, action, operation, deadline):
    """One request per connection. Never replay a write after an ambiguous disconnect."""
    remaining(deadline)
    with closing(win32file.CreateFile(r"\\.\pipe" + "\\" + PIPE, 0xc0000000, 0, None, 3, 0, None)) as pipe:
        if win32pipe.GetNamedPipeServerProcessId(pipe) != pid or user(pid) != user(os.getpid()):
            raise Refused("pipe_owner_mismatch")
        win32file.WriteFile(pipe, frame(dict(v=1, action=action, id=operation, deadline=deadline)))
        data = b""
        while b"\n" not in data:
            remaining(deadline)
            size = win32pipe.PeekNamedPipe(pipe, 0)[1]
            if not size:
                time.sleep(.02)
                continue
            if len(data) + size > LIMIT:
                raise Refused("frame_too_large")
            data += win32file.ReadFile(pipe, size)[1]
        reply = json.loads(data)
        if (reply.get("v"), reply.get("id"), reply.get("pid"), reply.get("session")) != (1, operation, pid, SESSION):
            raise Refused("receipt_mismatch")
        return reply



PYTHON = ROOT / "envs/kuro-llm310/pythonw.exe"
EXIT_RECORD = ROOT / "local_state/desktop-exit.json"


def process_rows(wmi):
    return {int(p.ProcessId): (int(p.ParentProcessId), p.CreationDate)
            for p in wmi.ExecQuery("SELECT ProcessId,ParentProcessId,CreationDate FROM Win32_Process")}


def inventory():
    # Ask WMI to match command names in place. Never return command lines.
    wmi = win32com.client.GetObject("winmgmts:")
    rows = process_rows(wmi)
    owners, services = [], []
    fields = "ProcessId,SessionId,ExecutablePath"
    for p in wmi.ExecQuery(f"SELECT {fields} FROM Win32_Process WHERE "
                           "(Name='pythonw.exe' OR Name='python.exe') AND CommandLine LIKE '%launcher_qt.py%'"):
        if not p.ExecutablePath or Path(p.ExecutablePath).parent != PYTHON.parent:
            continue
        if p.SessionId != SESSION:
            raise Refused("other_session")
        owners.append(int(p.ProcessId))
    for p in wmi.ExecQuery(f"SELECT {fields} FROM Win32_Process WHERE Name='electron.exe' OR "
                           "(Name='python.exe' AND (CommandLine LIKE '%run_server.py%' OR "
                           "CommandLine LIKE '%kuro_core_service.py%' OR CommandLine LIKE '%mail_poller.py%' "
                           "OR CommandLine LIKE '%deeplx_bridge:app%'))"):
        if p.ExecutablePath and Path(p.ExecutablePath).is_relative_to(ROOT):
            services.append(int(p.ProcessId))
    if len(owners) > 1:
        raise Refused("multiple_owners")
    return next(iter(owners), None), rows, services


def tree(rows, pid):
    ids = {pid}
    while True:
        more = {p for p, (parent, born) in rows.items() if parent in ids and parent in rows
                and born >= rows[parent][1]} - ids
        if not more:
            return {p: rows[p][1] for p in ids if p in rows}
        ids.update(more)


def pending_exit(rows):
    if not EXIT_RECORD.exists():
        return []
    tracked = json.loads(EXIT_RECORD.read_text(encoding="utf-8"))["tracked"]
    return [int(p) for p, born in tracked.items() if int(p) in rows and rows[int(p)][1] == born]


def record_exit(controller, operation):
    """Called under the lifecycle lock after any in-flight start, before losing handles."""
    import pythoncom
    pythoncom.CoInitialize()
    try:
        wmi = win32com.client.GetObject("winmgmts:")
        pid = os.getpid()
        rows = process_rows(wmi)
        roots = [int(p.ProcessId) for p in wmi.ExecQuery(
            f"SELECT ProcessId FROM Win32_Process WHERE ParentProcessId={pid} AND Name='QtWebEngineProcess.exe'")]
        for proc in (controller.proc_llm, controller.proc_bridge, controller.proc_tts,
                     controller.core_runtime.proc, controller.mail_poller_runtime.proc,
                     controller.proc_pet_electron):
            child = getattr(proc, "popen", proc)
            if child and child.poll() is None:
                roots.append(child.pid)
        tracked = {p: rows[p][1] for p in pending_exit(rows)}
        tracked[pid] = rows[pid][1]
        for child in roots:
            if child in rows and rows[child][0] == pid:
                tracked.update(tree(rows, child))
        EXIT_RECORD.parent.mkdir(exist_ok=True)
        temp = EXIT_RECORD.with_suffix(".tmp")
        temp.write_text(json.dumps(dict(boot=controller.lifecycle.boot_id, operation=operation, tracked=tracked)), encoding="utf-8")
        os.replace(temp, EXIT_RECORD)
        return tracked
    finally:
        pythoncom.CoUninitialize()
