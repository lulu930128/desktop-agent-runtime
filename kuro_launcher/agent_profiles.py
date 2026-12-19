"""Desktop role bindings. No model keys, tool grants or renderer input here."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
from urllib.parse import urlsplit

from .utils import read_yaml_file


@dataclass(frozen=True)
class DesktopAgent:
    uid: str
    aliases: tuple[str, ...] = ()
    model: str = ""
    local_only: bool = False
    headless: bool = False
    silent: bool = False


def read_agents(root: Path) -> dict[str, DesktopAgent]:
    path = root / "desktop_agents.yaml"
    if not path.exists():
        return {}
    doc = read_yaml_file(path)
    if doc.get("version") != 1 or not isinstance(doc.get("agents"), list):
        raise ValueError("desktop_agents_schema")
    agents = {}
    names = set()
    for row in doc["agents"]:
        if not isinstance(row, dict) or set(row) - {"id", "aliases", "model", "local_only", "headless", "silent"}:
            raise ValueError("desktop_agent_fields")
        uid = row.get("id")
        if not isinstance(uid, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", uid):
            raise ValueError("desktop_agent_id")
        if uid.casefold() in {name.casefold() for name in agents}:
            raise ValueError("duplicate_desktop_agent")
        aliases = row.get("aliases", [])
        if not isinstance(aliases, list) or not isinstance(row.get("model", ""), str):
            raise ValueError("desktop_agent_options")
        for alias in aliases:
            if not isinstance(alias, str) or not alias.strip() or alias.casefold() in names:
                raise ValueError("desktop_agent_alias")
            names.add(alias.casefold())
        flags = {key: row.get(key, False) for key in ("local_only", "headless", "silent")}
        if any(type(value) is not bool for value in flags.values()):
            raise ValueError("desktop_agent_flags")
        agents[uid] = DesktopAgent(uid, tuple(aliases), row.get("model", ""), **flags)
    return agents


def validate_local_provider(provider, config):
    """Check both at configuration generation and at the effective model boundary."""
    if provider == "llama_cpp_llm" and config.get("model_path"):
        return
    if provider not in {"openai_compatible_llm", "lmstudio_llm", "ollama_llm"}:
        raise ValueError("local_agent_provider_required")
    model = config.get("model")
    if not isinstance(model, str) or not model.strip() or model.strip() != model:
        raise ValueError("local_agent_model_required")
    if model.casefold().endswith(("-cloud", ":cloud")):
        raise ValueError("local_agent_cloud_model")
    endpoint = urlsplit(str(config.get("base_url") or ""))
    if (endpoint.scheme not in {"http", "https"} or endpoint.hostname not in {"127.0.0.1", "::1"}
            or endpoint.username is not None or endpoint.password is not None
            or endpoint.query or endpoint.fragment):
        raise ValueError("local_agent_loopback_required")


def voice_defaults(cfg, role):
    """Old desktop profiles inherit the base speed even when the model differs."""
    from .runtime_conf import find_base_conf
    from .utils import deep_merge
    if role not in dict(cfg.voice_ids):
        raise ValueError("unknown_voice_role")
    merged = deep_merge(read_yaml_file(find_base_conf(cfg.open_llm_dir)),
                        read_yaml_file(cfg.characters_dir / (role + ".yaml")))
    tts = merged["character_config"]["tts_config"]["gpt_sovits_tts"]
    return tts.get("text_lang", "ja"), float(tts.get("speed_factor", 1.2))


def compose_profile(cfg, character, project, binding, thinking, model, builder=None):
    from .config import read_voice_controls
    from .runtime_conf import build_runtime_conf
    build = builder or build_runtime_conf
    voice = dict(cfg.voice_ids).get(character.yaml_path.stem, "") if cfg.tts_mode == "central" else ""
    settings = None
    if voice and getattr(cfg, "config_path", None):
        try:
            settings = read_voice_controls(cfg.config_path, character.yaml_path.stem)["settings"]
        except (ValueError, OSError):
            # The live consumer re-reads this section and keeps only display on invalid input.
            # Never fail the entire desktop profile over a malformed speech override.
            from loguru import logger
            logger.warning("Voice controls unavailable during profile generation")
    runtime, role = build(
        open_llm_dir=cfg.open_llm_dir, character_yaml=character.yaml_path, project_yaml=project.path,
        llm_host=cfg.llm_host, llm_port=cfg.llm_port, bridge_translate_url=cfg.bridge_translate_url,
        tts_host=cfg.tts_host, tts_port=cfg.tts_port, llm_provider_env=cfg.llm_provider_env,
        llm_default_provider=cfg.llm_default_provider, openai_model_env=cfg.openai_model_env,
        openai_default_model=cfg.openai_default_model, openai_temp_env=cfg.openai_temp_env,
        openai_inject_key_env=cfg.openai_inject_key_env, openai_api_key_env=cfg.openai_api_key_env,
        openai_fallback_key_env=cfg.openai_fallback_key_env, thinking_power=thinking,
        openai_model_override=binding.model or model, voice_id=voice, local_only=binding.local_only,
        voice_controls=settings,
        attach_schedule=(getattr(cfg, "core_enabled", False) and
                         binding.uid in getattr(cfg, "core_schedule_mcp_agents", ())),
    )
    if role.get("conf_uid") != binding.uid:
        raise ValueError("agent_identity_changed")
    runtime["local_only"] = binding.local_only
    # Chat's cold bootstrap is not a request to upgrade unattended work.
    work = getattr(cfg, "openai_work_default", "")
    if (work and work in cfg.openai_models and model == cfg.openai_default_model
            and not binding.local_only and not binding.model):
        runtime["work_default_model"] = work
    runtime["headless"] = binding.headless
    if binding.headless:
        role["live2d_model_name"] = ""
    runtime["silent"] = binding.silent or binding.headless or (cfg.tts_mode == "central" and not voice)
    if binding.local_only and binding.model:
        agent = role["agent_config"]
        provider = agent["agent_settings"]["basic_memory_agent"]["llm_provider"]
        agent["llm_configs"][provider]["model"] = binding.model
        validate_local_provider(provider, agent["llm_configs"][provider])
    return runtime, role


def presentation_bindings(cfg, records, agents):
    from .presentation import model_controls, presentation_descriptor
    result = []
    for uid, binding in agents.items():
        matches = [record for record in records.values() if record.conf_uid == uid]
        if len(matches) != 1 or binding.headless:
            continue
        record = matches[0]
        try:
            descriptor = presentation_descriptor(cfg.open_llm_dir, record)
            model = cfg.open_llm_dir / "live2d-models" / descriptor["modelPath"]
            revision = hashlib.sha256(model.read_bytes()).hexdigest()[:16]
        except (OSError, ValueError, KeyError):
            continue
        voice = "" if binding.silent else dict(cfg.voice_ids).get(record.yaml_path.stem, "")
        result.append(dict(presentation=descriptor, voice=voice, revision=revision,
                           controls=model_controls(cfg.open_llm_dir, record),
                           defaultOutfit=getattr(cfg, "startup_outfit", "normal")))
    return result

# Only public categories may cross from a profile loader to status consumers.
# A parser exception or raw provider value can contain the entire YAML line.
PROFILE_ISSUES = frozenset({
    "missing_profile", "ambiguous_profile", "invalid_profile", "invalid_persona", "invalid_local_provider",
})


def profile_issue(row):
    """Return a safe public label, regardless of loader/transport failures."""
    if row.get("status") != "unavailable":
        return ""
    reason = row.get("reason")
    return reason if isinstance(reason, str) and reason in PROFILE_ISSUES else "startup_failed"


def compose_desktop(cfg, primary, project, *, agents, records, projects, thinking, model,
                    builder=None, bootstrap=False, warn=None):
    """Validate each role before publishing any of them. Only a new, untargeted
    desktop can use another transport owner. No work or identity is transferred.
    """
    from uuid import uuid4
    from open_llm_vtuber.config_manager import Config
    from open_llm_vtuber.persona import resolve
    from .services import validate_profile_assets

    requested = primary.conf_uid
    if not agents:
        runtime, role = compose_profile(cfg, primary, project, DesktopAgent(requested), thinking, model, builder)
        resolve(role, root=cfg.open_llm_dir)
        runtime["launcher_profile_id"] = uuid4().hex
        return runtime, role
    if requested not in agents and not bootstrap:
        raise ValueError("agent_not_registered")

    by_uid = {}
    for record in records.values():
        by_uid.setdefault(record.conf_uid, []).append(record)
    if not bootstrap and len(by_uid.get(requested, ())) != 1:
        raise ValueError("ambiguous_primary_actor")

    ready, problems = {}, {}
    for actor, spec in agents.items():
        matches = by_uid.get(actor, ())
        if len(matches) != 1:
            problems[actor] = "ambiguous_profile" if matches else "missing_profile"
            continue
        record, = matches
        selected = actor == requested
        assigned = project if selected else next(
            (p for p in projects.values() if p.project_id == record.default_project_id), project)
        stage = "invalid_profile"
        try:
            errors, warnings = validate_profile_assets(cfg, record.yaml_path, binding=spec)
            if warn:
                for warning in warnings:
                    warn(warning)
            if errors:
                raise ValueError("agent_assets_invalid")
            data, role = compose_profile(cfg, record, assigned, spec,
                                         thinking if selected else "normal",
                                         model if selected else cfg.openai_default_model, builder)
            if spec.local_only and role["agent_config"].get("conversation_agent_choice") != "basic_memory_agent":
                raise ValueError("local_agent_provider_required")
            Config.model_validate(data)
            stage = "invalid_persona"
            resolve(role, root=cfg.open_llm_dir)
        except Exception as exc:
            if (spec.local_only and isinstance(exc, ValueError) and exc.args
                    and str(exc.args[0]).startswith("local_agent_")):
                stage = "invalid_local_provider"
            problems[actor] = stage
            continue
        data["launcher_profile_id"] = uuid4().hex
        ready[actor] = (data, role)

    if requested not in ready:
        if not bootstrap or not ready:
            raise ValueError(problems.get(requested, "no_usable_profile"))
        requested = next(iter(ready))
    runtime, role = ready[requested]
    runtime["desktop_agents"] = {uid: profile for uid, (profile, _) in ready.items() if uid != requested}
    runtime["desktop_agent_failures"] = problems
    runtime["desktop_aliases"] = {name.casefold(): key for key, agent in agents.items()
                                  if key in ready for name in agent.aliases}
    return runtime, role
