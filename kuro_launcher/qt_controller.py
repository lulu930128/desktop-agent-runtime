from __future__ import annotations

import datetime
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Optional

from open_llm_vtuber.character_memory_manager import (
    add_character_memory,
    compact_character_memories,
    delete_character_memory,
    list_character_memories,
    update_character_memory_status,
)

from .config import AppConfig
from .memory_support import (
    classify_memory_text,
    ensure_character_memory_root,
    memory_record_is_active,
    memory_status_from_entry,
)
from .procs import ManagedProc, spawn_diagnostic
from .project_manager import ProjectDefinition, list_project_definitions, profile_key
from .records import CharacterRecord, HistoryRecord, MemoryRecord
from open_llm_vtuber.character_memory_lifecycle import review_digest
from .runtime_conf import build_runtime_conf, write_runtime_conf, replace_generated
from .services import probe_tts, start_bridge, start_llm, start_tts, validate_profile_assets
from .text_helpers import (
    compact_history_text,
    derive_history_title,
    format_omi_evidence_event_inline,
    format_history_tool_event_inline,
    read_text_maybe,
    resolve_repo_path,
)
from .utils import (
    get_listening_pid_windows,
    http_get_json,
    http_post_json,
    log_ts,
    port_is_open,
    read_yaml_file,
    sanitize_ascii,
    taskkill_tree,
    windows_hidden_subprocess_kwargs,
)


LogCallback = Callable[[str], None]
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
PET_CONTROL_SERVICE = "kuro-pet-control"
PET_CONTROL_PROTOCOL_VERSION = 1
MEMORY_STATUS_LABELS = {
    "active": "啟用",
    "pending_confirmation": "待確認",
    "superseded": "已取代",
    "disabled": "停用",
    "pending_delete": "待刪除",
}
EXPRESSION_PRESETS: dict[str, dict[str, object]] = {
    "neutral": {"label": "一般", "parameters": {}},
    "happy": {
        "label": "開心",
        "parameters": {
            "Param6": 1,
            "ParamCheek": 0.35,
            "ParamEyeLSmile": 0.65,
            "ParamEyeRSmile": 0.65,
            "ParamMouthForm": 0.28,
        },
    },
    "angry": {
        "label": "生氣",
        "parameters": {
            "Param7": 1,
            "ParamBrowLForm": -0.6,
            "ParamBrowRForm": -0.6,
            "ParamMouthForm": -0.32,
        },
    },
    "sad": {
        "label": "難過",
        "parameters": {
            "Param8": 1,
            "ParamBrowLY": -0.25,
            "ParamBrowRY": -0.25,
            "ParamMouthForm": -0.42,
        },
    },
    "cry": {
        "label": "哭哭",
        "parameters": {
            "Param9": 1,
            "Param91": 1,
            "Param92": 1,
            "Param93": 1,
            "Param94": 1,
            "ParamMouthForm": -0.4,
        },
    },
    "shy": {
        "label": "害羞",
        "parameters": {
            "Param6": 0.7,
            "ParamCheek": 0.85,
            "ParamEyeLSmile": 0.35,
            "ParamEyeRSmile": 0.35,
            "ParamMouthForm": 0.12,
        },
    },
    "thinking": {
        "label": "思考",
        "parameters": {
            "ParamBrowLY": 0.25,
            "ParamBrowRY": 0.25,
            "ParamMouthForm": -0.12,
        },
    },
}


class PetShellIdentityError(RuntimeError):
    """Raised when tcp:23567 is not the expected Kuro Pet control contract."""


@dataclass(frozen=True)
class RuntimeStatus:
    bridge: bool
    tts: bool
    llm: bool
    pet_shell: bool
    pet_mode: str = ""
    ws_connected: bool = False
    ai_state: str = ""
    conf_name: str = ""
    mic_enabled: bool = False
    camera_enabled: bool = False
    screen_enabled: bool = False
    pet_game_mode: bool = False
    current_outfit_id: str = ""
    current_expression_id: str = ""
    current_expression_label: str = ""
    live2d_inspector_overlay_enabled: bool = False
    mic_paused: bool = False
    force_ignore_mouse: bool = False
    capture_available: bool = False
    can_restore_placement: bool = False


@dataclass(frozen=True)
class PreviewAsset:
    path: str = ""
    kind: str = ""
    error: str = ""


@dataclass(frozen=True)
class PromptPreview:
    key: str
    title: str
    content: str
    source: str = ""


@dataclass(frozen=True)
class HistoryMessage:
    role: str
    timestamp: str
    content: str


class QtLauncherController:
    """Backend controller for the Qt launcher.

    This intentionally keeps the existing runtime/data pipeline intact:
    - Open-LLM-VTuber and GPT-SoVITS still start through the same helper modules.
    - pet-electron owns only Live2D presentation and local input capture.
    - Core owns Today/Schedule; Qt owns application UI and conversation input.
    """

    def __init__(self, cfg: AppConfig, log_cb: LogCallback):
        self.cfg = cfg
        self.log = log_cb
        self.proc_bridge: Optional[ManagedProc] = None
        self.proc_tts: Optional[ManagedProc] = None
        self.proc_llm: Optional[ManagedProc] = None
        self.proc_pet_electron: Optional[subprocess.Popen] = None
        self._pet_lifecycle_lock = threading.RLock()
        self._last_pet_exit_pid: Optional[int] = None
        self._pet_instance_id = ""
        self._pet_output = None
        from .runtime_lifecycle import RuntimeLifecycle
        self.lifecycle = RuntimeLifecycle(cfg.root, log_cb)
        from .core_runtime import CoreRuntime
        self.core_runtime = CoreRuntime(cfg, log_cb)
        from .mail_poller_runtime import MailPollerRuntime
        self.mail_poller_runtime = MailPollerRuntime(cfg, log_cb)
        self.current_run_id: Optional[str] = None
        self.character_records: Dict[str, CharacterRecord] = {}
        self.project_records: Dict[str, ProjectDefinition] = {}
        self.selected_character_key = ""
        self.selected_project_key = ""
        self.outfit_id = "hoodie" if cfg.startup_outfit.strip().lower() == "hoodie" else "normal"
        self.thinking_power = "normal"
        configured_model = str(os.environ.get(cfg.openai_model_env) or cfg.openai_default_model).strip()
        self.llm_model = configured_model if configured_model in cfg.openai_models else cfg.openai_default_model
        self.reload_profiles()

    def reload_profiles(self) -> None:
        from .agent_profiles import read_agents
        self.desktop_agents = read_agents(self.cfg.root)
        self.character_records = self._load_character_records()
        from .presentation import model_controls
        self.actor_controls = {
            role.conf_uid: model_controls(self.cfg.open_llm_dir, role)
            for role in self.character_records.values()
            if role.conf_uid in self.desktop_agents and not self.desktop_agents[role.conf_uid].headless
        }
        self.actor_outfits = getattr(self, "actor_outfits", {})
        self.project_records = {
            str(project.path): project
            for project in list_project_definitions(self.cfg.projects_dir)
        }
        preferred = self._find_startup_character_key(self.cfg.startup_character)
        if self.desktop_agents:
            registered = {uid: key for key, record in self.character_records.items()
                          if (uid := record.conf_uid) in self.desktop_agents}
            if preferred not in registered.values():
                preferred = next((registered[uid] for uid in self.desktop_agents if uid in registered), "")
        self.selected_character_key = preferred or next(iter(self.character_records), "")
        self.selected_project_key = (
            self._find_startup_project_key(self.cfg.startup_project)
            or self._default_project_key_for_selected_character()
            or next(iter(self.project_records), "")
        )
        self.log(
            f"[{log_ts()}] Qt profiles loaded: "
            f"{len(self.character_records)} characters, {len(self.project_records)} projects."
        )

    def _load_character_records(self) -> Dict[str, CharacterRecord]:
        records: Dict[str, CharacterRecord] = {}
        if not self.cfg.characters_dir.exists():
            return records
        for path in sorted(self.cfg.characters_dir.glob("*.yaml")):
            try:
                data = read_yaml_file(path)
            except Exception as exc:
                self.log(f"[{log_ts()}] 角色 YAML 讀取失敗：{path.name} / {type(exc).__name__}")
                continue
            cc = data.get("character_config") or {}
            if not isinstance(cc, dict):
                cc = {}
            record = CharacterRecord(
                yaml_path=path,
                conf_name=str(cc.get("conf_name") or path.stem),
                conf_uid=str(cc.get("conf_uid") or ""),
                live2d_model_name=str(cc.get("live2d_model_name") or ""),
                avatar=str(cc.get("avatar") or ""),
                character_name=str(cc.get("character_name") or "").strip(),
                persona_package_path=str(cc.get("persona_package_path") or ""),
                persona_prompt_path=str(cc.get("persona_prompt_path") or ""),
                default_project_id=str(cc.get("default_project_id") or ""),
            )
            records[str(path)] = record
        return records

    def _normalize_token(self, value: str) -> str:
        return profile_key(value)

    def _find_startup_character_key(self, value: str) -> Optional[str]:
        target = self._normalize_token(value)
        if not target:
            return None
        for key, record in self.character_records.items():
            tokens = {
                self._normalize_token(record.yaml_path.stem),
                self._normalize_token(record.yaml_path.name),
                self._normalize_token(record.conf_name),
                self._normalize_token(record.conf_uid),
                self._normalize_token(record.live2d_model_name),
            }
            if target in tokens:
                return key
        return None

    def _find_startup_project_key(self, value: str) -> Optional[str]:
        target = self._normalize_token(value)
        if not target:
            return None
        for key, project in self.project_records.items():
            tokens = {
                self._normalize_token(project.path.parent.name),
                self._normalize_token(project.project_id),
                self._normalize_token(project.display_name),
            }
            if target in tokens:
                return key
        return None

    def _default_project_key_for_selected_character(self) -> Optional[str]:
        character = self.selected_character()
        if not character or not character.default_project_id:
            return None
        target = self._normalize_token(character.default_project_id)
        for key, project in self.project_records.items():
            if target == self._normalize_token(project.project_id):
                return key
        return None

    def selected_character(self) -> Optional[CharacterRecord]:
        return self.character_records.get(self.selected_character_key)

    def selected_project(self) -> Optional[ProjectDefinition]:
        return getattr(self, "project_records", {}).get(getattr(self, "selected_project_key", ""))

    def set_selected_character(self, key: str) -> None:
        if key in self.character_records:
            self.selected_character_key = key
            default_project = self._default_project_key_for_selected_character()
            if default_project:
                self.selected_project_key = default_project

    def set_selected_project(self, key: str) -> None:
        if key in self.project_records:
            self.selected_project_key = key

    def set_outfit(self, outfit_id: str) -> None:
        actor = self.focused_actor()
        options = self.appearance(actor)["outfits"]
        self.outfit_id = outfit_id if outfit_id in options else "normal"
        if actor:
            self.actor_outfits[actor] = self.outfit_id

    def set_thinking_power(self, thinking_power: str) -> None:
        aliases = {
            "low": "fast",
            "quick": "fast",
            "fast": "fast",
            "normal": "normal",
            "medium": "normal",
            "high": "deep",
            "deep": "deep",
        }
        self.thinking_power = aliases.get(str(thinking_power or "").strip().lower(), "normal")

    def set_llm_model(self, model: str) -> None:
        normalized = str(model or "").strip()
        spec = getattr(self, "desktop_agents", {}).get(self.focused_actor())
        if spec and (spec.local_only or spec.model) and normalized == (spec.model or self.llm_model):
            self.llm_model = normalized
            return
        from .local_chat_models import CONTEXT
        if normalized not in self.cfg.openai_models and normalized not in CONTEXT:
            raise ValueError("選取的模型不在本機允許清單中。")
        self.llm_model = normalized


    def preview_asset(self) -> PreviewAsset:
        character = self.selected_character()
        if not character:
            return PreviewAsset(error="尚未選擇角色。")
        path, kind = self._resolve_preview_asset(character)
        if not path:
            return PreviewAsset(
                kind=kind,
                error=(
                    "目前沒有整張角色預覽。請先啟動 Pet Shell 產生 Live2D 快照，"
                    "或在 avatars / live2d model folder 放置 preview PNG。"
                ),
            )
        return PreviewAsset(path=str(path), kind=kind)

    def _find_avatar_preview(self, character: CharacterRecord) -> Optional[Path]:
        avatars_dir = self.cfg.open_llm_dir / "avatars"
        if not avatars_dir.exists():
            return None

        avatar_name = (character.avatar or "").strip()
        if avatar_name:
            avatar_path = Path(avatar_name)
            candidates = []
            if avatar_path.is_absolute():
                candidates.append(avatar_path)
            else:
                candidates.append(avatars_dir / avatar_name)
                candidates.append(self.cfg.open_llm_dir / avatar_name)
            for candidate in candidates:
                if candidate.is_file() and candidate.suffix.lower() in IMAGE_EXTENSIONS:
                    return candidate

        for stem in (character.conf_name, character.live2d_model_name):
            stem = (stem or "").strip()
            if not stem:
                continue
            for suffix in IMAGE_EXTENSIONS:
                candidate = avatars_dir / f"{stem}{suffix}"
                if candidate.exists():
                    return candidate

        targets = {
            self._normalize_token(character.conf_name),
            self._normalize_token(character.live2d_model_name),
        }
        for path in sorted(avatars_dir.iterdir()):
            if path.suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            stem_norm = self._normalize_token(path.stem)
            if not stem_norm:
                continue
            for target in targets:
                if target and (
                    stem_norm == target
                    or stem_norm.startswith(target)
                    or target.startswith(stem_norm)
                ):
                    return path
        return None

    def _preferred_outfit_texture(
        self,
        character: CharacterRecord,
        outfit_id: Optional[str],
    ) -> Optional[Path]:
        model_root = self.cfg.open_llm_dir / "live2d-models" / character.live2d_model_name
        if not model_root.exists():
            return None
        texture_name = "texture_01.png" if outfit_id == "hoodie" else "texture_00.png"
        matches = sorted(
            path
            for path in model_root.rglob(texture_name)
            if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
        )
        return matches[0] if matches else None

    def _find_live2d_preview(
        self,
        character: CharacterRecord,
        outfit_id: Optional[str] = None,
    ) -> Optional[Path]:
        model_root = self.cfg.open_llm_dir / "live2d-models" / character.live2d_model_name
        if not model_root.exists():
            return None

        files = sorted(
            path
            for path in model_root.rglob("*")
            if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
        )
        for path in files:
            stem = path.stem.lower()
            if any(token in stem for token in ("preview", "thumbnail", "poster", "cover")):
                return path
        for path in files:
            if "texture" not in path.stem.lower():
                return path
        return None

    def _resolve_preview_asset(self, character: CharacterRecord) -> tuple[Optional[Path], str]:
        live2d_capture = self._capture_live2d_preview(character)
        if live2d_capture:
            return live2d_capture, "Live2D renderer preview"
        avatar = self._find_avatar_preview(character)
        if avatar:
            return avatar, "角色圖預覽"
        live2d = self._find_live2d_preview(character, self.outfit_id)
        if live2d:
            return live2d, "Live2D 素材預覽"
        return None, "尚未找到整張角色預覽"

    def _capture_live2d_preview(self, character: CharacterRecord) -> Optional[Path]:
        model_name = (character.live2d_model_name or "").strip()
        if not model_name:
            return None

        try:
            status = http_get_json(f"{self.cfg.pet_control_url}/status", timeout=1.2)
        except Exception:
            return None

        renderer = status.get("renderer") if isinstance(status, dict) else {}
        if not isinstance(renderer, dict):
            return None
        current_model_url = str(renderer.get("currentModelUrl") or "")
        if model_name.lower() not in current_model_url.lower():
            return None

        preview_query = urllib.parse.urlencode(
            {
                "outfitId": self.outfit_id,
                "parameterId": "Param10",
                "value": "1" if self.outfit_id == "hoodie" else "0",
            }
        )
        preview_url = f"{self.cfg.pet_control_url}/live2d-preview.png?{preview_query}"
        try:
            req = urllib.request.Request(preview_url, method="GET")
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                image_bytes = resp.read()
        except Exception as exc:
            self.log(f"[{log_ts()}] Live2D preview capture failed: {exc}")
            return None

        if not image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            return None

        raw_key = sanitize_ascii(character.conf_name or model_name or "character")
        safe_key = "".join(
            ch if ch.isalnum() or ch in "._-" else "_"
            for ch in raw_key
        ).strip("._-") or "character"
        cache_dir = self.cfg.logs_dir / "ui_preview_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path = cache_dir / f"{safe_key}_live2d_preview.png"
        cache_path.write_bytes(image_bytes)
        return cache_path

    def read_prompt_preview(self, key: str) -> PromptPreview:
        character = self.selected_character()
        project = self.selected_project()
        key = (key or "persona").strip().lower()
        labels = {
            "persona": "角色",
            "project": "專案",
            "tool": "工具",
            "policy": "限制",
            "contract": "格式",
            "memory": "記憶",
        }
        content = ""
        source = ""

        if key == "persona" and character:
            path = resolve_repo_path(self.cfg.open_llm_dir, character.persona_prompt_path)
            content = read_text_maybe(path)
            source = str(path) if path else ""
            memory_text = self._format_memory_preview(character)
            if memory_text:
                content = (
                    f"{content.rstrip()}\n\n[角色長期記憶]\n{memory_text}"
                    if content.strip()
                    else f"[角色長期記憶]\n{memory_text}"
                )
        elif key == "memory" and character:
            content = self._format_memory_preview(character)
            source = str(self._memory_path_for_character(character) or "")
        elif key == "project" and project:
            content = read_text_maybe(project.project_prompt_path)
            source = str(project.project_prompt_path)
        elif key == "tool":
            tool_text = read_text_maybe(project.tool_prompt_path) if project else ""
            catalog_text = read_text_maybe(self.cfg.open_llm_dir / "tool_catalog.json")
            content = tool_text
            if catalog_text.strip():
                content = (
                    f"{content.rstrip()}\n\n[tool_catalog.json]\n{catalog_text}"
                    if content.strip()
                    else f"[tool_catalog.json]\n{catalog_text}"
                )
            source = str(project.tool_prompt_path) if project else str(self.cfg.open_llm_dir / "tool_catalog.json")
        elif key == "policy":
            policy_prompt_text = read_text_maybe(
                self.cfg.open_llm_dir / "prompts" / "utils" / "runtime_policy_prompt.txt"
            )
            policy_json_text = read_text_maybe(self.cfg.open_llm_dir / "tool_policy.json")
            strategy_text = read_text_maybe(self.cfg.open_llm_dir / "conversation_strategies.json")
            content = policy_prompt_text
            if policy_json_text.strip():
                content = (
                    f"{content.rstrip()}\n\n[tool_policy.json]\n{policy_json_text}"
                    if content.strip()
                    else policy_json_text
                )
            if strategy_text.strip():
                content = (
                    f"{content.rstrip()}\n\n[conversation_strategies.json]\n{strategy_text}"
                    if content.strip()
                    else f"[conversation_strategies.json]\n{strategy_text}"
                )
            source = str(self.cfg.open_llm_dir / "prompts" / "utils" / "runtime_policy_prompt.txt")
        elif key == "contract":
            path = self.cfg.open_llm_dir / "prompts" / "utils" / "response_contract_prompt.txt"
            content = read_text_maybe(path)
            source = str(path)

        return PromptPreview(
            key=key,
            title=labels.get(key, key),
            content=content or "目前沒有可顯示的內容。",
            source=source,
        )

    def _memory_path_for_character(
        self,
        character: Optional[CharacterRecord] = None,
    ) -> Optional[Path]:
        character = character or self.selected_character()
        if not character or not character.conf_uid:
            return None
        return (
            self.cfg.open_llm_dir
            / "memories"
            / "characters"
            / character.conf_uid
            / "long_term.json"
        )

    def _memory_project(self, project_id):
        return getattr(self.selected_project(), "project_id", "") if project_id is None else project_id

    def read_memory_records(self, *, strict: bool = False, project_id=None, expected_conf_uid=None) -> tuple[MemoryRecord, ...]:
        character = self._memory_character(expected_conf_uid)
        if not character or not character.conf_uid:
            return ()
        try:
            ensure_character_memory_root(self.cfg.open_llm_dir)
            entries = list_character_memories(character.conf_uid, enabled_only=False, project_id=self._memory_project(project_id))
        except Exception as exc:
            if strict:
                raise RuntimeError("Memory owner read failed") from exc
            self.log(f"[{log_ts()}] 角色記憶讀取失敗：{type(exc).__name__}")
            return ()
        return self._memory_records_from_entries(entries)

    def _format_memory_preview(self, character: Optional[CharacterRecord] = None) -> str:
        records = self._read_memory_records_for(character) if character else self.read_memory_records()
        lines: list[str] = []
        for record in records:
            if not record.enabled or record.status != "active":
                continue
            label = MEMORY_STATUS_LABELS.get(record.status, record.status or "未知")
            lines.append(f"- [{label}] ({record.memory_type}) {record.content}")
        return "\n".join(lines)

    def _read_memory_records_for(self, character: CharacterRecord, project_id=None) -> tuple[MemoryRecord, ...]:
        if not character or not character.conf_uid:
            return ()
        try:
            ensure_character_memory_root(self.cfg.open_llm_dir)
            entries = list_character_memories(character.conf_uid, enabled_only=False, project_id=self._memory_project(project_id))
        except Exception:
            return ()
        return self._memory_records_from_entries(entries)

    def _memory_records_from_entries(self, entries: object) -> tuple[MemoryRecord, ...]:
        if not isinstance(entries, list):
            return ()

        records: list[MemoryRecord] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            entry_id = str(entry.get("id") or "").strip()
            content = str(entry.get("content") or "").strip()
            if not entry_id or not content:
                continue
            records.append(
                MemoryRecord(
                    entry_id=entry_id,
                    content=content,
                    memory_type=str(entry.get("memory_type") or "fact"),
                    enabled=bool(entry.get("enabled", True)),
                    status=memory_status_from_entry(entry),
                    scope_level=str(entry.get("scope_level") or entry.get("scope") or "character"),
                    source=str(entry.get("source") or "unknown"),
                    updated_at=str(entry.get("updated_at") or ""),
                    content_digest=review_digest(entry),
                    source_turn=str((entry.get("evidence") or {}).get("turn_id") or ""),
                    source_history_uid=str(entry.get("source_history_uid") or ""),
                    source_character_id=str((entry.get("evidence") or {}).get("character_id") or ""),
                    revision=int(entry.get("revision",1)), valid_to=str(entry.get("valid_to") or ""),
                )
            )
        return tuple(records)

    def _selected_memory_record(self, entry_id: str, character=None, project_id=None) -> MemoryRecord:
        entry_id = (entry_id or "").strip()
        if not entry_id:
            raise ValueError("請先選擇一條記憶。")
        records = self._read_memory_records_for(character,project_id) if character else self.read_memory_records(project_id=project_id)
        for record in records:
            if record.entry_id == entry_id:
                return record
        raise ValueError("找不到這條記憶。")

    def _maybe_refresh_memory_prompt(self) -> None:
        if not port_is_open(self.cfg.llm_host, self.cfg.llm_port, 0.1):
            return
        try:
            self.refresh_memory_prompt()
        except Exception as exc:
            self.log(f"[{log_ts()}] 角色記憶 prompt 暫未刷新：{exc}")

    def _memory_character(self, expected_conf_uid=None):
        character = self.selected_character()
        if expected_conf_uid is not None and (not character or character.conf_uid != expected_conf_uid):
            raise ValueError("角色已切換；記憶確認已失效，請重新讀取。")
        return character

    def read_memory_source(self, actor, project, body):
        from open_llm_vtuber.chat_history_manager import read_memory_source
        character=self._memory_character(actor)
        record=self._selected_memory_record(body["entry_id"],character,project)
        if record.content_digest!=body["content_digest"]:
            raise ValueError("記憶已變更，請重新讀取。")
        result=read_memory_source(self.cfg.open_llm_dir,record.source_character_id,record.source_history_uid,record.source_turn)
        if result:
            origin_project = result.pop("project_id")
            result["can_open_history"] = actor == record.source_character_id and origin_project == project
            if not result["can_open_history"]:
                if record.content not in result["text"]:
                    result = None
                else:
                    result["text"]=record.content
        return {"ok":True,"source":result}

    def review_memories(self, action, body, actor, project):
        from open_llm_vtuber.character_memory_manager import revise_character_memory
        self._memory_character(actor)
        ensure_character_memory_root(self.cfg.open_llm_dir)
        if action=="revise":
            changed=revise_character_memory(actor,project,body["entry_id"],body["content"],expected_digest=body["content_digest"])
            if changed:
                self._maybe_refresh_memory_prompt()
            return {"ok":True,"changed":changed}
        applied,unresolved=[],[]
        for item in body["entries"]:
            try:
                changed=update_character_memory_status(actor,item["entry_id"],body["status"],project_id=project,
                                                       expected_digest=item["content_digest"])
            except (ValueError,OSError):
                changed=False
            (applied if changed else unresolved).append(item["entry_id"])
        if applied:
            self._maybe_refresh_memory_prompt()
        return {"ok":True,"applied":len(applied),"unresolved":unresolved}

    def memory_processing_status(self, character, project):
        from open_llm_vtuber.memory_maintenance import processing_status
        return processing_status(self.cfg.open_llm_dir, character, project)

    def maintain_memories(self, action, prepared):
        from open_llm_vtuber.memory_maintenance import backup, restore
        from .services import _env_python
        from .utils import windows_hidden_subprocess_kwargs
        import json
        import subprocess
        self._memory_character(prepared["expected_conf_uid"])
        root = Path(self.cfg.open_llm_dir)
        if action == "backup":
            workspace = getattr(self.cfg, "agent_work_file", None)
            if workspace is not None:
                try:
                    workspace.lstat()
                except FileNotFoundError:
                    workspace = None  # A new profile may have no work journal yet.
            return backup(root, Path(prepared["archive"]), workspace=workspace)
        if action == "restore":
            return restore(Path(prepared["archive"]), Path(prepared["destination"]))
        # The CLI runs on the same History and Index owners with an isolated cwd.
        env = dict(os.environ, PYTHONPATH=str(root/"src"), PYTHONIOENCODING="utf-8")
        cmd = [_env_python(self.cfg.env_llm), "-B", "-m","open_llm_vtuber.memory_maintenance",
               "backfill",str(root),prepared["expected_conf_uid"],"--project",prepared["expected_project_id"],
               "--history",prepared["history_uid"],"--apply"]
        done = subprocess.run(cmd,env=env,cwd=root,capture_output=True,**windows_hidden_subprocess_kwargs())
        if done.returncode != 0:
            raise ValueError("無法完成索引，請檢查加工狀態及來源檔案。")
        result = json.loads(done.stdout)
        return {k: result[k] for k in ("job_id","sources","failed","remaining")}

    def memory_formation(self, character, project):
        from open_llm_vtuber.character_memory_repository import CharacterMemoryRepository
        from open_llm_vtuber.memory_formation import read_policy
        ensure_character_memory_root(self.cfg.open_llm_dir)
        rule = read_policy(CharacterMemoryRepository(),character,project)
        return {"categories":rule["categories"] if rule else [],"scope":rule["scope"] if rule else "character",
                "digest":review_digest(rule) if rule else "", "project_id":project}

    def configure_memory_formation(self, character, project, body, expected_digest):
        from open_llm_vtuber.character_memory_repository import CharacterMemoryRepository
        from open_llm_vtuber.memory_formation import configure_policy
        self._memory_character(character)
        ensure_character_memory_root(self.cfg.open_llm_dir)
        configure_policy(CharacterMemoryRepository(),character,project,expected_digest=expected_digest,**body)
        return True

    def add_memory(self, content: str, *, expected_conf_uid: str | None = None) -> bool:
        character = self._memory_character(expected_conf_uid)
        if not character or not character.conf_uid:
            raise ValueError("請先選擇角色。")
        content = (content or "").strip()
        if not content:
            raise ValueError("記憶內容不可空白。")
        if len(content) > 260:
            raise ValueError("目前記憶服務每筆最多 260 字；請縮短內容，避免截斷。")

        ensure_character_memory_root(self.cfg.open_llm_dir)
        changed = add_character_memory(
            character.conf_uid,
            content,
            memory_type=classify_memory_text(content),
        )
        if changed:
            self.log(f"[{log_ts()}] 已新增角色記憶：{compact_history_text(content, 48)}")
            self._maybe_refresh_memory_prompt()
        else:
            self.log(f"[{log_ts()}] 角色記憶未新增，可能是重複內容或包含敏感資料。")
        return changed

    def set_memory_status(self, entry_id: str, status: str, *, expected_digest: str | None = None, project_id=None,
                          expected_conf_uid: str | None = None) -> bool:
        character = self._memory_character(expected_conf_uid)
        if not character or not character.conf_uid:
            raise ValueError("請先選擇角色。")
        record = self._selected_memory_record(entry_id, character,project_id)
        ensure_character_memory_root(self.cfg.open_llm_dir)
        changed = update_character_memory_status(character.conf_uid, record.entry_id, status, project_id=self._memory_project(project_id), expected_digest=expected_digest or record.content_digest)
        if changed:
            label = MEMORY_STATUS_LABELS.get(status, status)
            self.log(f"[{log_ts()}] 已更新角色記憶狀態：{label}")
            self._maybe_refresh_memory_prompt()
        return changed

    def toggle_memory(self, entry_id: str) -> bool:
        record = self._selected_memory_record(entry_id)
        next_status = "disabled" if memory_record_is_active(record) else "active"
        return self.set_memory_status(record.entry_id, next_status)

    def approve_memory(self, entry_id: str) -> bool:
        return self.set_memory_status(entry_id, "active")

    def reject_memory(self, entry_id: str) -> bool:
        return self.set_memory_status(entry_id, "disabled")

    def delete_memory(self, entry_id: str, *, project_id=None, expected_conf_uid: str | None = None,
                      expected_digest: str | None = None) -> bool:
        character = self._memory_character(expected_conf_uid)
        if not character or not character.conf_uid:
            raise ValueError("請先選擇角色。")
        record = self._selected_memory_record(entry_id, character,project_id)
        ensure_character_memory_root(self.cfg.open_llm_dir)
        changed = delete_character_memory(character.conf_uid, record.entry_id, project_id=self._memory_project(project_id),
                                          expected_digest=expected_digest or record.content_digest)
        if changed:
            self.log(f"[{log_ts()}] 已刪除角色記憶：{compact_history_text(record.content, 48)}")
            self._maybe_refresh_memory_prompt()
        return changed

    def compact_memory(self, *, project_id=None, expected_conf_uid: str | None = None,
                       expected_digests: dict[str, str] | None = None) -> dict:
        character = self._memory_character(expected_conf_uid)
        if not character or not character.conf_uid:
            raise ValueError("請先選擇角色。")
        ensure_character_memory_root(self.cfg.open_llm_dir)
        changed, removed_count = compact_character_memories(character.conf_uid, expected_digests=expected_digests, project_id=self._memory_project(project_id))
        if changed:
            self._maybe_refresh_memory_prompt()
        self.log(f"[{log_ts()}] 角色記憶已整理，合併/移除 {removed_count} 條。")
        return {"changed": changed, "removed_count": removed_count}

    def _history_dir_for_character(
        self,
        character: Optional[CharacterRecord] = None,
    ) -> Optional[Path]:
        character = character or self.selected_character()
        if not character or not character.conf_uid.strip():
            return None
        return self.cfg.open_llm_dir / "chat_history" / character.conf_uid.strip()

    def _history_file_for_character(
        self,
        history_uid: str,
        character: Optional[CharacterRecord] = None,
    ) -> Optional[Path]:
        history_dir = self._history_dir_for_character(character)
        history_uid = (history_uid or "").strip()
        if history_dir is None or not history_uid:
            return None
        return history_dir / f"{history_uid}.json"

    def _history_event_file_for_character(
        self,
        history_uid: str,
        character: Optional[CharacterRecord] = None,
    ) -> Optional[Path]:
        history_path = self._history_file_for_character(history_uid, character)
        if history_path is None:
            return None
        return history_path.with_suffix(".events.jsonl")

    def _safe_history_delete_paths(
        self,
        history_uid: str,
        character: Optional[CharacterRecord] = None,
    ) -> list[Path]:
        history_dir = self._history_dir_for_character(character)
        history_path = self._history_file_for_character(history_uid, character)
        event_path = self._history_event_file_for_character(history_uid, character)
        if history_dir is None or history_path is None:
            return []

        try:
            root = history_dir.resolve()
        except OSError:
            return []

        paths: list[Path] = []
        for path in (history_path, event_path):
            if path is None:
                continue
            try:
                resolved = path.resolve()
                resolved.relative_to(root)
            except (OSError, ValueError):
                continue
            paths.append(path)
        return paths

    def _runtime_current_history_uid(self) -> str:
        if not port_is_open(self.cfg.llm_host, self.cfg.llm_port, 0.2):
            return ""
        try:
            status = http_get_json(self.llm_launcher_endpoint("/launcher/status"), timeout=2.0)
        except Exception:
            return ""
        status_payload = status if isinstance(status, dict) else {}
        renderer = status_payload.get("renderer")
        renderer = renderer if isinstance(renderer, dict) else {}
        return str(
            status_payload.get("current_history_uid")
            or renderer.get("currentHistoryUid")
            or renderer.get("current_history_uid")
            or ""
        ).strip()

    def delete_history(self, history_uid: str) -> dict:
        raise RuntimeError("history_protocol_required")

    def read_history_records(self) -> tuple[HistoryRecord, ...]:
        history_dir = self._history_dir_for_character()
        if history_dir is None or not history_dir.exists():
            return ()

        items: list[HistoryRecord] = []
        for path in sorted(history_dir.glob("*.json")):
            try:
                from open_llm_vtuber.history_transcript import read_rows
                payload = read_rows(path)
            except Exception:
                continue
            if not isinstance(payload, list):
                continue

            metadata = {}
            if payload and isinstance(payload[0], dict) and payload[0].get("role") == "metadata":
                metadata = payload[0]
            messages = [
                msg
                for msg in payload
                if isinstance(msg, dict) and msg.get("role") != "metadata"
            ]
            latest = messages[-1] if messages else None
            first_human = next(
                (
                    msg
                    for msg in messages
                    if msg.get("role") == "human" and isinstance(msg.get("content"), str)
                ),
                None,
            )
            title = str(metadata.get("title") or "").strip()
            generic_titles = {"新對話", "New Chat", "New conversation", "Untitled"}
            if not title or title in generic_titles:
                seed = ""
                if first_human:
                    seed = str(first_human.get("content") or "")
                elif latest:
                    seed = str(latest.get("content") or "")
                title = derive_history_title(seed) or "新對話"

            preview = str(metadata.get("last_preview") or "").strip()
            if not preview:
                preview = str(metadata.get("summary_short") or "").strip()
            if not preview and latest:
                preview = compact_history_text(str(latest.get("content") or ""), 88)

            timestamp = (
                str(metadata.get("updated_at") or "").strip()
                or (str(latest.get("timestamp") or "").strip() if latest else "")
                or str(metadata.get("timestamp") or "").strip()
            )
            items.append(
                HistoryRecord(
                    uid=path.stem,
                    title=title,
                    preview=preview,
                    timestamp=timestamp,
                    is_empty=len(messages) == 0,
                )
            )
        items.sort(key=lambda item: item.timestamp, reverse=True)
        return tuple(items)

    def read_history_messages(self, history_uid: str, *, limit: int = 80) -> tuple[HistoryMessage, ...]:
        path = self._history_file_for_character(history_uid)
        if path is None or not path.exists():
            return ()
        try:
            from open_llm_vtuber.history_transcript import read_rows
            payload = read_rows(path)
        except Exception:
            return ()
        if not isinstance(payload, list):
            return ()

        messages: list[HistoryMessage] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "").strip().lower()
            if role == "metadata":
                continue
            content = self._normalize_history_message_content(item.get("content"))
            if not content:
                continue
            messages.append(
                HistoryMessage(
                    role=role,
                    timestamp=str(item.get("timestamp") or "").strip(),
                    content=content,
                )
            )
        return tuple(messages[-limit:])

    def read_history_timeline(self, history_uid: str, *, limit: int = 120) -> tuple[HistoryMessage, ...]:
        messages = [
            {
                "role": item.role,
                "timestamp": item.timestamp,
                "content": item.content,
                "priority": 0 if item.role in {"human", "user"} else 2,
            }
            for item in self.read_history_messages(history_uid, limit=limit)
        ]

        event_path = self._history_event_file_for_character(history_uid)
        if event_path is not None and event_path.exists():
            try:
                lines = event_path.read_text(encoding="utf-8").splitlines()
            except Exception:
                lines = []
            for line in lines[-limit:]:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except Exception:
                    continue
                if not isinstance(event, dict):
                    continue
                content = self._format_history_event(event)
                if not content:
                    continue
                event_type = str(event.get("type") or "").strip()
                messages.append(
                    {
                        "role": "event",
                        "timestamp": str(event.get("timestamp") or "").strip(),
                        "content": content,
                        "priority": 3 if event_type.startswith("memory") else 1,
                    }
                )

        messages.sort(key=lambda item: (str(item.get("timestamp") or ""), int(item.get("priority") or 0)))
        return tuple(
            HistoryMessage(
                role=str(item.get("role") or ""),
                timestamp=str(item.get("timestamp") or ""),
                content=str(item.get("content") or ""),
            )
            for item in messages[-limit:]
        )

    def _format_history_event(self, event: dict) -> str:
        event_type = str(event.get("type") or "").strip()
        if event_type == "omi_evidence":
            return format_omi_evidence_event_inline(event)
        if event_type == "tool_call":
            return format_history_tool_event_inline(event)

        title = str(event.get("title") or "").strip()
        if not title:
            title = "角色記憶" if event_type.startswith("memory") else "系統事件"
        status = str(event.get("status") or "").strip().lower()
        status_text = {
            "completed": "完成",
            "ok": "完成",
            "error": "錯誤",
            "blocked": "被擋下",
            "skipped": "略過",
        }.get(status, status)
        summary = compact_history_text(str(event.get("summary") or "").strip(), 140)
        headline = f"{title} · {status_text}" if status_text else title
        return f"{headline}\n{summary}" if summary else headline

    def _normalize_history_message_content(self, content) -> str:
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict):
                    text = item.get("text")
                    if isinstance(text, str):
                        parts.append(text)
            return "\n".join(part.strip() for part in parts if part and part.strip())
        if content is None:
            return ""
        return str(content).strip()

    def focused_actor(self):
        if getattr(self, "desktop_agents", None):
            role = self.selected_character()
            return role.conf_uid if role else ""
        return ""

    def pet_control_endpoint(self, path: str) -> str:
        if not path.startswith("/"):
            path = "/" + path
        actor = self.focused_actor()
        if path in {"/status", "/live2d-inspector", "/live2d-preview.png"} and actor:
            if path != "/status" or not self.desktop_agents[actor].headless:
                path += "?agent_id=" + actor
        return f"{self.cfg.pet_control_url}{path}"

    def llm_launcher_endpoint(self, path: str) -> str:
        if not path.startswith("/"):
            path = "/" + path
        if path == "/launcher/status" and getattr(self, "focused_client_uid", ""):
            path += "?client_uid=" + self.focused_client_uid
        return f"{self.cfg.llm_url}{path}"

    def _post_llm_launcher(self, path: str, payload: dict) -> dict:
        if not port_is_open(self.cfg.llm_host, self.cfg.llm_port, 0.2):
            raise RuntimeError("LLM runtime 尚未在線，請先啟動 Profile。")
        try:
            result = http_post_json(self.llm_launcher_endpoint(path), payload, timeout=5.0)
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw else {}
            except Exception:
                parsed = {}
            message = parsed.get("error") if isinstance(parsed, dict) else ""
            raise RuntimeError(message or f"LLM launcher API failed: HTTP {exc.code}") from exc
        if not result.get("ok", True):
            raise RuntimeError(str(result.get("error") or result.get("message") or "LLM launcher API failed."))
        return result

    def _decode_http_error(self, exc: urllib.error.HTTPError) -> tuple[int, dict, str]:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {"data": payload}
        return exc.code, payload, raw

    def _read_launcher_status(self, *, wait_for_client: bool = False, timeout_s: float = 15.0) -> dict:
        deadline = time.time() + timeout_s
        last_status: dict = {}
        while True:
            try:
                status = http_get_json(self.llm_launcher_endpoint("/launcher/status"), timeout=5.0)
            except Exception:
                status = {}

            if isinstance(status, dict):
                last_status = status
                reason = str(status.get("reason") or "")
                ambiguous_target = "Multiple frontend clients" in reason or "not connected" in reason
                if not wait_for_client or status.get("target_client_uid") or ambiguous_target:
                    return status

            if not wait_for_client or time.time() >= deadline:
                return last_status
            time.sleep(0.25)

    def apply_history_choice(
        self,
        *,
        wait_for_client: bool,
        desired_history_uid: str = "",
        force_new: bool = False,
        selected_character: Optional[CharacterRecord] = None,
    ) -> dict:
        desired_history_uid = (desired_history_uid or "").strip()
        if not force_new and not desired_history_uid:
            return {"ok": True, "skipped": True, "message": "No history change requested."}

        if not port_is_open(self.cfg.llm_host, self.cfg.llm_port, 0.2):
            raise RuntimeError("LLM runtime 尚未在線，請先啟動 Profile。")

        character = selected_character or self.selected_character()
        status = self._read_launcher_status(wait_for_client=wait_for_client)
        if not status or not status.get("target_client_uid"):
            reason = str(status.get("reason") or "前端尚未連線，聊天選擇暫時無法同步。")
            raise RuntimeError(reason)

        active_conf_uid = str(status.get("conf_uid") or status.get("default_conf_uid") or "").strip()
        if character and character.conf_uid and active_conf_uid and character.conf_uid != active_conf_uid:
            raise RuntimeError("目前執行中的角色與聊天列表角色不同，請先啟用角色後再切換聊天。")

        endpoint = "/launcher/create-history" if force_new else "/launcher/select-history"
        payload = {
            "target_client_uid": status.get("target_client_uid"),
            "trigger_source": "launcher-qt",
        }
        if desired_history_uid:
            payload["history_uid"] = desired_history_uid

        try:
            result = http_post_json(self.llm_launcher_endpoint(endpoint), payload, timeout=20.0)
        except urllib.error.HTTPError as exc:
            code, payload, raw = self._decode_http_error(exc)
            message = payload.get("error") or raw[:240] or f"HTTP {code}"
            raise RuntimeError(f"聊天切換失敗：HTTP {code} {message}") from exc
        except Exception as exc:
            raise RuntimeError(f"聊天切換失敗：{exc}") from exc

        if not result.get("ok", True):
            raise RuntimeError(str(result.get("error") or result.get("message") or "聊天切換失敗。"))

        if force_new:
            self.log(f"[{log_ts()}] {result.get('message') or '已建立新聊天。'}")
        else:
            self.log(f"[{log_ts()}] {result.get('message') or '聊天已切換。'}")
        return result

    def select_history(self, history_uid: str) -> dict:
        history_uid = (history_uid or "").strip()
        if not history_uid:
            raise ValueError("請先選擇一段聊天。")
        return self.apply_history_choice(
            wait_for_client=True,
            desired_history_uid=history_uid,
            force_new=False,
        )

    def create_history(self) -> dict:
        return self.apply_history_choice(wait_for_client=True, force_new=True)

    def refresh_memory_prompt(self) -> dict:
        result = self._post_llm_launcher(
            "/launcher/refresh-memory",
            {
                "target_client_uid": getattr(self, "focused_client_uid", None),
                "trigger_source": "launcher-qt",
            },
        )
        self.log(f"[{log_ts()}] 已要求 runtime 刷新角色記憶 prompt。")
        return result

    def _tool_inventory(self, client_uid=None):
        # None is the legacy request for a default session. A disconnected
        # view has an empty client and must never borrow the primary's tools.
        if client_uid == "":
            return {"error": "no_active_session"}
        try:
            result = self._post_llm_launcher("/launcher/tool-inventory",
                                             {"target_client_uid": client_uid, "settings_view": True})
            if client_uid and result.get("client_uid") != client_uid:
                return {"error": "tool_context_changed"}
            return result
        except (ValueError, OSError, RuntimeError) as exc:
            return {"error": str(exc)}

    def read_tool_policy_summary(self, client_uid=None) -> dict:
        return self._tool_policy_settings().read(self._tool_inventory(client_uid))

    def _tool_policy_settings(self):
        from .tool_policy_settings import ToolPolicySettings
        canonical = (self.cfg.open_llm_dir / "tool_policy.json").absolute()
        override = os.environ.get("KURO_TOOL_POLICY_PATH")
        if override and Path(override).absolute() != canonical:
            raise ValueError("tool_policy_noncanonical_owner")
        return ToolPolicySettings(canonical)

    def update_tool_policy(self, payload, client_uid=None):
        # Only called through the Qt broker after native confirmation.
        settings = self._tool_policy_settings()
        saved = settings.update(payload, confirmed=True, inventory=self._tool_inventory(client_uid))
        current = settings.read(self._tool_inventory(client_uid))
        return {**current, "persisted": saved["persisted"], "saved_digest": saved["digest"]}

    def read_companion_diagnostics(self) -> dict:
        return self.lifecycle.snapshot()

    def read_runtime_status(self) -> RuntimeStatus:
        bridge = port_is_open(self.cfg.bridge_host, self.cfg.bridge_port, 0.1)
        tts = port_is_open(self.cfg.tts_host, self.cfg.tts_port, 0.1)
        llm = port_is_open(self.cfg.llm_host, self.cfg.llm_port, 0.1)
        pet_shell = False
        pet_mode = ""
        ws_connected = False
        ai_state = ""
        conf_name = ""
        mic_enabled = False
        camera_enabled = False
        screen_enabled = False
        pet_game_mode = False
        current_outfit_id = ""
        current_expression_id = ""
        current_expression_label = ""
        live2d_inspector_overlay_enabled = False
        mic_paused = force_ignore_mouse = capture_available = can_restore_placement = False

        try:
            with self._pet_lifecycle_lock:
                self._reconcile_tracked_pet_process()
                status = self._read_pet_shell_status(timeout=0.8)
            self.pet_agents = {row["agentId"]: row for row in status.get("agents", []) if row.get("agentId")}
            actor = self.focused_actor()
            if actor and self.desktop_agents[actor].headless:
                status = {}
            pet_shell = bool(status)
            force_ignore_mouse = bool(status.get("forceIgnoreMouse"))
            can_restore_placement = bool(status.get("canRestorePlacement"))
            pet_mode = str(status.get("mode") or "")
            renderer = status.get("renderer") or {}
            if isinstance(renderer, dict):
                capture_available = renderer.get("available") is not False and "micEnabled" in renderer
                mic_paused = bool(renderer.get("micPaused"))
                ws_connected = bool(renderer.get("wsConnected"))
                ai_state = str(renderer.get("aiState") or "")
                conf_name = str(renderer.get("confName") or "")
                mic_enabled = bool(renderer.get("micEnabled"))
                camera_enabled = bool(renderer.get("cameraEnabled"))
                screen_enabled = bool(renderer.get("screenEnabled"))
                pet_game_mode = bool(renderer.get("petGameMode"))
                current_outfit_id = str(renderer.get("currentOutfitId") or "")
                if current_outfit_id and actor and status.get("agentId") == actor:
                    self.actor_outfits[actor] = current_outfit_id
                current_expression_id = str(renderer.get("currentExpressionId") or "")
                current_expression_label = str(renderer.get("currentExpressionLabel") or "")
                live2d_inspector_overlay_enabled = bool(renderer.get("live2dInspectorOverlayEnabled"))
        except Exception:
            self.pet_agents = {}
            pet_shell = False

        return RuntimeStatus(
            bridge=bridge,
            tts=tts,
            llm=llm,
            pet_shell=pet_shell,
            pet_mode=pet_mode,
            ws_connected=ws_connected,
            ai_state=ai_state,
            conf_name=conf_name,
            mic_enabled=mic_enabled,
            camera_enabled=camera_enabled,
            screen_enabled=screen_enabled,
            pet_game_mode=pet_game_mode,
            current_outfit_id=current_outfit_id,
            current_expression_id=current_expression_id,
            current_expression_label=current_expression_label,
            live2d_inspector_overlay_enabled=live2d_inspector_overlay_enabled,
            mic_paused=mic_paused, force_ignore_mouse=force_ignore_mouse, capture_available=capture_available,
            can_restore_placement=can_restore_placement,
        )

    def _core_request(self, route: str, payload: dict | None = None) -> dict:
        """Qt consumer transport only; never start a service or fall back to Pet."""
        try:
            result = self.core_runtime.request(route, payload)
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                raise RuntimeError("Core conflict (409)：資料已變更，請重新讀取後再操作。") from exc
            # Retain bounded Core validation errors without exposing request headers.
            detail = exc.read(4096).decode("utf-8", errors="replace")
            raise RuntimeError(f"Core HTTP {exc.code}: {detail}") from exc
        if not isinstance(result, dict) or result.get("ok") is False:
            raise RuntimeError("Core 回應無效或操作失敗。")
        return result

    def read_core_status(self) -> dict:
        return self._core_request("/status")

    def read_assistant_settings(self) -> dict:
        return self._assistant_settings_result(self._core_request("/v1/assistant-settings"))

    def read_chat_speech_settings(self) -> dict:
        from .config import read_chat_speech_settings
        return read_chat_speech_settings(self.cfg.config_path)

    def update_chat_speech_settings(self, settings: dict, expected_revision: str) -> dict:
        from .config import update_chat_speech_settings
        return update_chat_speech_settings(self.cfg.config_path, settings, expected_revision)

    def update_assistant_settings(self, settings: dict, expected_revision: str) -> dict:
        return self._assistant_settings_result(self._core_request("/v1/assistant-settings", {
            "settings": settings, "expectedRevision": expected_revision, "confirmed": True}))

    @staticmethod
    def _assistant_settings_result(result: dict) -> dict:
        from kuro_core.assistant_settings import CONTRACT, validate_settings
        if result.get("contract") != CONTRACT:
            raise ValueError("Assistant settings contract mismatch")
        validate_settings(result.get("settings"))
        if (not isinstance(result.get("revision"), str) or len(result["revision"]) != 64
                or type(result.get("persisted")) is not bool or not isinstance(result.get("runtime"), dict)
                or result["runtime"].get("consumer") != "kuro-core"):
            raise ValueError("Assistant settings owner response invalid")
        return result

    def read_today(self) -> dict:
        result = self._core_request("/v1/today?view=desktop")
        if result.get("contract") != "kuro.core.today.v1":
            raise RuntimeError("Core Today contract 不相容。")
        return result

    def read_schedule_view(self, *, start: str, end: str, timezone: str,
                           limit: int = 50, offset: int = 0) -> dict:
        from urllib.parse import urlencode
        query = urlencode(dict(start=start, end=end, timezone=timezone, limit=limit, offset=offset))
        return self._core_request("/v1/schedule/view?" + query)

    def read_schedule_item(self, item_id: str) -> dict:
        from urllib.parse import urlencode
        return self._core_request("/v1/schedule/item?" + urlencode({"id": item_id}))

    def mutate_schedule(self, payload: dict) -> dict:
        return self._core_request("/v1/schedule/mutate", payload)

    def prepare_schedule(self, item: dict) -> dict:
        return self._core_request("/v1/schedule/prepare", {"item": item})

    def schedule_calendar(self, payload):
        self.core_runtime.ready()
        return self._core_request("/v1/schedule/calendar", payload)

    def read_schedule_notifications(self) -> dict:
        return self._core_request("/v1/schedule/notifications")

    def schedule_notification_action(self, payload: dict) -> dict:
        return self._core_request("/v1/schedule/notification-action", payload)

    def schedule_notification_command(self, payload: dict) -> dict:
        return self._core_request("/v1/schedule/notification-command", payload)

    def materialize_schedule(self, through: str) -> dict:
        return self._core_request("/v1/schedule/materialize", {"through": through})


    def _ensure_bridge_on_start(self) -> None:
        if not os.environ.get("OPENAI_API_KEY", "").strip():
            self.log(f"[{log_ts()}] 注意：目前環境裡沒有 OPENAI_API_KEY。")

        proc = start_bridge(self.cfg, self.log, logs_root=self.cfg.logs_dir, run_id=None)
        if proc is not None:
            self.proc_bridge = proc

        for _ in range(40):
            if port_is_open(self.cfg.bridge_host, self.cfg.bridge_port, 0.2):
                break
            time.sleep(0.2)

        if port_is_open(self.cfg.bridge_host, self.cfg.bridge_port):
            self.log(f"[{log_ts()}] Bridge 已上線：{self.cfg.bridge_url}")
        else:
            self.log(f"[{log_ts()}] Bridge 沒有成功上線，請查看 bridge log。")

    def toggle_bridge(self) -> None:
        with self.lifecycle.lock:
            if getattr(self.lifecycle, "closing", False):
                raise RuntimeError("owner_stopping")
            if self._stop_bridge_impl():
                self.lifecycle.suppressed.add("bridge")
                self.log(f"[{log_ts()}] 已停止自有 Bridge。")
                return
            if port_is_open(self.cfg.bridge_host, self.cfg.bridge_port):
                raise RuntimeError("Bridge listener is unverified; no owned process to stop.")
            self.log(f"[{log_ts()}] 正在啟動 Bridge...")
            self.lifecycle.suppressed.discard("bridge")
            self._ensure_bridge_on_start()

    def restart_bridge(self) -> None:
        with self.lifecycle.lock:
            if getattr(self.lifecycle, "closing", False):
                raise RuntimeError("owner_stopping")
            stopped = self._stop_bridge_impl()
            self.lifecycle.suppressed.discard("bridge")
            if not stopped and port_is_open(self.cfg.bridge_host, self.cfg.bridge_port):
                raise RuntimeError("Bridge listener is unverified; restart requires an owned process.")
            for _ in range(10):
                if not port_is_open(self.cfg.bridge_host, self.cfg.bridge_port, 0.2):
                    break
                time.sleep(0.2)
            if port_is_open(self.cfg.bridge_host, self.cfg.bridge_port):
                raise RuntimeError("Bridge port remains occupied by an unverified listener.")
            self._ensure_bridge_on_start()

    def translate_debug(self) -> dict:
        if not port_is_open(self.cfg.bridge_host, self.cfg.bridge_port):
            raise RuntimeError("Bridge 尚未啟動，無法測試 translate debug。")
        response = http_post_json(
            self.cfg.bridge_debug_url,
            {"text": "你好，這是一個 translate debug 測試。"},
            timeout=12.0,
        )
        self.log(f"[{log_ts()}] translate_debug => {response}")
        return response

    def _apply_history_choice_after_start(
        self,
        character: CharacterRecord,
        *,
        desired_history_uid: str,
        force_new_history: bool,
    ) -> dict:
        if not force_new_history and not (desired_history_uid or "").strip():
            return {"ok": True, "skipped": True}
        try:
            return self.apply_history_choice(
                wait_for_client=True,
                selected_character=character,
                desired_history_uid=desired_history_uid,
                force_new=force_new_history,
            )
        except Exception as exc:
            warning = f"Profile 已啟動，但聊天選擇未同步：{exc}"
            self.log(f"[{log_ts()}] {warning}")
            return {"ok": False, "warning": warning}

    def presentation_state(self) -> dict:
        from .presentation import presentation_descriptor
        return {"ok": True, "presentation": presentation_descriptor(self.cfg.open_llm_dir, self.selected_character())}

    def _check_voice_capability(self) -> bool:
        from .voice_client import readiness
        character = self.selected_character()
        try:
            voice = dict(self.cfg.voice_ids).get(character.yaml_path.stem if character else '', '')
            self.lifecycle.voice = readiness(self.cfg.voice_url, voice, timeout=1)
            return self.lifecycle.voice['state'] == 'available'
        except Exception as exc:
            self.lifecycle.voice = {"state": "unavailable", "reason": "中央語音目前不可用，文字對話仍可使用", "errorType": type(exc).__name__}
            return False

    def maintain_runtime(self) -> None:
        """Single-flight Qt worker, independent of the health probe cadence."""
        from .runtime_revision import inventory
        from .asset_inventory import capacity
        life = self.lifecycle
        boot, previous = life.boot_id, life.disk_inputs
        if life.closing:
            return
        # Only this worker uses the incremental cache. Startup, CLI adoption
        # and recovery each take independent full samples.
        scanned = inventory(self.cfg.root, cache=life.scan_cache)
        with life.lock:
            if self.lifecycle is not life or life.boot_id != boot or life.closing:
                return
            if life.disk_inputs is previous:
                life.check_inputs(scanned)
        capacity(self)
        if life.closing or self.lifecycle is not life or life.boot_id != boot:
            return
        if time.time() >= getattr(self, "_next_log_check", 0):
            from .log_lifecycle import maintain
            try:
                status = maintain(self.cfg, apply=True)
            except Exception as exc:
                status = dict(state="failed", reason=type(exc).__name__)
            with life.lock:
                if life.closing or self.lifecycle is not life or life.boot_id != boot:
                    return
                self._next_log_check = time.time() + (60 if status["state"] != "ready" else 3600)
                self.log_status = dict(status, next=int(self._next_log_check))

    def reconcile_runtime(self) -> dict:
        if self.lifecycle.closing or not self.lifecycle.lock.acquire(blocking=False):
            return self.lifecycle.snapshot()
        try:
            resolved = self.reconcile_profile_effect()
            self.lifecycle.checked_at = time.time()
            if self.cfg.tts_mode == 'central':
                self._check_voice_capability()
            if resolved and self.lifecycle.desired_running and not self.lifecycle.closing:
                from .runtime_health import reconcile
                reconcile(self)
            return self.lifecycle.snapshot()
        finally:
            self.lifecycle.lock.release()

    def start_profile(self, *, desired_history_uid: str = '', force_new_history: bool = False,
                      _automatic: bool = False, _bootstrap: bool = False) -> dict:
        def start():
            if not self.reconcile_profile_effect():
                raise RuntimeError("profile_effect_unknown")
            self._profile_effect = "unchanged"
            self._cold_attempt = False
            self._generated_before = None
            try:
                result = self._start_profile_impl(
                    desired_history_uid=desired_history_uid, force_new_history=force_new_history,
                    bootstrap=_bootstrap and not desired_history_uid and not force_new_history)
                self._profile_effect = "adopted"
                return result
            except Exception:
                if self._profile_effect == "unchanged":
                    self._restore_generated()
                raise
            finally:
                if self._profile_effect != "unknown":
                    self._generated_before = None

        return self.lifecycle.start(start, automatic=_automatic)

    def restore_selection(self, previous, health):
        (self.selected_character_key, self.selected_project_key, self.llm_model, self.thinking_power) = previous
        if (health[0] == "ready" and not self.lifecycle.closing
                and not getattr(self, "_cold_attempt", False)):
            phase, reason, self.lifecycle.desired_running, self.lifecycle.attempts, self.lifecycle.retry_at = health
            self.lifecycle.record(phase, reason)

    def reconcile_profile_effect(self):
        if getattr(self, "_profile_effect", "") != "unknown":
            return True
        effect = self._read_switch_effect()
        if effect == "unknown":
            return False
        if effect == "unchanged":
            self._restore_generated()
            if getattr(self, "_selection_before", None):
                self.restore_selection(*self._selection_before)
        elif not self.lifecycle.closing:
            if getattr(self, "_cold_attempt", False):
                self.start_preferred_pet()
            self.lifecycle.record("ready")
        self._profile_effect = effect
        self._selection_before = self._generated_before = None
        return True

    def _restore_generated(self):
        if self._generated_before is None:
            return
        path, previous, run_id, written = self._generated_before
        if path.read_bytes() != written:
            raise RuntimeError("Generated profile changed concurrently. Recovery needs review.")
        if previous is None:
            path.unlink()
        else:
            replace_generated(path, previous)
        self.current_run_id = run_id

    def ensure_profile_running(self) -> dict:
        """Recheck under the same lock as recovery, including late listener startup."""
        with self.lifecycle.lock:
            if self.lifecycle.closing:
                raise RuntimeError("owner_stopping")
            listening = port_is_open(self.cfg.llm_host, self.cfg.llm_port, 0.2)
            if listening:
                child = self.proc_llm.popen if self.proc_llm else None
                if (not child or child.poll() is not None or
                        get_listening_pid_windows(self.cfg.llm_port, self.cfg.llm_host) != child.pid):
                    raise RuntimeError("unverified_llm_listener")
                if self.lifecycle.phase == "ready":
                    if not self.proc_pet_electron or self.proc_pet_electron.poll() is not None:
                        self.start_preferred_pet()
                    return {"ok": True, "mode": "already-running"}
            # Only initial desktop startup can fall back to another configured actor.
            return self.start_profile(_bootstrap=not listening and not self.current_run_id)

    def retry_runtime(self) -> dict:
        if self.lifecycle.phase == 'ready' and port_is_open(self.cfg.llm_host, self.cfg.llm_port, 0.2):
            return {'ok': True, 'mode': 'already-running'}
        return self.start_profile()

    def start_desktop_services(self) -> None:
        """Existing Launcher owners run independently from Pet creation."""
        for name, owner in (("Core", self.core_runtime), ("Mail poller", self.mail_poller_runtime)):
            try:
                owner.start()
            except Exception as exc:
                self.log(f"{name} unavailable: {type(exc).__name__}")

    def _start_profile_impl(
        self,
        *,
        desired_history_uid: str = "",
        force_new_history: bool = False,
        bootstrap: bool = False,
    ) -> dict:
        character = self.selected_character()
        project = self.selected_project()
        if not character:
            raise ValueError("請先選擇角色。")
        if not project:
            raise ValueError("請先選擇專案。")

        self.start_desktop_services()
        if not port_is_open(self.cfg.bridge_host, self.cfg.bridge_port):
            self.log(f"[{log_ts()}] Bridge 尚未啟動，先補啟動。")
            self._ensure_bridge_on_start()
            if not port_is_open(self.cfg.bridge_host, self.cfg.bridge_port):
                raise RuntimeError("Bridge 仍未成功上線。")

        runtime_conf, char_cfg = self._prepare_runtime_profile(character, project, bootstrap=bootstrap)
        if runtime_conf is None or char_cfg is None:
            raise RuntimeError("runtime profile 準備失敗。")

        recovered = bootstrap and char_cfg.get("conf_uid") and char_cfg["conf_uid"] != character.conf_uid
        if port_is_open(self.cfg.llm_host, self.cfg.llm_port, 0.2):
            if recovered:
                raise RuntimeError("bootstrap_listener_changed")
            if self._try_hot_switch_profile(runtime_conf, char_cfg, character, project):
                self._profile_effect = "adopted"
                self._preload_profile_voice(character)
                pet_status = self.start_preferred_pet()
                history_result = self._apply_history_choice_after_start(
                    character,
                    desired_history_uid=desired_history_uid,
                    force_new_history=force_new_history,
                )
                result = {
                    "ok": True,
                    "mode": "hot-switch",
                    "history": history_result,
                    "pet": {
                        "pid": pet_status.get("pid"),
                        "instance_id": pet_status.get("instanceId"),
                    },
                }
                if history_result.get("warning"):
                    result["warning"] = history_result["warning"]
                return result
            if getattr(self, "_profile_effect", "") == "unknown":
                raise RuntimeError("profile_effect_unknown")
            raise RuntimeError("LLM 已在執行但無法熱切換；請先停止 profile 再重新啟動。")

        if recovered:
            # Preserve the healthy actor's own project and settings. No history
            # choice, pending operation or tool grant follows the failed actor.
            key, = (key for key, record in self.character_records.items() if record.conf_uid == char_cfg["conf_uid"])
            self.set_selected_character(key)
            character = self.selected_character()
            self.llm_model = self.cfg.openai_default_model
            self.thinking_power = "normal"
            self.log(f"[{log_ts()}] 預設角色無法載入，桌面改由 {character.conf_uid} 啟動。")

        self._cold_attempt = True
        previous_llm_pid = get_listening_pid_windows(self.cfg.llm_port)
        # The Work Panel is an independent presentation surface. Keep it alive
        # while TTS/LLM are restarted so backend readiness cannot make the UI
        # disappear during startup or profile changes.
        self.stop_profile(silent=True, stop_bridge=False, stop_pet=False, _internal=True)

        for name, host, port in [
            ("TTS", self.cfg.tts_host, self.cfg.tts_port),
            ("LLM", self.cfg.llm_host, self.cfg.llm_port),
        ]:
            if name == "TTS" and getattr(self.cfg, "tts_mode", "legacy") == "central":
                continue
            closed, message = self._wait_for_port_closed(name, host, port, timeout_s=15.0)
            if not closed:
                raise RuntimeError(message)

        if self.cfg.tts_mode == 'central':
            self._preload_profile_voice(character)
            self._check_voice_capability()
            self.proc_tts = None
        else:
            self._start_legacy_profile_tts(character, char_cfg)

        self.proc_llm = start_llm(
            self.cfg, self.log, logs_root=self.cfg.logs_dir,
            core_environment=self.core_runtime.child_environment(),
            run_id=self.current_run_id or "manual",
        )
        self._pending_switch = (runtime_conf.get("launcher_profile_id"), char_cfg.get("conf_uid"),
                                char_cfg.get("active_project_id", ""), None, self.proc_llm.popen)
        self._profile_effect = "unknown"
        llm_ready, llm_message = self._wait_for_service_ready(
            "LLM", self.cfg.llm_host, self.cfg.llm_port, self.proc_llm,
            timeout_s=35.0, previous_pid=previous_llm_pid,
        )
        if not llm_ready:
            self._profile_effect = self._read_switch_effect()
            if self._profile_effect != "adopted":
                raise RuntimeError(llm_message)
        self._profile_effect = "adopted"
        self.log(f"[{log_ts()}] {llm_message}：{self.cfg.llm_url}")
        self._loaded_desktop_actors = {char_cfg.get("conf_uid"), *runtime_conf.get("desktop_agents", {})}
        pet_status = self.start_preferred_pet()
        history_result = self._apply_history_choice_after_start(
            character, desired_history_uid=desired_history_uid, force_new_history=force_new_history,
        )
        return {"ok": True, "mode": "fresh-start", "history": history_result,
                "pet": {"pid": pet_status.get("pid"), "instance_id": pet_status.get("instanceId")},
                "warning": history_result.get("warning", ""), "voice": dict(self.lifecycle.voice)}

    def _preload_profile_voice(self, character) -> None:
        if self.cfg.tts_mode != 'central':
            return
        from .voice_client import preload_async
        voice = dict(self.cfg.voice_ids).get(character.yaml_path.stem, '')
        if voice:
            # Formal Qt owner supplies _append_log_threadsafe -> log_signal.emit.
            # The worker never receives widgets or mutates lifecycle/UI state.
            try:
                preload_async(self.cfg.voice_url, voice, self.log)
            except Exception as exc:
                self.log(f"中央語音 model_preload 未啟動 error_type={type(exc).__name__}；文字啟動不受影響")

    def _start_legacy_profile_tts(self, character, char_cfg) -> None:
        self.proc_tts = start_tts(
            self.cfg,
            self.log,
            character_name=character.yaml_path.stem,
            logs_root=self.cfg.logs_dir,
            run_id=self.current_run_id or "manual",
        )
        self.log(f"[{log_ts()}] TTS 已啟動，等待 smoke test 成功...")
        tts_ready, tts_message = self._wait_for_tts_smoke_ready(
            self.proc_tts,
            char_cfg,
            timeout_s=120.0,
        )
        if not tts_ready:
            self.stop_profile(silent=True, stop_pet=False, _internal=True)
            raise RuntimeError(tts_message)
        self.log(f"[{log_ts()}] TTS smoke test：{tts_message}")

    def stop_profile(self, *, silent: bool = False, stop_bridge: bool = True, stop_pet: bool = True, _internal: bool = False) -> None:
        if not _internal:
            self.lifecycle.desired_running = False
        with self.lifecycle.lock:
            if not _internal:
                self.lifecycle.desired_running = False
            self._stop_profile_impl(silent=silent, stop_bridge=stop_bridge, stop_pet=stop_pet)
            if not _internal:
                self.lifecycle.record('stopped')

    def _stop_profile_impl(
        self,
        *,
        silent: bool = False,
        stop_bridge: bool = True,
        stop_pet: bool = True,
    ) -> None:
        if stop_pet:
            self.stop_pet_electron(silent=silent)

        for attr, name in (("proc_llm", "LLM"), ("proc_tts", "TTS")):
            proc = getattr(self, attr)
            if proc:
                proc.stop()
                setattr(self, attr, None)
                if not silent:
                    self.log(f"[{log_ts()}] 已停止 {name}。")

        # A listener is not process ownership. Only held ManagedProc instances
        # above may be stopped; never clear a newly occupied port by PID.

        if stop_bridge:
            if self._stop_bridge_impl() and not silent:
                self.log(f"[{log_ts()}] 已停止自有 Bridge。")

    def _prepare_runtime_profile(
        self,
        character: CharacterRecord,
        project: ProjectDefinition,
        *,
        bootstrap: bool = False,
    ) -> tuple[Optional[Dict[str, object]], Optional[Dict[str, object]]]:
        registered = getattr(self, "desktop_agents", {})
        errors, warnings = ([], []) if registered else validate_profile_assets(self.cfg, character.yaml_path)
        for warning in warnings:
            self.log(f"[{log_ts()}] 警告：{warning}")
        if errors:
            self.log(f"[{log_ts()}] 角色設定檢查失敗：{character.yaml_path.name}")
            for error in errors:
                self.log(f"[{log_ts()}]   - {error}")
            return None, None

        self.log(
            f"[{log_ts()}] 準備 runtime conf：{character.conf_name} / {project.display_name}"
        )
        try:
            from .agent_profiles import compose_desktop
            runtime_conf, char_cfg = compose_desktop(
                self.cfg, character, project, agents=getattr(self, "desktop_agents", {}),
                records=self.character_records, projects=self.project_records,
                thinking=self.thinking_power, model=self.llm_model, builder=build_runtime_conf,
                bootstrap=bootstrap, warn=lambda message: self.log(f"[{log_ts()}] 警告：{message}"),
            )
            for actor, reason in runtime_conf.get("desktop_agent_failures", {}).items():
                self.log(f"Agent {actor} 未載入 ({reason})")
            path = self.cfg.runtime_conf_path
            previous = path.read_bytes() if path.exists() else None
            write_runtime_conf(path, runtime_conf)
            self._generated_before = (path, previous, self.current_run_id, path.read_bytes())
            conf_uid = str(char_cfg.get("conf_uid") or "").strip()
            ts = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            self.current_run_id = f"{ts}_{conf_uid or character.yaml_path.stem}"
            self.log(f"[{log_ts()}] runtime conf: {self.cfg.runtime_conf_path}")
            self.log(f"[{log_ts()}] active_project_id: {char_cfg.get('active_project_id', '')}")
            self.log(f"[{log_ts()}] thinking_power: {self.thinking_power}")
            self.log(f"[{log_ts()}] llm_model: {self.llm_model}")
            return runtime_conf, char_cfg
        except Exception as exc:
            self.log(f"[{log_ts()}] 準備 runtime conf 失敗：{type(exc).__name__}")
            return None, None

    def _try_hot_switch_profile(
        self,
        runtime_conf: Dict[str, object],
        char_cfg: Dict[str, object],
        character: CharacterRecord,
        project: ProjectDefinition,
    ) -> bool:
        self.log(
            f"[{log_ts()}] 偵測到 LLM 已在執行，嘗試熱切換 {character.conf_name} / {project.display_name}。"
        )
        try:
            status = http_get_json(self.llm_launcher_endpoint("/launcher/status"), timeout=5.0)
        except Exception as exc:
            self.log(f"[{log_ts()}] 讀取熱切換狀態失敗：{exc}")
            return False

        if not bool(status.get("can_hot_switch")):
            self.log(f"[{log_ts()}] 目前不能熱切換：{status.get('reason') or 'unknown'}")
            return False

        if self._should_restart_tts_for_switch(status, char_cfg):
            if not self._restart_tts_runtime(character, char_cfg):
                return False

        payload = {
            "request_id": runtime_conf["launcher_profile_id"],
            "profile_owner": status.get("profile_owner", ""),
            "runtime_config": runtime_conf,
            "target_client_uid": status.get("target_client_uid"),
            "trigger_source": "launcher-qt",
        }
        try:
            result = http_post_json(
                f"{self.cfg.llm_url}/launcher/switch-profile",
                payload,
                timeout=20.0,
            )
        except Exception as exc:
            self.log(f"[{log_ts()}] 熱切換未收到成功回執 ({type(exc).__name__})")
            self._profile_effect = "unknown"
            self._pending_switch = (payload["request_id"], char_cfg["conf_uid"],
                                    char_cfg.get("active_project_id", ""), status, None)
            self._profile_effect = self._read_switch_effect()
            return self._profile_effect == "adopted"

        if result.get("ok") is not True:
            return False
        self.log(f"[{log_ts()}] {result.get('message') or '熱切換完成。'}")
        return True

    def _read_switch_effect(self):
        request, uid, project, before, child = self._pending_switch
        if child is not None and child.poll() is not None:
            # A late listener from a different owner cannot prove this child adopted.
            if not port_is_open(self.cfg.llm_host, self.cfg.llm_port, 0.2):
                return "unchanged"
        try:
            status = http_get_json(self.llm_launcher_endpoint("/launcher/status"), timeout=5.0)
        except Exception:
            return "unknown"
        receipt = status.get("last_switch") or {}
        correlated = receipt.get("request_id") == request
        if status.get("switches_in_flight") or (correlated and receipt.get("state") == "pending"):
            return "unknown"
        if correlated and receipt.get("state") == "rejected":
            return "unchanged"
        if child is not None and status.get("backend_pid") != child.pid:
            return "unknown"

        def identity(snapshot, prefix):
            return (snapshot.get(prefix + "profile_id"), snapshot.get(prefix + "conf_uid"),
                    snapshot.get(prefix + "active_project_id"),
                    (snapshot.get(prefix + "persona") or {}).get("content_digest"))

        effective = identity(status, "default_")
        if status.get("target_client_uid") and identity(status, "") != effective:
            return "unknown"
        generation, actor, active_project, version = effective
        if (actor, active_project) == (uid, project) and version:
            if generation == request or (correlated and receipt.get("state") == "adopted"
                                         and receipt.get("content_digest") == version):
                return "adopted"
        # An idle GET can overtake a delayed POST. Settle only the original ID
        # under the backend publication lock, then compare the returned generation.
        old_owner = (before or {}).get("profile_owner")
        owner = status.get("profile_owner")
        if (old_owner and owner and generation and version and status.get("switches_in_flight") == []
                and effective == identity(before, "default_")):
            if owner != old_owner:
                # The original POST is bound to its old owner and cannot apply here.
                return "unchanged"
            try:
                settled = http_post_json(f"{self.cfg.llm_url}/launcher/switch-profile",
                                         {"action": "settle", "request_id": request,
                                          "profile_owner": owner, "target_client_uid": status.get("target_client_uid")}, timeout=5.0)
            except Exception:
                return "unknown"
            if (settled.get("settled_request_id") == request and settled.get("profile_owner") == owner
                    and identity(settled, "default_") == effective
                    and (not settled.get("target_client_uid") or identity(settled, "") == effective)):
                return "unchanged"
        return "unknown"

    def _should_restart_tts_for_switch(self, status: dict, char_cfg: Dict[str, object]) -> bool:
        if getattr(self.cfg, "tts_mode", "legacy") == "central":
            return True
        if not port_is_open(self.cfg.tts_host, self.cfg.tts_port, 0.2):
            return True
        desired_conf_uid = str(char_cfg.get("conf_uid") or "").strip()
        desired_conf_name = str(char_cfg.get("conf_name") or "").strip()
        current_conf_uid = str(status.get("conf_uid") or status.get("default_conf_uid") or "").strip()
        current_conf_name = str(status.get("conf_name") or status.get("default_conf_name") or "").strip()
        if desired_conf_uid and current_conf_uid:
            return desired_conf_uid != current_conf_uid
        if desired_conf_name and current_conf_name:
            return desired_conf_name != current_conf_name
        return True

    def _restart_tts_runtime(self, character: CharacterRecord, char_cfg: Dict[str, object]) -> bool:
        if getattr(self.cfg, "tts_mode", "legacy") == "central":
            self._check_voice_capability()
            return True  # Voice is optional; a hot switch must still work without it.
        self.log(f"[{log_ts()}] 重新載入 TTS：{character.yaml_path.stem}")
        self._stop_tts_impl(kill_external=True)
        closed, message = self._wait_for_port_closed(
            "TTS",
            self.cfg.tts_host,
            self.cfg.tts_port,
            timeout_s=15.0,
        )
        if not closed:
            self.log(f"[{log_ts()}] TTS 關閉等待失敗：{message}")
            return False
        try:
            self.proc_tts = start_tts(
                self.cfg,
                self.log,
                character_name=character.yaml_path.stem,
                logs_root=self.cfg.logs_dir,
                run_id=self.current_run_id or "manual",
            )
        except Exception as exc:
            self.log(f"[{log_ts()}] TTS 重新載入失敗：{exc}")
            return False
        ready, ready_message = self._wait_for_tts_smoke_ready(self.proc_tts, char_cfg, timeout_s=120.0)
        if not ready:
            self.log(f"[{log_ts()}] TTS 重新載入後沒有成功上線：{ready_message}")
            return False
        self.log(f"[{log_ts()}] TTS 熱切換 smoke test：{ready_message}")
        return True

    def _recent_process_log_excerpt(self, proc: Optional[ManagedProc], *, max_lines: int = 10) -> str:
        if not proc or max_lines <= 0:
            return ""
        try:
            if isinstance(proc, ManagedProc) and proc.popen and proc.popen.poll() is not None:
                proc.close()
            path = proc.combined_path
            if path is None:
                return ""
            with path.open("rb") as file:
                offset = max(0, file.seek(0, os.SEEK_END) - 64 * 1024)
                file.seek(offset)
                data = file.read(64 * 1024)
            if offset:
                data = b"[...]" + data
            lines = data.decode("utf-8", "replace").splitlines()
        except Exception:
            from .procs import record_capture_failure
            record_capture_failure("excerpt")
            return "[diagnostic excerpt unavailable]"
        tail = [line.rstrip() for line in lines[-max_lines:] if line.strip()]
        return "\n".join(tail)

    def _startup_diagnostics(self, proc):
        excerpt = self._recent_process_log_excerpt(proc)
        where = f"\nlog={proc.diagnostic_location}" if isinstance(proc, ManagedProc) else ""
        return where + (f"\n{excerpt}" if excerpt else "")

    def _wait_for_port_closed(self, name: str, host: str, port: int, *, timeout_s: float) -> tuple[bool, str]:
        deadline = time.time() + timeout_s
        last_pid: Optional[int] = None
        while time.time() < deadline:
            pid = get_listening_pid_windows(port)
            if pid:
                last_pid = pid
            if not port_is_open(host, port, 0.2):
                return True, f"{name} port {port} 已釋放"
            time.sleep(0.25)
        pid = get_listening_pid_windows(port) or last_pid
        if pid:
            return False, f"{name} port {port} 仍被占用（PID={pid}）"
        return False, f"{name} port {port} 在 {timeout_s:.0f}s 內沒有釋放"

    def _wait_for_service_ready(
        self,
        name: str,
        host: str,
        port: int,
        proc: Optional[ManagedProc],
        *,
        timeout_s: float,
        previous_pid: Optional[int] = None,
        stable_hits_required: int = 3,
    ) -> tuple[bool, str]:
        deadline = time.time() + timeout_s
        stable_hits = 0
        while time.time() < deadline:
            if proc and proc.popen and proc.popen.poll() is not None:
                message = f"{name} 程序提前結束，exit code={proc.popen.returncode}"
                return False, message + self._startup_diagnostics(proc)
            listener_pid = get_listening_pid_windows(port)
            is_open = port_is_open(host, port, 0.2)
            if is_open and listener_pid and previous_pid and listener_pid == previous_pid:
                stable_hits = 0
                time.sleep(0.25)
                continue
            if is_open:
                stable_hits += 1
                if stable_hits >= stable_hits_required:
                    return True, f"{name} 已上線（PID={listener_pid}）" if listener_pid else f"{name} 已上線"
            else:
                stable_hits = 0
            time.sleep(0.25)
        message = f"{name} 在 {timeout_s:.0f}s 內沒有成功上線"
        return False, message + self._startup_diagnostics(proc)

    def _wait_for_tts_smoke_ready(
        self,
        proc: Optional[ManagedProc],
        char_cfg: Dict[str, object],
        *,
        timeout_s: float,
    ) -> tuple[bool, str]:
        deadline = time.time() + timeout_s
        last_probe_message = ""
        if getattr(self.cfg, "tts_mode", "legacy") == "central":
            return probe_tts(self.cfg, char_cfg, logs_root=self.cfg.logs_dir,
                             run_id=self.current_run_id or "manual", request_timeout_s=180)
        saw_port = False
        while time.time() < deadline:
            if proc and proc.popen and proc.popen.poll() is not None:
                message = f"TTS 啟動後提前結束，exit code={proc.popen.returncode}"
                return False, message + self._startup_diagnostics(proc)
            if not port_is_open(self.cfg.tts_host, self.cfg.tts_port, 0.2):
                time.sleep(0.4)
                continue
            saw_port = True
            ok, message = probe_tts(
                self.cfg,
                char_cfg,
                logs_root=self.cfg.logs_dir,
                run_id=self.current_run_id or "manual",
                request_timeout_s=25.0,
            )
            if ok:
                return True, message
            last_probe_message = message
            time.sleep(1.0)
        message = f"TTS port 已開，但 {timeout_s:.0f}s 內 smoke test 沒成功" if saw_port else f"TTS 在 {timeout_s:.0f}s 內沒有成功開 port"
        if last_probe_message:
            message += f"：{last_probe_message}"
        return False, message + self._startup_diagnostics(proc)

    def _pet_electron_runtime(self) -> tuple[Optional[Path], Optional[str]]:
        pet_dir = self.cfg.pet_electron_dir
        if not pet_dir.exists():
            return None, "找不到 pet-electron 專案資料夾。"
        electron_exe = pet_dir / "node_modules" / "electron" / "dist" / "electron.exe"
        if electron_exe.exists():
            return electron_exe, None
        package_json = pet_dir / "package.json"
        if package_json.exists():
            return None, f"pet-electron 尚未安裝依賴，請先在 {pet_dir} 執行 npm install。"
        return None, "pet-electron 缺少 package.json。"

    @staticmethod
    def _validate_pet_shell_status(status: object) -> dict:
        if not isinstance(status, dict) or status.get("ok") is not True:
            raise PetShellIdentityError("Pet control status is not ready.")
        if str(status.get("service") or "") != PET_CONTROL_SERVICE:
            raise PetShellIdentityError("tcp:23567 is not the Kuro Pet control service.")
        try:
            protocol_version = int(status.get("protocolVersion"))
        except (TypeError, ValueError) as exc:
            raise PetShellIdentityError("Kuro Pet control protocol version is missing.") from exc
        if protocol_version != PET_CONTROL_PROTOCOL_VERSION:
            raise PetShellIdentityError(
                f"Unsupported Kuro Pet control protocol version: {protocol_version}."
            )
        try:
            pid = int(status.get("pid"))
        except (TypeError, ValueError) as exc:
            raise PetShellIdentityError("Kuro Pet control PID is missing.") from exc
        if pid <= 0:
            raise PetShellIdentityError("Kuro Pet control PID is invalid.")
        if not str(status.get("instanceId") or "").strip():
            raise PetShellIdentityError("Kuro Pet control instance ID is missing.")
        return status

    def _read_pet_shell_status(self, *, timeout: float = 0.8, actor: str = "") -> dict:
        from urllib.parse import urlencode
        path = "/status?" + urlencode({"agent_id": actor}) if actor else "/status"
        status = http_get_json(self.pet_control_endpoint(path), timeout=timeout)
        self._validate_pet_shell_status(status)
        if actor and (status.get("agentId") != actor or not status.get("presentationInstance")):
            raise PetShellIdentityError("Pet actor or presentation mismatch.")
        if not status.get("sourceRoot") or Path(str(status["sourceRoot"])).resolve() != self.cfg.root.resolve():
            raise PetShellIdentityError("Pet shell source root does not match this Launcher.")
        if os.name == "nt":
            listener_pid = get_listening_pid_windows(self.cfg.pet_control_port, self.cfg.pet_control_host)
            if listener_pid != int(status["pid"]):
                raise PetShellIdentityError("Pet control listener ownership could not be verified.")
        proc = self.proc_pet_electron
        if proc is not None and proc.poll() is None:
            if int(status["pid"]) != proc.pid or status["instanceId"] != self._pet_instance_id:
                raise PetShellIdentityError("Pet shell instance does not match the tracked child.")
        return status

    def _reconcile_tracked_pet_process(self) -> None:
        proc = self.proc_pet_electron
        if proc is None:
            return
        exit_code = proc.poll()
        if exit_code is None:
            return
        pid = int(proc.pid)
        self.proc_pet_electron = None
        self._pet_instance_id = ""
        if getattr(self, "_pet_output", None) is not None:
            self._pet_output.close()
            self._pet_output = None
        if self._last_pet_exit_pid != pid:
            self._last_pet_exit_pid = pid
            self.log(f"[{log_ts()}] Kuro Pet shell 已退出：pid={pid}，exit_code={exit_code}")

    def _spawn_pet_electron_locked(self) -> subprocess.Popen:
        runtime_exe, reason = self._pet_electron_runtime()
        if runtime_exe is None:
            raise RuntimeError(reason or "找不到 Kuro Pet Electron runtime。")

        creationflags = 0
        if os.name == "nt":
            creationflags = (
                getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        popen_kwargs = windows_hidden_subprocess_kwargs(creationflags)
        env = os.environ.copy()
        env.pop("KURO_DESKTOP_OWNER", None)
        env["KURO_DESKTOP_OWNER"] = "qt"
        env.pop("KURO_LAUNCHER_CONTROL_TOKEN", None)
        env.pop("KURO_LAUNCHER_CONTROL_URL", None)
        env.pop("KURO_PRESENTATION", None)
        env.pop("KURO_PRESENTATIONS", None)
        env.pop("KURO_PREVIEW_VOICES", None)
        if getattr(self, "desktop_agents", None):
            from .agent_profiles import presentation_bindings
            bindings = presentation_bindings(self.cfg, self.character_records, self._presentation_agents())
            env["KURO_PRESENTATIONS"] = json.dumps(bindings, ensure_ascii=True)
        else:
            voices = dict(getattr(self.cfg, "voice_ids", {}))
            env["KURO_PREVIEW_VOICES"] = json.dumps({
                role.conf_uid: voices[role.yaml_path.stem]
                for role in getattr(self, "character_records", {}).values() if role.yaml_path.stem in voices
            }, ensure_ascii=True)
        env["KURO_BACKEND_BASE_URL"] = self.cfg.llm_url
        try:
            env["KURO_PRESENTATION"] = json.dumps(self.presentation_state()['presentation'], ensure_ascii=True)
        except (ValueError, OSError) as exc:
            self.log(f"Live2D bootstrap unavailable: {type(exc).__name__}")
        env["KURO_BACKEND_WS_URL"] = f"ws://{self.cfg.llm_host}:{self.cfg.llm_port}/client-ws?client_role=pet-presentation"
        env["KURO_PET_CONTROL_HOST"] = self.cfg.pet_control_host
        env["KURO_PET_CONTROL_PORT"] = str(self.cfg.pet_control_port)
        instance_id = uuid.uuid4().hex
        env["KURO_PET_INSTANCE_ID"] = instance_id
        env["KURO_PET_CAPTURED_LOG"] = "1"
        # Settings own the handoff path; inherited env must not bypass disabled.
        for key in ("KURO_CORE_URL", "KURO_CORE_TOKEN", "KURO_CORE_INSTANCE",
                    "KURO_MAIL_STATUS_FILE", "KURO_MAIL_WORK_FILE", "KURO_MAIL_POLLER_OWNER"):
            env.pop(key, None)
        log_path = self.cfg.logs_dir / "pet-electron" / f"{instance_id}.log"
        output = spawn_diagnostic(
            "pet-electron", [str(runtime_exe), "."], log_path, self.cfg.logs_dir,
            merged=True, cwd=str(self.cfg.pet_electron_dir), close_fds=True, env=env, **popen_kwargs,
        )
        proc = output.popen
        self._pet_output = output
        self._pet_instance_id = instance_id
        self.proc_pet_electron = proc
        self._last_pet_exit_pid = None
        self.log(
            f"[{log_ts()}] 已啟動 Kuro Pet shell：pid={proc.pid}，cwd={self.cfg.pet_electron_dir}"
        )
        return proc

    def _wait_for_pet_shell_ready_locked(
        self,
        proc: subprocess.Popen,
        *,
        timeout_s: float,
    ) -> dict:
        deadline = time.monotonic() + max(0.5, float(timeout_s))
        last_error = "Pet control server 尚未回應。"
        while time.monotonic() < deadline:
            exit_code = proc.poll()
            if exit_code is not None:
                output = getattr(self, "_pet_output", None)
                self._reconcile_tracked_pet_process()
                where = f"，log={output.diagnostic_location}" if output else ""
                raise RuntimeError(
                    f"Kuro Pet shell 啟動後提前退出：pid={proc.pid}，exit_code={exit_code}{where}"
                )
            try:
                return self._read_pet_shell_status(timeout=0.6)
            except PetShellIdentityError:
                raise
            except Exception as exc:
                last_error = str(exc)
            time.sleep(0.2)
        output = getattr(self, "_pet_output", None)
        where = f"，log={output.diagnostic_location}" if output else ""
        raise RuntimeError(f"Kuro Pet shell 在 {timeout_s:.1f}s 內未 ready：{last_error}{where}")

    def _ensure_pet_shell_ready_locked(self, *, timeout_s: float = 15.0) -> dict:
        self._reconcile_tracked_pet_process()
        proc = self.proc_pet_electron

        if proc is None:
            try:
                status = self._read_pet_shell_status(timeout=0.6)
            except PetShellIdentityError:
                raise
            except Exception as exc:
                if port_is_open(self.cfg.pet_control_host, self.cfg.pet_control_port, 0.2):
                    raise RuntimeError(
                        "Pet control port 已被占用，但無法驗證為 Kuro Pet shell；不會沿用或終止該程序。"
                    ) from exc
            else:
                self.log(
                    f"[{log_ts()}] 已沿用驗證完成的 Kuro Pet shell："
                    f"pid={status.get('pid')}，instance={status.get('instanceId')}"
                )
                return status
            proc = self._spawn_pet_electron_locked()

        return self._wait_for_pet_shell_ready_locked(proc, timeout_s=timeout_s)

    def _presentation_agents(self):
        agents = getattr(self, "desktop_agents", {})
        loaded = getattr(self, "_loaded_desktop_actors", None)
        return {uid: spec for uid, spec in agents.items() if loaded is None or uid in loaded}

    def start_preferred_pet(self) -> dict:
        from .config import pet_enabled
        if self.lifecycle.closing or not pet_enabled(self.cfg.root / "kuro_launcher.settings.yaml"):
            return {}
        agents = self._presentation_agents()
        if getattr(self, "desktop_agents", None) and all(spec.headless for spec in agents.values()):
            return {}
        status = self.launch_pet_electron()
        if not agents:
            self.apply_outfit(wait_for_shell=True)
        return status

    def launch_pet_electron(self) -> dict:
        with self._pet_lifecycle_lock:
            status = self._ensure_pet_shell_ready_locked()
            if not getattr(self, "desktop_agents", None):
                self.run_pet_command("set-presentation", {
                    "presentation": self.presentation_state()["presentation"],
                    "expectedInstanceId": status["instanceId"],
                })
        self.log(
            f"[{log_ts()}] Kuro Pet shell ready："
            f"pid={status.get('pid')}，instance={status.get('instanceId')}"
        )
        return status


    def stop_pet_electron(self, *, silent: bool = False) -> None:
        stopped = False
        with self._pet_lifecycle_lock:
            self._reconcile_tracked_pet_process()
            proc = self.proc_pet_electron
            if proc is not None and proc.poll() is None:
                taskkill_tree(proc.pid)
                proc.wait(timeout=4)
                stopped = True
            elif port_is_open(self.cfg.pet_control_host, self.cfg.pet_control_port, 0.2):
                self.log(f"[{log_ts()}] Pet control port 有 listener，拒絕終止未知程序。")
            self.proc_pet_electron = None
            self._pet_instance_id = ""
            if getattr(self, "_pet_output", None) is not None:
                self._pet_output.close()
                self._pet_output = None
        if stopped and not silent:
            self.log(f"[{log_ts()}] 已停止自製桌寵殼。")

    def apply_outfit(self, *, wait_for_shell: bool = False) -> None:
        outfit_value = 1 if self.outfit_id == "hoodie" else 0
        outfit_label = "帽T" if self.outfit_id == "hoodie" else "原版"
        if wait_for_shell:
            for _ in range(30):
                if port_is_open(self.cfg.pet_control_host, self.cfg.pet_control_port, 0.25):
                    break
                time.sleep(0.25)
        try:
            http_post_json(
                self.pet_control_endpoint("/command"),
                {
                    "action": "set-outfit",
                    "agentId": self.focused_actor(),
                    "outfitId": self.outfit_id,
                    "parameterId": "Param10",
                    "value": outfit_value,
                },
                timeout=5.0,
            )
            self.log(f"[{log_ts()}] 已切換服裝：{outfit_label}")
        except Exception as exc:
            self.log(f"[{log_ts()}] 切換服裝失敗：{exc}")
            raise RuntimeError(f"切換服裝失敗：{exc}") from exc

    def pet_playback(self, change=None, *, actor="") -> dict:
        """Return only acknowledged Pet settings. A submitted command alone proves nothing."""
        try:
            focused = self.focused_actor()
            actor = actor or focused
            if focused and actor != focused:
                return {"ok": False, "error": "stale-playback"}
            binding = getattr(self, "desktop_agents", {}).get(actor)
            headless = bool(binding and binding.headless)
            if change is None:
                reply = http_get_json(self.pet_control_endpoint("/status"), timeout=1.5)
                instance = reply.get("instanceId")
            else:
                body = dict(change)
                instance = body.pop("instanceId")
                body["expectedInstanceId"] = instance
                if headless and body["action"] != "set-playback":
                    return {"ok": False, "error": "preview-unavailable"}
                if focused and not headless:
                    body["agentId"] = actor
                if body["action"] in {"preview-voice", "preview-controls"}:
                    live = http_get_json(self.llm_launcher_endpoint("/launcher/status"), timeout=2)
                    if getattr(self, "desktop_agents", None):
                        agent = self.desktop_agents.get(actor)
                        row = next((item for item in live.get("agents", []) if item["agent_id"] == actor), {})
                        record = next((item for item in self.character_records.values() if item.conf_uid == actor), None)
                        voice = dict(self.cfg.voice_ids).get(record.yaml_path.stem) if record else None
                        if (not agent or agent.headless or agent.silent or not voice or voice != row.get("voice")
                                or row.get("status") != "ready" or not row.get("presentations")):
                            return {"ok": False, "error": "preview-unavailable"}
                        if row.get("busy") or row.get("paused") or live.get("switches_in_flight"):
                            return {"ok": False, "error": "preview-busy"}
                    else:
                        voice = dict(self.cfg.voice_ids).get(live.get("conf_name"))
                        if not actor or actor != live.get("conf_uid") or not voice or voice != live.get("voice_id"):
                            return {"ok": False, "error": "preview-unavailable"}
                        if live.get("reason") != "idle" or live.get("switches_in_flight"):
                            return {"ok": False, "error": "preview-busy"}
                    body.update(confUid=actor, voice=voice)
                reply = http_post_json(self.pet_control_endpoint("/command"), body, timeout=5)
                if reply.get("ok") is not True:
                    reason = reply.get("result", {}).get("error")
                    return {"ok": False, "error": reason if reason in (
                        "preview-unavailable", "preview-busy", "playback-save-failed",
                        "stale-playback") else "playback-unconfirmed"}
            renderer = reply.get("renderer", {})
            value = renderer.get("playback", {})
            if (reply.get("ok") is not True or not instance or not renderer.get("available")
                    or value.get("applied") is not True):
                return {"ok": False, "error": "playback-unconfirmed"}
            if change is not None and change["action"] in {"preview-voice", "preview-controls"}:
                if value.get("confUid") != actor or value.get("preview") not in ("starting", "playing", "ended"):
                    return {"ok": False, "error": "preview-unavailable"}
            if change is not None and change["action"] == "set-playback":
                if (value["volume"] != change["volume"] or value["revision"] != change["revision"] + 1
                        or value["restore"] != (change["volume"] or change["restore"])
                        or (change["commit"] and value["persisted"] is not True)):
                    return {"ok": False, "error": "playback-unconfirmed"}
            if headless:
                # The desktop gain can be acknowledged by any renderer. Its
                # private preview status never belongs to this text-only actor.
                value = dict(value, confUid=actor, preview="unavailable", busy=False)
            elif focused and value.get("confUid") != actor:
                return {"ok": False, "error": "playback-unconfirmed"}
            return dict(ok=True, instanceId=instance, connected=bool(renderer.get("wsConnected")),
                        previewAvailable=(value.get("previewAvailable") is True and not headless
                                          and not (binding and binding.silent)),
                        **{key: value[key] for key in ("volume", "restore", "revision", "persisted",
                                                       "preview", "busy", "confUid", "audioVolume")})
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            return {"ok": False, "error": "playback-unconfirmed"}

    def run_pet_command(self, action: str, payload: Optional[dict] = None) -> dict:
        body = {"action": action}
        if self.focused_actor():
            body["agentId"] = self.focused_actor()
        if payload:
            body.update(payload)
        if body.get("agentId"):
            target = getattr(self, "pet_agents", {}).get(body["agentId"]) or {}
            if target.get("presentationInstance"):
                body.setdefault("expectedPresentation", target["presentationInstance"])
            if getattr(self, "_pet_instance_id", ""):
                body.setdefault("expectedInstanceId", self._pet_instance_id)
        result = http_post_json(self.pet_control_endpoint("/command"), body, timeout=5.0)
        if not isinstance(result, dict) or result.get("ok") is not True:
            if not isinstance(result, dict):
                raise RuntimeError("Pet command response is invalid")
            inner = result.get("result") if isinstance(result.get("result"), dict) else {}
            message = result.get("message") or inner.get("error") or "pet command failed"
            raise RuntimeError(str(message))
        self.log(f"[{log_ts()}] {result.get('message') or f'已送出 {action}'}")
        return result

    def set_pet_toggle(self, action: str, enabled: bool) -> dict:
        allowed = {
            "mic-toggle",
            "toggle-camera",
            "toggle-screen",
            "set-game-mode",
            "set-live2d-inspector",
            "set-force-ignore-mouse",
        }
        if action not in allowed:
            raise ValueError(f"Unsupported pet toggle action: {action}")
        return self.run_pet_command(action, {"enabled": bool(enabled)})

    def interrupt_pet(self) -> dict:
        return self.run_pet_command("stop-playback")

    def show_pet(self) -> dict:
        return self.run_pet_command("show-pet")

    def move_pet_next_display(self) -> dict:
        return self.run_pet_command("move-next-display")

    def reload_pet_frontend(self) -> dict:
        return self.run_pet_command("reload-frontend")

    def apply_pet_backend_config(
        self,
        *,
        base_url: Optional[str] = None,
        ws_url: Optional[str] = None,
        reload: bool = True,
    ) -> dict:
        base_url = (base_url or self.cfg.llm_url).strip()
        ws_url = (ws_url or f"ws://{self.cfg.llm_host}:{self.cfg.llm_port}/client-ws").strip()
        if not base_url or not ws_url:
            raise ValueError("桌寵後端 Base URL 和 WebSocket URL 不可空白。")
        result = http_post_json(
            self.pet_control_endpoint("/backend-config"),
            {
                "baseUrl": base_url,
                "wsUrl": ws_url,
                "reload": bool(reload),
            },
            timeout=8.0,
        )
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise RuntimeError("Pet backend configuration failed; renderer readiness is unverified")
        self.log(f"[{log_ts()}] {result.get('message') or '已套用桌寵後端端點。'}")
        return result


    def appearance(self, actor):
        if getattr(self, "desktop_agents", None):
            return self.actor_controls.get(actor, {"expressions": {}, "outfits": {}})
        # Original single-character launcher.
        return dict(expressions=EXPRESSION_PRESETS, outfits={
            name: dict(parameterId="Param10", value=index, label=name)
            for index, name in enumerate(("normal", "hoodie"))})

    def expression_options(self) -> tuple[tuple[str, str], ...]:
        return tuple(
            (expression_id, str(data.get("label") or expression_id))
            for expression_id, data in self.appearance(self.focused_actor())["expressions"].items()
        )

    def set_expression(self, expression_id: str, *, actor=None) -> dict:
        actor = self.focused_actor() if actor is None else actor
        expression_id = (expression_id or "neutral").strip()
        preset = self.appearance(actor)["expressions"].get(expression_id)
        if not preset:
            raise ValueError(f"Unsupported expression: {expression_id}")
        parameters = preset.get("parameters")
        if not isinstance(parameters, dict):
            parameters = {}
        return self.run_pet_command(
            "set-expression",
            {
                **({"agentId": actor} if actor else {}),
                "expressionId": expression_id,
                "expressionLabel": str(preset.get("label") or expression_id),
                "parameters": parameters,
            },
        )

    def open_logs_dir(self) -> None:
        self.cfg.logs_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(self.cfg.logs_dir))
        else:
            webbrowser.open(self.cfg.logs_dir.as_uri())

    def _stop_bridge_impl(self) -> bool:
        # The held child handle is authority; a listener is never ownership.
        proc = self.proc_bridge
        if proc is None:
            return False
        if not isinstance(proc, ManagedProc):
            raise RuntimeError("Bridge has no verified owned ManagedProc.")
        if proc.popen.poll() is not None:
            proc.close()
            self.proc_bridge = None
            return False
        proc.stop()
        # Keep the handle on failure/timeout; do not claim stop or spawn a duplicate.
        proc.popen.wait(timeout=4)
        self.proc_bridge = None
        return True

    def _stop_tts_impl(self, *, kill_external: bool = False) -> None:
        if getattr(self.cfg, "tts_mode", "legacy") == "central":
            return
        if self.proc_tts:
            try:
                self.proc_tts.stop()
            except Exception:
                pass
            self.proc_tts = None
        if kill_external:
            pid = get_listening_pid_windows(self.cfg.tts_port)
            if pid:
                try:
                    taskkill_tree(pid)
                except Exception:
                    pass

    def close(self) -> None:
        self.lifecycle.closing = True
        self.lifecycle.desired_running = False
        try:
            self.stop_profile(silent=True)
        finally:
            try:
                if hasattr(self, "mail_poller_runtime"):
                    self.mail_poller_runtime.stop()
            finally:
                if hasattr(self, "core_runtime"):
                    self.core_runtime.stop()
