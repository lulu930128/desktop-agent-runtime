"""Comparable startup inputs for the existing desktop processes.

Snapshots attest to files present at process startup. They are distinct from
the effective per-session engine, persona and policy reported by the consumer.
No paths, settings, personal state or file contents leave the process.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import time

from .memory_profiles import FILES, PROFILES, configure_memory_profiles

STARTUP = ("launcher", "qtBundle", "core", "conversation", "profiles", "tools",
           "retrieval", "bridge", "pet", "presentation", "mail")
_TEXT = {".md", ".txt", ".yaml", ".yml", ".json", ".jsonl", ".py"}


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _files(folder, suffixes):
    if not folder.exists():
        return
    # Path.rglob can silently swallow an access error. An incomplete inventory
    # must never pass as proof of adoption.
    def fail(error):
        raise error

    for parent, _, files in os.walk(folder, onerror=fail):
        for name in files:
            if os.path.splitext(name)[1].lower() in suffixes:
                yield Path(parent) / name


if os.name == "nt":
    import ctypes
    import msvcrt

    _kernel = ctypes.WinDLL("kernel32")


def _stamp_for_cache(handle):
    """Only reuse a digest with the native NTFS change time, never mtime alone."""
    if os.name != "nt":
        return None
    native = ctypes.c_void_p(msvcrt.get_osfhandle(handle.fileno()))
    fs = ctypes.create_unicode_buffer(32)
    if not _kernel.GetVolumeInformationByHandleW(native, None, 0, None, None, None, fs, len(fs)) or fs.value != "NTFS":
        return None
    basic = (ctypes.c_longlong * 5)()  # FILE_BASIC_INFO, including 100ns ChangeTime
    if not _kernel.GetFileInformationByHandleEx(native, 0, basic, ctypes.sizeof(basic)):
        return None
    now = ctypes.c_longlong()
    _kernel.GetSystemTimeAsFileTime(ctypes.byref(now))
    if not 0 < basic[3] < now.value:
        return None  # same clock tick, or unsupported change attribution
    info = os.fstat(handle.fileno())
    return info.st_dev, info.st_ino, info.st_size, basic[0], basic[2], basic[3]


class _Scan:
    """One inventory. Share content work, never group framing or startup evidence."""
    def __init__(self, cache):
        self.previous = cache
        self.next = {}
        self.values = {}
        self.sources = {}
        self.parsed = {}
        self.stats = {}

    def source(self, path):
        if path not in self.sources:
            data = path.read_bytes()
            self.stats["bytes"] += len(data)
            self.sources[path] = data
        return self.sources[path]

    def yaml(self, path):
        import yaml
        if path not in self.parsed:
            data = self.source(path)
            start = time.perf_counter()
            self.parsed[path] = yaml.safe_load(data.decode("utf-8-sig"))
            self.stats["yamlMs"] += (time.perf_counter() - start) * 1000
        return self.parsed[path]

    def file_hash(self, path):
        self.stats["files"] += 1
        if path in self.values:
            self.stats["shared"] += 1
            return self.values[path]
        if path.name in ("kuro_launcher.settings.yaml", "qt_web_release.py") or path in self.sources:
            data = self.source(path)
            if path.name == "kuro_launcher.settings.yaml":
                data = _settings_bytes(path, self)
            start = time.perf_counter()
            value = _hash(data)
            self.stats["hashMs"] += (time.perf_counter() - start) * 1000
        else:
            with path.open("rb") as handle:
                stamp = _stamp_for_cache(handle) if self.previous is not None else None
                prior = self.previous.get(path) if stamp else None
                if prior and prior[0] == stamp:
                    self.stats["hits"] += 1
                    value = prior[1]
                else:
                    digest = hashlib.sha256()
                    while chunk := handle.read(1024 * 1024):
                        self.stats["bytes"] += len(chunk)
                        start = time.perf_counter()
                        digest.update(chunk)
                        self.stats["hashMs"] += (time.perf_counter() - start) * 1000
                    value = digest.hexdigest()
                    if stamp and _stamp_for_cache(handle) != stamp:
                        raise OSError("revision_input_changed")
                if stamp:
                    self.next[path] = stamp, value
        self.values[path] = value
        return value


def _settings_bytes(path, scan):
    import yaml
    try:
        obj = scan.yaml(path)
        if isinstance(obj, dict):
            obj = obj.copy()
            obj.pop("pet_enabled", None)
            obj.pop("chat_speech", None)
            obj.pop("voice_controls", None)
            return json.dumps(obj, sort_keys=True, default=str).encode()
    except (yaml.YAMLError, ValueError, TypeError, RecursionError):
        pass
    return scan.source(path).decode("utf-8-sig").encode()


# The workspace writer publishes only these files under its generated ID.
# Leave legacy projects, unknown files and pronunciation under their owners.
_WORKSPACE = re.compile(
    r"(user-[0-9a-f]{32})/(?:project\.yaml|(?:pending|retired)-[0-9a-f]{32}\.yaml|"
    r"revision-\d+-[0-9a-f]{32}/(?:project|tool|response_style)_prompt\.md)"
)


def _profile_yaml(path, scan):
    import yaml
    try:
        data = scan.source(path)
        key = ("profile", path)
        digest = _hash(data)
        previous = scan.previous.get(key) if scan.previous is not None else None
        if previous and previous[0] == digest:
            scan.next[key] = previous
            scan.stats["yamlHits"] += 1
            return previous[1]
        raw = scan.yaml(path)
    except FileNotFoundError:
        return {}
    except (yaml.YAMLError, RecursionError) as exc:
        raise ValueError("profile_inventory_unavailable") from exc
    # Keep only startup selectors in memory. Never retain credentials or prompts.
    section, fields = (("startup_profile", ("project",)) if path.name == "kuro_launcher.settings.yaml"
                       else ("character_config", ("default_project_id", "active_project_id",
                                                  "project_prompt_path", "tool_prompt_path",
                                                  "response_style_prompt_path")))
    config = raw.get(section) if isinstance(raw, dict) else None
    if not isinstance(config, dict):
        return {section: config}
    selected = {section: {k: config[k] for k in fields if k in config}}
    scan.next[key] = digest, selected
    return selected


def _startup_project_files(root, scan):
    """The Launcher can also use a workspace project as a startup profile."""
    from .project_manager import list_project_definitions, profile_key

    llm = root / "Open-LLM-VTuber"
    config = _profile_yaml(root / "kuro_launcher.settings.yaml", scan)
    startup = config.get("startup_profile") or {}
    if not isinstance(startup, dict):
        raise ValueError("startup_profile_invalid")
    token = profile_key(str(startup.get("project") or ""))
    definitions = list_project_definitions(root / "projects", read_yaml=scan.yaml)
    selected = next((d for d in definitions if token and token in {
        profile_key(d.path.parent.name), profile_key(d.project_id), profile_key(d.display_name)}), None)
    roles = list((llm / "characters").glob("*.yaml"))
    ids = {profile_key(selected.project_id)} if selected else set()
    available = {profile_key(d.project_id) for d in definitions}
    needs_fallback = False
    paths = set()
    for file in [*roles, llm / "configs/conf.yaml", llm / "conf.yaml"]:
        role = _profile_yaml(file, scan).get("character_config") or {}
        if not isinstance(role, dict):
            raise ValueError("character_profile_invalid")
        if file in roles and profile_key(str(role.get("default_project_id") or "")) not in available:
            needs_fallback = True
        for field in ("default_project_id", "active_project_id"):
            if role.get(field):
                ids.add(profile_key(str(role[field])))
        for field in ("project_prompt_path", "tool_prompt_path", "response_style_prompt_path"):
            if role.get(field):
                if not isinstance(role[field], str):
                    raise ValueError("profile_path_invalid")
                path = Path(role[field])
                paths.update((base / path).resolve() for base in (root, llm, file.parent))
    if needs_fallback and not selected and definitions:
        # Qt's last resort when there is no matching startup or role default.
        ids.add(profile_key(definitions[0].project_id))
    for definition in definitions:
        prompts = {definition.project_prompt_path, definition.tool_prompt_path,
                   definition.response_style_prompt_path}
        if (profile_key(definition.project_id) in ids
                or not re.fullmatch(r"user-[0-9a-f]{32}", definition.path.parent.name)):
            paths.add(definition.path)
            paths.update(path for path in prompts if path)
    return paths


def _project_inputs(root, scan):
    projects = root / "projects"
    boot_files = None
    for path in _files(projects, _TEXT):
        if path.name == "tts_pronunciation.json":
            continue
        if _WORKSPACE.fullmatch(path.relative_to(projects).as_posix()):
            if boot_files is None:
                boot_files = _startup_project_files(root, scan)
            if path.resolve() not in boot_files:
                continue
        yield path


def _inputs(root, owner, scan):
    llm = root / "Open-LLM-VTuber"
    if owner == "launcher":
        yield from _files(root / "kuro_launcher", {".py"})
        yield root / "launcher_qt.py"
        yield root / "kuro_launcher.settings.yaml"
        yield root / "kuro_dpapi.py"
    elif owner == "qtBundle":
        pin = root / "kuro_launcher/qt_web_release.py"
        if pin.is_file():
            from .qt_web_release import disk_fingerprint
            bundle = root / "assets/qt-owner" / disk_fingerprint(scan.source(pin))
            yield from _files(bundle, {".html", ".js", ".css", ".json"})
    elif owner == "core":
        yield root / "kuro_core_service.py"
        yield root / "kuro_dpapi.py"
        yield from _files(root / "kuro_core", {".py"})
        yield from _files(llm / "src/open_llm_vtuber/mcpp", {".py"})
    elif owner == "conversation":
        yield llm / "run_server.py"
        yield llm / "pyproject.toml"
        yield from _files(llm / "src/open_llm_vtuber", {".py"})
        yield from _files(llm / "upgrade_codes", {".py"})
    elif owner == "profiles":
        yield from _project_inputs(root, scan)
        for path in (llm / "prompts", llm / "characters"):
            for item in _files(path, _TEXT):
                if item.name != "tts_pronunciation.json":
                    yield item
        yield root / "desktop_agents.yaml"
        for path in ("configs/conf.yaml", "conf.yaml", "conversation_strategies.json"):
            yield llm / path
    elif owner == "mail":
        yield root / "kuro_dpapi.py"
        for name in ("mail_poller", "mail_tools_server", "mail_status_handoff",
                     "mail_work_handoff", "owner_outcome"):
            yield llm / "local_mcp" / (name + ".py")
    elif owner == "tools":
        yield from _files(llm / "local_mcp", {".py"})
        yield llm / "tool_catalog.json"
        yield llm / "mcp_servers.json"
    elif owner == "pet":
        yield root / "pet-electron/package.json"
        yield from _files(root / "pet-electron/src", {".js", ".ico"})
        yield from _files(root / "pet-electron/renderer-dist", {".js", ".css", ".html", ".vert", ".frag"})
    elif owner == "presentation":
        yield llm / "model_dict.json"
        yield from _files(llm / "live2d-models", {".json", ".moc3", ".png", ".jpg", ".webp"})
    elif owner == "pronunciation":
        yield root / "tts_pronunciation.json"
        yield llm / "tts_pronunciation.json"
        yield from (p for p in _files(root / "projects", {".json"}) if p.name == "tts_pronunciation.json")
    else:
        raise ValueError("unknown_revision_group")


def _group(root, owner, scan, mcp_mode=None):
    from . import split_services
    split = owner in ("mail", "tools") and mcp_mode == "split"
    if split and owner == "mail":
        return split_services.mail_stamp(scan.file_hash)
    if owner == "bridge":
        path = root / "bridges/deeplx_bridge.py"
        return scan.file_hash(path)[:16] if path.is_file() else _hash(b"")[:16]
    if owner == "retrieval":
        env = {k: os.environ[k] for k in PROFILES if k in os.environ}
        configure_memory_profiles(env, root / "Open-LLM-VTuber")
        entries = {key + "/" + str(Path(env[key]).resolve()) + "/" + name: Path(env[key]) / name
                   for key in PROFILES if env.get(key) for name in FILES}
    else:
        entries = {p.relative_to(root).as_posix(): p for p in _inputs(root, owner, scan)}
    if owner == "tools" and split:
        if split_services.missing_entries():
            raise ValueError("split_service_entry_missing")
        moved = {"web_tools_server", "web_fetch", "web_evidence", "schedule_tools_server",
                 "mail_tools_server", "mail_work_handoff", "mail_status_handoff", "mail_poller",
                 "mail_message_reader", "owner_outcome"}
        entries = {name: path for name, path in entries.items()
                   if path.parent != root / "Open-LLM-VTuber/local_mcp" or path.stem not in moved}
        # Only installed service source and entry points. Inbox, state, caches
        # and credentials are outside the fingerprint.
        for project in (*split_services.PROJECTS.values(), "personal_workspace"):
            directory = split_services.SERVICE_ROOT / project
            if not directory.exists():
                continue  # personal_workspace is optional
            sources = (p for p in directory.iterdir() if p.suffix.lower() == ".py")
            for path in (*sources, directory / "requirements.txt", directory / ".venv/Scripts/python.exe"):
                if not path.name.startswith(("test_", "verify_")) and path.name != "smoke.py":
                    entries["split/" + project + "/" + path.relative_to(directory).as_posix()] = path
    def values():
        for name, path in sorted(entries.items()):
            try:
                yield name, scan.file_hash(path)
            except FileNotFoundError:
                continue

    return group_digest(values())


def group_digest(entries):
    """Frame sorted relative names and SHA-256 values for a single owner."""
    digest = hashlib.sha256()
    for name, value in entries:
        digest.update(name.encode() + b"\0" + value.encode() + b"\n")
    return digest.hexdigest()[:16]


def inventory(root: Path, groups=STARTUP, *, mcp_mode=None, cache=None, metrics=None) -> dict:
    """Default is a full read. Only the periodic worker passes its private cache."""
    result = {}
    scan = _Scan(cache)
    for owner in groups:
        start = time.perf_counter()
        scan.stats = dict(files=0, shared=0, hits=0, yamlHits=0, bytes=0, hashMs=0., yamlMs=0.)
        try:
            if owner in ("mail", "tools") and mcp_mode is None:
                from .split_services import mode
                mcp_mode = mode(root)
            result[owner] = _group(root, owner, scan, mcp_mode)
        except (OSError, ValueError):
            result[owner] = None
        if metrics is not None:
            metrics[owner] = dict(scan.stats, elapsedMs=(time.perf_counter() - start) * 1000)
    if cache is not None:
        cache.clear()
        cache.update(scan.next)
    return result


def revision(values):
    return _hash(json.dumps(values, sort_keys=True).encode())[:16]


def source_revision(root: Path) -> str:
    return revision(inventory(root))


def hot_settings(root):
    from .config import read_chat_speech_settings, _voice_snapshot

    values = inventory(root, ("pronunciation",))
    try:
        raw = (root / "Open-LLM-VTuber/tool_policy.json").read_text(encoding="utf-8")
        values["policy"] = _hash(json.dumps(json.loads(raw), sort_keys=True, allow_nan=False).encode())[:16]
    except (OSError, ValueError, RecursionError):
        values["policy"] = None
    try:
        values["chatSpeech"] = read_chat_speech_settings(root / "kuro_launcher.settings.yaml")["revision"][:16]
    except (OSError, ValueError):
        values["chatSpeech"] = None
    try:
        values["voiceControls"] = _voice_snapshot((root / "kuro_launcher.settings.yaml").read_bytes())["revision"][:16]
    except (OSError, ValueError):
        values["voiceControls"] = None
    return values

def _stamp(value):
    return value[:16] if isinstance(value, str) and re.fullmatch("[0-9a-f]{16,64}", value) else None


def _label(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w.:-]+(?:/[\w.:-]+)?", value):
        return None
    if re.search(r"\bsk-|^[a-z]:[/\\]", value, re.I):
        return None
    return value


def _local_proof(actor):
    evidence = actor.get("local_evidence")
    if actor.get("local_only") is not True or not isinstance(evidence, dict):
        return None
    state = evidence.get("state")
    if state not in ("pending", "unverified", "in_process", "loopback", "ollama_catalog"):
        return None
    return dict(state=state, digest=_stamp(evidence.get("digest")))


def _session(actor):
    from .agent_profiles import profile_issue
    persona = actor.get("persona") or {}
    return {
        "id": _label(actor.get("agent_id")), "status": _label(actor.get("status")), "issue": profile_issue(actor),
        "model": _label(actor.get("model")), "provider": _label(actor.get("provider")),
        "engine": _label(actor.get("engine")), "thinking": _label(actor.get("thinking")),
        "voice": _label(actor.get("voice")), "live2d": _label(actor.get("live2d")),
        "project": _label(actor.get("project")), "mcp": actor.get("use_mcpp") is True,
        "silent": actor.get("silent") is True, "localOnly": actor.get("local_only") is True,
        "localEvidence": _local_proof(actor),
        "persona": _stamp(persona.get("content_digest")),
        "system": _stamp(persona.get("agent_system_digest")),
        "policy": _stamp(actor.get("policy_revision")), "lastChatSpeech": _stamp(actor.get("last_chat_speech")),
    }


def adoption(initial, disk, *, llm, core, pet, bridge, mail=None, disabled=()):
    """Compare each verified child's own startup sample with the current checkout."""
    observed = {"launcher": initial.get("launcher"), "qtBundle": initial.get("qtBundle"), "mail": mail,
                "bridge": bridge.get("revision") if bridge.get("ownership") == "owned" else None}
    for report, key, owners in (
        (llm, "boot_inputs", ("conversation", "profiles", "tools", "retrieval")),
        (core, "bootInputs", ("core",)), (pet, "bootInputs", ("pet", "presentation")),
    ):
        stamps = report.get(key)
        if isinstance(stamps, dict):
            observed.update({name: stamps.get(name) for name in owners})
    owners = {}
    for name in STARTUP:
        boot, now = _stamp(observed.get(name)), disk.get(name)
        if name in disabled:
            state = "inactive"
        elif name == "bridge" and bridge.get("ownership") == "unowned":
            state = "external"
        elif not boot or not now:
            state = "unknown"
        else:
            state = "match" if boot == now else "changed"
        owners[name] = dict(boot=boot, disk=now, state=state)

    changed = [name for name in STARTUP if initial.get(name) != disk.get(name)]
    states = {info["state"] for info in owners.values()}
    if changed or "changed" in states:
        state = "pending"
    elif "unknown" in states or None in disk.values():
        state = "unverified"
    else:
        state = "aligned"
    models = llm.get("history_retrieval") or {}
    retrieval = {}
    for name in ("encoder", "reranker"):
        item = models.get(name) or {}
        retrieval[name] = dict(state=_label(item.get("state")), revision=_stamp(item.get("revision")))
    sessions = [_session(row) for row in llm.get("agents", []) if isinstance(row, dict)]
    return dict(state=state, owners=owners, diskRevision=revision(disk),
                changedSinceLaunch=changed, retrieval=retrieval, sessions=sessions, sessionCount=len(sessions))
