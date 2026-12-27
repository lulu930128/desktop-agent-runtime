"""ENG-20261216-MCP-L4. Local launch selection for the five independent owners."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import os

ROOT = Path(__file__).resolve().parents[1]
SERVICE_ROOT = Path("C:/GPT_MCPtool")
SELECTION = Path("local_state/mcp_services_mode")
MODE_ENV = "KURO_DESKTOP_MCP_MODE"
PROJECTS = {
    "kuro-web": "web_research",
    "document-parser": "document_parser",
    "media-parser": "media_parser",
    "kuro-mail": "mail_service",
    "kuro-schedule": "calendar_service",
}
PARSERS = {"document-parser": "parse_document", "media-parser": "parse_media"}
MAIL_BOOT_FILES = (
    "kuro_dpapi.py", "mail_poller.py", "mail_revision.py", "mail_status_handoff.py",
    "mail_tools_server.py", "mail_work_handoff.py", "owner_outcome.py",
)


def mode(root: Path) -> str:
    try:
        value = (root / SELECTION).read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return "legacy"
    if value not in {"split", "legacy"}:
        raise ValueError("invalid_desktop_mcp_mode")
    return value


def command(owner, script="server.py"):
    directory = SERVICE_ROOT / PROJECTS[owner]
    return str(directory / ".venv/Scripts/python.exe"), str(directory / script)


def role_servers(uid, servers, selected):
    if selected == "split" and uid in {"kuro_01", "yumi_01"} and "kuro-web" in servers:
        return list(dict.fromkeys([*servers, *PARSERS]))
    return servers


def mail_private_dir(llm):
    # Keep the same directory (and OS lock) as the existing Mail producer.
    value = os.environ.get("KURO_GMAIL_PRIVATE_DIR")
    if value:
        path = Path(os.path.expandvars(value)).expanduser()
        return str((llm.parent / path).resolve())
    return str(llm / "private/gmail")


def mail_stamp(hash_file=None):
    # Framing and basenames are the poller's mail_revision.source_revision contract.
    folder = SERVICE_ROOT / PROJECTS["kuro-mail"]
    digest = hashlib.sha256()
    for name in MAIL_BOOT_FILES:
        file_hash = hash_file(folder / name) if hash_file else hashlib.sha256((folder / name).read_bytes()).hexdigest()
        digest.update(f"{name}\0{file_hash}\n".encode())
    return digest.hexdigest()[:16]


def missing_entries():
    missing = []
    for owner, project in PROJECTS.items():
        files = list(map(Path, command(owner)))
        folder = SERVICE_ROOT / project
        if owner in PARSERS:
            files.append(folder / "bridge_api.py")
        elif owner == "kuro-mail":
            files.extend(folder / name for name in (*MAIL_BOOT_FILES, "mail_message_reader.py"))
        missing.extend(str(file) for file in files if not file.is_file())
    return missing


def select(root, selected):
    from .runtime_conf import replace_generated
    if selected == "split":
        missing = missing_entries()
        if missing:
            raise ValueError("Missing service entries:\n" + "\n".join(missing))
    elif selected != "legacy":
        raise ValueError("invalid_desktop_mcp_mode")
    replace_generated(root / SELECTION, (selected + "\n").encode("ascii"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "split", "legacy"))
    action = parser.parse_args().action
    if action != "status":
        select(ROOT, action)
    print("selection =", mode(ROOT))
    for path in missing_entries():
        print("missing", path)


if __name__ == "__main__":
    main()
