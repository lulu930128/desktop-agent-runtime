"""Text files owned by the current actor. Paths on the wire are actor-relative."""
from contextlib import ExitStack, contextmanager
import ctypes
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile

from kuro_launcher.agent_work_contract import SPACE_ACTORS
from .exploration import _plain, actor_address, actor_folder
from .records import WorkError


def _parts(address, *, root=False, mutate=False):
    if root and address == "":
        return ()
    parts = address.replace("\\", "/").split("/")
    for name in parts:
        if (not name or name.startswith(".") or name.endswith((" ", "."))
                or re.search(r'[<>:"|?*~\x00-\x1f]', name)
                or PureWindowsPath(name).is_reserved()
                or name.split(".")[0].upper().rstrip() in {"CONIN$", "CONOUT$"}):
            raise WorkError("invalid_personal_path")
    if mutate and (re.fullmatch("[a-fA-F0-9]{32}", parts[0])
                   or (len(parts) == 1 and parts[0].casefold() == "calendar")):
        raise WorkError("protected_personal_path")
    return parts


def revision_reference(actor, address):
    """Recognize the stored display address without aliasing arbitrary paths."""
    parts = address.replace("\\", "/").split("/")
    if (len(parts) != 3 or parts[0].casefold() not in {v.casefold() for v in SPACE_ACTORS.values()}
            or not re.fullmatch("[a-f0-9]{32}", parts[1])
            or not re.fullmatch(r"[a-f0-9]{32}\.md", parts[2])):
        return None
    if parts[0].casefold() != SPACE_ACTORS[actor].casefold():
        raise WorkError("personal_actor_mismatch")
    return "/".join(parts[1:])


@contextmanager
def _pin(path):
    # Windows opens reparse points themselves and denies rename/delete while
    # the handle is alive. Keep each verified ancestor pinned through the I/O.
    if os.name != "nt":
        raise WorkError("personal_files_require_windows")
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_handle = kernel.CreateFileW
    open_handle.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    open_handle.restype = wintypes.HANDLE
    handle = open_handle(str(path), 0x80, 3, None, 3, 0x02200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        _plain(path)
        if path.resolve(strict=True) != path:
            raise WorkError("invalid_personal_path")
        yield path
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def _regular(path):
    info = _plain(path).stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise WorkError("personal_file_unavailable")


def _walk(stack, parent, parts):
    for name in parts:
        parent = stack.enter_context(_pin(parent / name))
        if not parent.is_dir():
            raise WorkError("personal_directory_unavailable")
    return parent


def pin_actor(stack, actor):
    folder = actor_address(actor)
    for parent in (*reversed(folder.parents), folder):
        stack.enter_context(_pin(parent))
    marker = folder / ".actor-id"
    stack.enter_context(_pin(marker))
    _regular(marker)
    return actor_folder(actor)


def _write_new(path, content):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".personal-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        Path(name).rename(path)  # Windows rename fails if the destination exists.
    finally:
        Path(name).unlink(missing_ok=True)


def operate(actor, action, address="", *, content="", destination="", max_bytes=None):
    parts = _parts(address, root=action == "list", mutate=action in {"mkdir", "save", "move"})
    try:
        with ExitStack() as stack:
            folder = pin_actor(stack, actor)
            parent = _walk(stack, folder, parts[:-1])
            path = parent / parts[-1] if parts else folder
            if action == "list":
                stack.enter_context(_pin(path))
                entries = []
                for item in path.iterdir():
                    try:
                        _parts(item.name)
                        info = item.lstat()
                        if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            kind = "folder"
                        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                            kind = "file"
                        else:
                            continue
                        entries.append(dict(name=item.name, kind=kind))
                    except (ValueError, WorkError, FileNotFoundError):
                        continue
                return {"entries": sorted(entries, key=lambda entry: entry["name"].casefold())}
            if action == "read":
                stack.enter_context(_pin(path))
                _regular(path)
                if max_bytes is not None:
                    with path.open("rb") as stream:
                        data = stream.read(max_bytes + 1)
                    if len(data) > max_bytes:
                        raise WorkError("preview_too_large")
                    return {"text": data.decode("utf-8-sig")}
                return {"text": path.read_bytes().decode("utf-8")}
            if action == "mkdir":
                path.mkdir()
            elif action == "save":
                _write_new(path, content)
            elif action == "move":
                target = _parts(destination, mutate=True)
                target_parent = _walk(stack, folder, target[:-1])
                _plain(path)
                if path.resolve(strict=True) != path:
                    raise WorkError("invalid_personal_path")
                if not path.is_dir():
                    _regular(path)
                path.rename(target_parent / target[-1])
                parts = target
            else:
                raise WorkError("invalid_personal_action")
            return {"path": "/".join(parts)}
    except FileExistsError:
        raise WorkError("personal_destination_exists") from None
    except (OSError, UnicodeError):
        raise WorkError("personal_path_unavailable") from None
