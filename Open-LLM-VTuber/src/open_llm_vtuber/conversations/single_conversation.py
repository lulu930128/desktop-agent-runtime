from typing import Union, List, Dict, Any, Optional
import asyncio
import json
import time
import uuid
from loguru import logger
import numpy as np

from ..persona import Persona
from ..agent.stateless_llm.reasoning import ReasoningTurn, role_turn
from ..persona.turn import PersonaTurnContext, requested_display_locale
from .conversation_utils import (
    create_batch_input,
    process_agent_output,
    send_conversation_start_signals,
    process_user_input,
    format_uploaded_file_display_text,
    summarize_uploaded_files,
    finalize_conversation_turn,
    publish_turn_complete,
    cleanup_conversation,
    flush_deferred_sentence_speech,
    queue_generated_speech,
    EMOJI_LIST,
)
from .types import WebSocketSend
from .tts_manager import TTSTaskManager
from .speech_failure_log import SpeechFailure, log_speech_failures
from ..chat_event_manager import store_history_event
from ..chat_history_manager import store_message
from ..mcpp.privacy import project, safe_text
from ..character_memory_manager import finish_pending_turns, formation_policy_digest
from ..service_context import ServiceContext

# =========================
# Default translation engine (Bridge)
# Ensures legacy/plain-text path can still translate zh->ja to avoid Chinese being spoken.
# Uses local bridge service: POST /translate {text: "..."} -> {code:200,data:"..."}
# =========================
import os
from pathlib import Path
import urllib.request
import urllib.error
from ..speech_pronunciation import (
    PronunciationEntry,
    collect_pronunciation_entries,
    merge_pronunciation_entries,
    normalize_pronunciation_entries,
)


class BridgeSpeechEngine:
    """
    Speech renderer backed by local bridge.
    It converts Chinese subtitle text into SHORT spoken Japanese suitable for TTS,
    and also returns an emotion key for Live2D via `last_emotion`.

    Endpoint: POST /render_spoken
      { "text": "...", "mode": "spoken_short", "style_prompt_ja": "..." }
    Response:
      { "code":200, "data":"...ja...", "emotion":"joy" }
    """

    def __init__(
        self,
        style_prompt_ja: str = "",
        endpoint: str | None = None,
        translate_endpoint: str | None = None,
        timeout_s: float = 30.0,
        pronunciation_entries: list[PronunciationEntry] | None = None,
    ) -> None:
        self.endpoint = (
            endpoint
            or os.getenv("BRIDGE_RENDER_URL", "http://127.0.0.1:1188/render_spoken")
        ).strip()
        self.translate_endpoint = (
            translate_endpoint
            or os.getenv("BRIDGE_TRANSLATE_URL", "")
            or self.endpoint.rsplit("/", 1)[0] + "/translate"
        ).strip()
        configured_timeout = (os.getenv("BRIDGE_RENDER_TIMEOUT_S", "") or "").strip()
        try:
            self.timeout_s = (
                float(configured_timeout) if configured_timeout else float(timeout_s)
            )
        except ValueError:
            logger.warning(
                f"Invalid BRIDGE_RENDER_TIMEOUT_S={configured_timeout!r}; using {timeout_s}s."
            )
            self.timeout_s = float(timeout_s)
        configured_translate_fallback_max = (
            os.getenv("BRIDGE_TRANSLATE_FALLBACK_MAX_SOURCE_CHARS", "") or ""
        ).strip()
        try:
            self.translate_fallback_max_source_chars = (
                int(configured_translate_fallback_max)
                if configured_translate_fallback_max
                else 120
            )
        except ValueError:
            logger.warning(
                f"Invalid BRIDGE_TRANSLATE_FALLBACK_MAX_SOURCE_CHARS={configured_translate_fallback_max!r}; using 120."
            )
            self.translate_fallback_max_source_chars = 120
        self.style_prompt_ja = (style_prompt_ja or "").strip()
        self.pronunciation_entries = normalize_pronunciation_entries(
            pronunciation_entries or []
        )
        self.last_emotion: str = "neutral"
        self.last_provider: str = ""
        self.last_pronunciation_hits: list[str] = []
        self.last_speech_repaired: bool = False
        self.request_count = 0

    def _post_json(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
        obj = json.loads(raw) if raw else {}
        return obj if isinstance(obj, dict) else {}

    def _translate_only(self, text: str) -> str:
        obj = self._post_json(self.translate_endpoint, {"text": text})
        out = (obj.get("data") or "").strip()
        if out:
            self.last_emotion = "neutral"
            self.last_provider = (obj.get("provider") or "bridge:translate").strip()
            self.last_pronunciation_hits = []
            self.last_speech_repaired = False
        return out

    def translate(self, text: str) -> str:
        t = (text or "").strip()
        if not t:
            self.last_emotion = "neutral"
            return ""

        if self.request_count >= 1:
            logger.warning("Legacy speech renderer turn budget exhausted; keeping remaining speech silent.")
            return ""
        self.request_count += 1

        payload = {"text": t, "mode": "spoken_short"}
        if self.style_prompt_ja:
            payload["style_prompt_ja"] = self.style_prompt_ja
        if self.pronunciation_entries:
            payload["pronunciation"] = self.pronunciation_entries

        try:
            obj = self._post_json(self.endpoint, payload)
            if isinstance(obj, dict):
                self.last_emotion = (
                    obj.get("emotion") or "neutral"
                ).strip() or "neutral"
                self.last_provider = (obj.get("provider") or "").strip()
                hits = obj.get("pronunciation_hits")
                self.last_pronunciation_hits = (
                    [str(item) for item in hits] if isinstance(hits, list) else []
                )
                self.last_speech_repaired = bool(obj.get("speech_repaired"))
                out = (obj.get("data") or "").strip()
                if (
                    not out
                    and self.translate_endpoint
                    and len(t) <= self.translate_fallback_max_source_chars
                ):
                    try:
                        out = self._translate_only(t)
                    except Exception as fallback_exc:
                        logger.warning(
                            f"BridgeSpeechEngine translate-only fallback failed: {fallback_exc}"
                        )
                return out
            self.last_emotion = "neutral"
            self.last_provider = ""
            self.last_pronunciation_hits = []
            self.last_speech_repaired = False
            return ""
        except Exception as e:
            logger.warning('BridgeSpeechEngine render failed; payload details omitted.')
            self.last_emotion = "neutral"
            self.last_provider = ""
            self.last_pronunciation_hits = []
            self.last_speech_repaired = False
            return ""


def _open_llm_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _repo_root() -> Path:
    return _open_llm_root().parent


def _character_keys(context: "ServiceContext") -> list[str]:
    keys: list[str] = []
    for attr in ("live2d_model_name", "conf_uid", "conf_name", "character_name"):
        try:
            value = str(getattr(context.character_config, attr, "") or "").strip()
        except Exception:
            value = ""
        if value and value not in keys:
            keys.append(value)
    return keys


def _model_dict_candidates() -> list[Path]:
    candidates: list[Path] = []
    env_path = os.getenv("MODEL_DICT_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path))
    candidates.append(Path.cwd() / "model_dict.json")
    candidates.append(_open_llm_root() / "model_dict.json")
    candidates.append(_repo_root() / "model_dict.json")
    return candidates


def _read_json_file(path: Path) -> Any:
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning('Failed to read JSON file; payload details omitted.')
    return None


def _load_model_dict_items() -> list[dict[str, Any]]:
    for path in _model_dict_candidates():
        try:
            payload = _read_json_file(path)
        except Exception:
            continue
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
    return []


def _find_model_dict_item(context: "ServiceContext") -> dict[str, Any] | None:
    character_keys = {key.strip() for key in _character_keys(context)}
    model_items = _load_model_dict_items()
    for item in model_items:
        if str(item.get("name") or "").strip() in character_keys:
            return item
    return None


def _load_speech_style_prompt(context: "ServiceContext") -> str:
    """Load per-character Japanese speech style prompt from model_dict.json."""
    item = _find_model_dict_item(context)
    if item and item.get("speech_style_prompt_ja"):
        return str(item.get("speech_style_prompt_ja")).strip()
    logger.debug("No matching legacy speech style; using neutral speech.")
    return ""


def _load_tts_pronunciation_entries(
    context: "ServiceContext",
) -> list[PronunciationEntry]:
    project_id = str(
        getattr(context.character_config, "active_project_id", "") or ""
    ).strip()
    character_keys = _character_keys(context)
    open_llm_root = _open_llm_root()
    repo_root = _repo_root()

    entry_groups: list[list[PronunciationEntry]] = []

    env_paths = [
        item.strip()
        for item in os.getenv("KURO_TTS_PRONUNCIATION_PATH", "").split(os.pathsep)
        if item.strip()
    ]
    candidate_paths = [Path(item) for item in env_paths]
    candidate_paths.extend(
        [
            open_llm_root / "tts_pronunciation.json",
            repo_root / "tts_pronunciation.json",
        ]
    )
    if project_id:
        candidate_paths.append(
            repo_root / "projects" / project_id / "tts_pronunciation.json"
        )

    for path in candidate_paths:
        payload = _read_json_file(path)
        if payload:
            entry_groups.append(
                collect_pronunciation_entries(
                    payload,
                    character_keys=character_keys,
                    project_id=project_id,
                )
            )

    model_item = _find_model_dict_item(context)
    if model_item:
        entry_groups.append(
            collect_pronunciation_entries(
                model_item.get("pronunciation") or model_item.get("tts_pronunciation"),
                character_keys=character_keys,
                project_id=project_id,
            )
        )

    return merge_pronunciation_entries(*entry_groups)


# Import necessary types from agent outputs
from ..agent.output_types import SentenceOutput, AudioOutput


def _compact_event_text(value: Any, max_len: int = 240) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False)
        except Exception:
            value = str(value)
    compact = " ".join(value.replace("\r", " ").replace("\n", " ").split())
    if len(compact) <= max_len:
        return compact
    return compact[: max_len - 1].rstrip(" ，、。,.!?！？；;:：") + "…"


def _record_speech_status(states, event):
    for settled in event.get("settled", []):
        states.pop(tuple(settled), None)
    name = str(event.get("tool_name") or "")
    status = str(event.get("execution_status") or event.get("status") or "")
    if name and status not in {"", "running", "pending"}:
        key = event.get("tool_id") or name
        if event.get("outcome") == "result_unknown":
            key = tuple(event.get("receipt_key", ())) or key
            status = "unknown"
        states[key] = (name, status)


def _store_tool_status_event(
    *,
    context: ServiceContext,
    output_item: Dict[str, Any],
    skip_history: bool,
    turn_id: str = "",
    project_id: str = "",
) -> None:
    if skip_history or not context.history_uid:
        return

    status = str(output_item.get("status") or "info").strip().lower()
    if status == "running":
        return

    tool_name = str(output_item.get("tool_name") or "tool").strip() or "tool"
    content_preview = _compact_event_text(output_item.get("content"), max_len=180)
    if output_item.get("stage") == "discovery":
        summary = f"{tool_name} 工具探索，尚未執行該查詢"
    elif output_item.get("outcome") == "result_unknown":
        summary = f"{tool_name} 結果未確認"
    elif output_item.get("stage") == "readback":
        summary = f"{tool_name} 原操作回條"
    elif output_item.get("may_have_executed") is False:
        summary = f"{tool_name} 未送出"
    elif status == "completed":
        summary = f"{tool_name} 已收到回覆"
    else:
        summary = f"{tool_name} {output_item.get('reason_code') or status}"

    store_history_event(
        conf_uid=context.character_config.conf_uid,
        history_uid=context.history_uid,
        event_type="tool_call",
        status=status,
        title=f"工具：{tool_name}",
        summary=summary,
        compact_detail=False,
        detail={
            "turn_id": turn_id, "project_id": project_id,
            "tool_id": output_item.get("tool_id"),
            "tool_name": tool_name,
            "status": status,
            "content_preview": content_preview,
            **{key:output_item[key] for key in ("stage","reason_code","owner_code","outcome",
                "may_have_executed","result_received","review_id","execution_status",
                "source_fields","operation_id","settled","receipt_key") if key in output_item},
        },
    )


def _memory_event_summary(memory_notes: List[str]) -> str:
    upserts = sum(
        1 for note in memory_notes if note == "upsert" or note.startswith("upsert:")
    )
    disabled = sum(
        int(note.split(":", 1)[1])
        for note in memory_notes
        if note.startswith("disabled:") and note.split(":", 1)[1].isdigit()
    )
    parts: list[str] = []
    if upserts:
        parts.append(f"新增或更新 {upserts} 條角色記憶")
    if disabled:
        parts.append(f"停用 {disabled} 條角色記憶")
    return "，".join(parts) or "角色記憶已更新"


def _turn_id(websocket_send) -> str:
    """Only an explicit workspace UUID may replace the locally generated identity."""
    value = getattr(websocket_send, "workspace_turn_id", None)
    if isinstance(value, str) and len(value) in (32, 36):
        try:
            parsed = uuid.UUID(value)
        except ValueError:
            pass
        else:
            if value.lower() in (parsed.hex, str(parsed)):
                return value
    return uuid.uuid4().hex


async def process_single_conversation(
    context: ServiceContext,
    websocket_send: WebSocketSend,
    client_uid: str,
    user_input: Union[str, np.ndarray],
    images: Optional[List[Dict[str, Any]]] = None,
    files: Optional[List[Dict[str, Any]]] = None,
    session_emoji: str = np.random.choice(EMOJI_LIST),
    metadata: Optional[Dict[str, Any]] = None,
) -> str:
    """Process a single-user conversation turn

    Args:
        context: Service context containing all configurations and engines
        websocket_send: WebSocket send function
        client_uid: Client unique identifier
        user_input: Text or audio input from user
        images: Optional list of image data
        files: Optional list of uploaded file data
        session_emoji: Emoji identifier for the conversation
        metadata: Optional metadata for special processing flags

    Returns:
        str: Complete response text
    """
    # Create TTSTaskManager for this conversation
    tts_manager = TTSTaskManager()
    speech_lock = getattr(websocket_send, "speech_lock", None)
    speech_request_id = getattr(websocket_send, "request_id", None)
    if isinstance(speech_request_id, str):
        tts_manager.speech_metrics["request_id"] = speech_request_id
    from ..agent_workspace.voice_turn import VoiceTurn
    voice = getattr(websocket_send, "voice_turn", None)
    if not isinstance(voice, VoiceTurn):
        voice = None
    turn_id = _turn_id(websocket_send)
    project_id = getattr(context.character_config, "active_project_id", "") or ""
    user_receipt = {}
    history_failed = False
    grant = ""
    full_response = ""  # Initialize full_response here
    speech_lane = None
    speech_tool_status = {}
    response_complete = False
    try:
        from kuro_launcher.config import read_chat_speech_settings
        settings_path = Path(os.environ.get("KURO_LAUNCHER_SETTINGS_FILE") or _repo_root() / "kuro_launcher.settings.yaml")
        speech_snapshot = read_chat_speech_settings(settings_path)
        chat_speech = speech_snapshot["settings"]
        context.last_chat_speech = speech_snapshot.get("revision")
        settings_available = True
    except (ImportError, OSError, ValueError):
        logger.warning("Chat speech settings unavailable; preserving display with silent speech.")
        chat_speech = {"locale": "ja-JP", "policy": "summary", "route": "dual_lane"}
        context.last_chat_speech = None
        settings_available = False

    turn_tts = context.tts_engine
    if hasattr(type(turn_tts), "for_voice_turn"):
        try:
            turn_tts = turn_tts.for_voice_turn()
        except (ImportError, OSError, ValueError, KeyError):
            logger.warning("Voice settings unavailable; keeping display only for this turn.")
            turn_tts = None
            settings_available = False

    # Ensure translate_engine is always available for legacy/plain-text path.
    # Route-A (structured) will mainly use tts_ja directly and rarely needs this.
    pronunciation_entries = _load_tts_pronunciation_entries(context)
    if pronunciation_entries:
        logger.info(f"Loaded {len(pronunciation_entries)} TTS pronunciation entries.")
    agent = context.agent_engine
    reasoning = (ReasoningTurn(None, "override") if (metadata or {}).get("_workspace_model_default") else
                 role_turn(context.character_config.conf_uid, getattr(getattr(agent, "_llm", None), "model", ""),
                           (metadata or {}).get("reasoning_effort")))
    receipt_written = False
    pending_tools = set()
    history = context.history_uid
    actor = context.character_config.conf_uid

    async def publish_usage(state):
        nonlocal receipt_written
        if receipt_written or not reasoning.requests:
            return
        receipt_written = True
        detail = dict(turn_id=turn_id, project_id=project_id,
                      **reasoning.receipt(state, [status for name, status in speech_tool_status.values() if name != "model"]
                                          + ["unknown"] * len(pending_tools)))
        if history and not (metadata or {}).get("skip_history"):
            last = reasoning.requests[-1]
            summary = (f'{last["model"]} · {len(reasoning.requests)} 次請求 · '
                       f'送出 {last["sent"] if last["sent"] is not None else "未知"} · '
                       f'回報 {last["effective"] or "未知"} · {detail["elapsed_ms"]} ms')
            stored = store_history_event(conf_uid=actor, history_uid=history, event_type="model_usage",
                                         title="模型用量", status=state, summary=summary,
                                         detail=detail, compact_detail=False)
            if not stored:
                logger.warning("Model usage history unavailable")
        try:
            await websocket_send(json.dumps(dict(type="model-usage", **detail)))
        except Exception:
            logger.warning("Model usage delivery unavailable")

    system = getattr(agent, "_system", "")
    persona = getattr(context, "persona", None)
    if not isinstance(persona, Persona):
        persona = None
    packaged = persona and persona.source_kind == "package"
    japanese = persona.expression("ja-JP") if packaged else _load_speech_style_prompt(context)
    locale = chat_speech["locale"]
    spoken = persona.expression(locale) if packaged else (japanese if locale == "ja-JP" else "")
    translate_engine_to_use = BridgeSpeechEngine(
        style_prompt_ja=japanese,
        pronunciation_entries=pronunciation_entries,
    )

    try:
        # Send initial signals
        await send_conversation_start_signals(websocket_send, turn_id=turn_id)
        logger.info(f"New Conversation Chain {session_emoji} started!")

        # Process user input
        display_input_text = await process_user_input(
            user_input, context.asr_engine, websocket_send
        )
        from .speech_recovery import requested_reading
        if voice and voice.reading in {"summary", "full"}:
            chat_speech = dict(chat_speech, policy="detailed" if voice.reading == "full" else "summary")
        reading_policy = requested_reading(display_input_text)
        if reading_policy:
            chat_speech = dict(chat_speech, policy=reading_policy)
        if voice and voice.rank:
            voice.receipt["reading_policy"] = chat_speech["policy"]
        input_text = display_input_text
        file_notes = await summarize_uploaded_files(files, context.asr_engine)
        if file_notes:
            input_text = "\n\n".join(
                part
                for part in [
                    input_text,
                    "[Uploaded file analysis]\n" + "\n\n".join(file_notes),
                ]
                if part
            )
        visible_input_text = format_uploaded_file_display_text(
            display_input_text, files
        )

        # Create batch input
        batch_input = create_batch_input(
            input_text=input_text,
            images=images,
            files=files,
            from_name=context.character_config.human_name,
            metadata={**(metadata or {}), "chat_speech": chat_speech, "_reasoning_turn": reasoning, "memory_turn_id": turn_id, "memory_project_id": project_id},
        )

        batch_input.persona_turn = PersonaTurnContext(
            system, persona, context.character_config.conf_uid, context.history_uid, project_id, turn_id,
            locale, chat_speech["policy"], chat_speech["route"], spoken,
            display_locale=requested_display_locale(display_input_text))

        # Store user message (check if we should skip storing to history)
        skip_history = metadata and metadata.get("skip_history", False)
        if context.history_uid and not skip_history:
            try:
                grant = formation_policy_digest(context.character_config.conf_uid,project_id)
            except (ValueError,OSError):
                logger.warning("Memory policy unavailable; automatic formation disabled for this turn")
            try:
                user_receipt = await asyncio.to_thread(store_message,
                    conf_uid=context.character_config.conf_uid,
                    history_uid=context.history_uid,
                    require_existing=isinstance(speech_request_id, str),
                    role="human",
                    content=visible_input_text, turn_id=turn_id, completion="received", project_id=project_id,
                    capture_live_source=True,
                    name=context.character_config.human_name,
                )
            except (OSError,ValueError) as exc:
                history_failed = True
                logger.warning("User turn persistence unavailable ({})",type(exc).__name__)

        if skip_history:
            logger.debug("Skipping storing user input to history (proactive speak)")

        logger.info('User input; payload details omitted.')
        if file_notes:
            logger.debug(
                f"Uploaded file analysis added to agent input: {len(file_notes)} section(s)"
            )
        if images:
            logger.info(f"With {len(images)} images")
        if files:
            logger.info(f"With {len(files)} uploaded files")

        try:
            # agent.chat yields Union[SentenceOutput, Dict[str, Any]]
            agent_output_stream = agent.chat(batch_input)

            async for output_item in agent_output_stream:
                if isinstance(output_item, dict) and output_item.get("type") == "speech_lane":
                    speech_lane = output_item  # Internal only, never WS/history/memory.
                elif (
                    isinstance(output_item, dict)
                    and output_item.get("type") == "tool_call_status"
                ):
                    output_item = project(output_item)
                    _record_speech_status(speech_tool_status, output_item)
                    tool_id = output_item.get("tool_id") or output_item.get("tool_name")
                    if output_item.get("status") in ("running", "pending"):
                        pending_tools.add(tool_id)
                    else:
                        pending_tools.discard(tool_id)
                    _store_tool_status_event(
                        context=context,
                        output_item=output_item,
                        skip_history=bool(skip_history), turn_id=turn_id, project_id=project_id,
                    )
                    # Handle tool status event: send WebSocket message
                    output_item["name"] = context.character_config.character_name
                    output_item["content"] = safe_text(str(output_item.get("content") or ""), limit=2048)
                    logger.debug('Sending tool status update; payload details omitted.')

                    await websocket_send(json.dumps(output_item))

                elif isinstance(output_item, (SentenceOutput, AudioOutput)):
                    # Handle SentenceOutput or AudioOutput
                    response_part = await process_agent_output(
                        output=output_item,
                        character_config=context.character_config,
                        live2d_model=context.live2d_model,
                        tts_engine=turn_tts,
                        websocket_send=websocket_send,  # Pass websocket_send for audio/tts messages
                        tts_manager=tts_manager,
                        translate_engine=translate_engine_to_use,
                        defer_sentence_voice=isinstance(output_item, SentenceOutput),
                    )
                    # Ensure response_part is treated as a string before concatenation
                    response_part_str = (
                        str(response_part) if response_part is not None else ""
                    )
                    full_response += response_part_str  # Accumulate text response
                else:
                    logger.warning('Received unexpected item type from agent chat stream; payload details omitted.')
                    logger.debug('Unexpected item content; payload details omitted.')

            response_complete = (not reasoning.requests or reasoning.requests[-1]["status"] == "completed")
            tts_manager.speech_metrics["llm_complete_at"] = time.monotonic()

        except Exception as e:
            logger.error('Error processing agent response stream; payload details omitted.')  # Log with stack trace
            await websocket_send(
                json.dumps(
                    {
                        "type": "error",
                        "message": "Error processing agent response; details omitted.",
                    }
                )
            )
            # full_response will contain partial response before error
        await publish_usage("completed" if response_complete and full_response else "incomplete")
        # --- End processing agent response ---

        references = getattr(agent, "experience_references", None)
        experience_refs = references(turn_id) if callable(references) else None
        if not isinstance(experience_refs, tuple):
            experience_refs = None
        if context.history_uid and full_response and not skip_history and not history_failed:
            try:
                await asyncio.to_thread(store_message,
                    conf_uid=context.character_config.conf_uid,
                    history_uid=context.history_uid,
                    require_existing=isinstance(speech_request_id, str),
                    role="ai",
                    content=full_response, turn_id=turn_id, project_id=project_id,
                    **({"experience_refs": experience_refs} if experience_refs is not None else {}),
                    completion="complete" if response_complete else "interrupted", formation_rule=grant,
                    name=context.character_config.character_name,
                    avatar=context.character_config.avatar,
                )
            except (OSError,ValueError) as exc:
                history_failed = True
                logger.warning("Assistant turn persistence unavailable ({})",type(exc).__name__)
            logger.info('AI response; payload details omitted.')

        async def present_response():
            nonlocal speech_lane
            # Central Voice has a single synthesis engine. Only the spoken portion
            # waits for another actor, never token streaming or history persistence.
            if voice is None and isinstance(speech_lock, asyncio.Lock) and turn_tts is not None and response_complete:
                await speech_lock.acquire()
                tts_manager.use_desktop_voice(speech_lock, getattr(websocket_send, "playback_lock", None))
            if chat_speech["route"] == "legacy_bridge" and response_complete and settings_available:
                # Explicit rollback only; dual-lane never invokes this second LLM.
                await flush_deferred_sentence_speech(
                    live2d_model=context.live2d_model, tts_engine=turn_tts,
                    websocket_send=websocket_send, tts_manager=tts_manager,
                    translate_engine=translate_engine_to_use)
                tts_manager.speech_metrics.update(route="legacy_bridge", bridge_requests=translate_engine_to_use.request_count)
            else:
                failures = []
                if response_complete and settings_available and chat_speech["route"] == "dual_lane":
                    failure = getattr(speech_lane, "failure", None)
                    if speech_lane is None:
                        failure = SpeechFailure("primary", "missing",
                                                dict(stage="marker", field="footer", reason="lane_not_emitted"), None)
                    if failure is not None:
                        failures.append(failure)
                tts_manager.speech_metrics.update(
                    speech_pipeline=3, primary_state=(speech_lane or {}).get("state", "missing"),
                    turn_id=turn_id, locale=locale, policy=chat_speech["policy"],
                )
                recovery_state = "not_run"
                try:
                    if (response_complete and settings_available and turn_tts is not None
                            and chat_speech["route"] == "dual_lane"
                            and (speech_lane or {}).get("state") not in {"execution_conflict", "silent"}):
                        evidence = getattr(speech_lane, "execution_evidence", None)
                        if evidence is None:
                            # A provider may finish Display without a final lane event.
                            from ..mcpp.execution_evidence import ExecutionEvidence
                            evidence = ExecutionEvidence(display_input_text)
                        from .speech_recovery import recover_speech_lane
                        recovery_state = "interrupted"
                        speech_lane = await recover_speech_lane(
                            speech_lane, display=full_response, settings=chat_speech,
                            agent=agent, metrics=tts_manager.speech_metrics, send=websocket_send,
                            style=spoken, evidence=list(speech_tool_status.values()), failures=failures)
                        speech_lane = evidence.check_speech(speech_lane)
                        recovery_state = (speech_lane or {}).get("state", "missing")
                except Exception:
                    recovery_state = "error"
                    raise
                finally:
                    if failures:
                        for failure in failures:
                            failure.mask_context_echo(full_response, display_input_text, input_text)
                        log_speech_failures(
                            failures, request_id=tts_manager.speech_metrics.get("request_id"),
                            turn_id=turn_id, character=context.character_config.conf_uid,
                            recovery=dict(state=recovery_state, attempts=tts_manager.speech_metrics.get("repair_requests", 0),
                                          last_attempt_state=tts_manager.speech_metrics.get("repair_state"),
                                          missing_units=len((speech_lane or {}).get("missing_units", []))),
                        )
                await queue_generated_speech(
                    lane=speech_lane if response_complete and settings_available else None,
                    settings=chat_speech, tts_manager=tts_manager, tts_engine=turn_tts,
                    live2d_model=context.live2d_model, websocket_send=websocket_send,
                    pronunciation_entries=pronunciation_entries,
                    completed_display=full_response if response_complete and settings_available else "")
            logger.info("speech_timing {}", json.dumps(tts_manager.speech_metrics, sort_keys=True))

            await finalize_conversation_turn(
                tts_manager=tts_manager,
                websocket_send=websocket_send,
                client_uid=client_uid,
                publish_end=False,
            )

            if voice is None:
                tts_manager.release_desktop_voice()

        if voice is None:
            await present_response()
        else:
            # Drain display fragments before a voice-only cancellation can clear the sender.
            await tts_manager._payload_queue.join()
            if response_complete and not history_failed:
                voice.owner.remember(voice, full_response, speech_lane, chat_speech, speech_tool_status.values())
            if not response_complete or (voice.rank and (not settings_available or turn_tts is None)):
                voice.cancel("incomplete" if not response_complete else "voice_unavailable")
            await voice.run(tts_manager, present_response)
            if voice.receipt["status"] == "skipped":
                await websocket_send(json.dumps({"type": "speech-status", "status": "skipped",
                                                 "reason": voice.receipt["reason"]}))
            elif voice.stop_reason:
                await websocket_send(json.dumps({"type": "speech-status", "status": voice.receipt["status"],
                                                 "reason": voice.stop_reason}))

        if history_failed:
            await websocket_send(json.dumps({"type":"error","message":"本輪歷史保存失敗。回覆可在目前對話查看，此輪未加入長期記憶。"}))
        if response_complete and full_response and context.history_uid and not skip_history and visible_input_text and not history_failed:
            try:
                memory_changed, memory_notes = await asyncio.to_thread(
                    finish_pending_turns,context.character_config.conf_uid,context.history_uid,turn_id,
                    dict(user_text=visible_input_text, assistant_text=full_response if experience_refs is None else "",
                         project_id=project_id,
                         **(user_receipt or {})))
            except Exception as exc:
                memory_changed, memory_notes = False, ["formation-deferred"]
                logger.warning("Memory formation deferred ({})", type(exc).__name__)
            if "write-skipped" in memory_notes and not any(
                n.startswith(("upsert", "disabled:")) for n in memory_notes
            ):
                store_history_event(
                    conf_uid=context.character_config.conf_uid,
                    history_uid=context.history_uid,
                    event_type="memory_skipped", status="skipped",
                    title="本輪未加入長期記憶",
                    summary="本輪保留在對話紀錄，後續回覆不會引用這一輪。",
                    detail={"turn_id": turn_id, "project_id": project_id},
                )
            elif memory_changed:
                logger.info(f"Character memory updated: {memory_notes}")
                store_history_event(
                    conf_uid=context.character_config.conf_uid,
                    history_uid=context.history_uid,
                    event_type="memory_update",
                    status="ok",
                    title="角色記憶已更新",
                    summary=_memory_event_summary(memory_notes),
                    detail={"notes": memory_notes},
                )
                try:
                    # BasicMemoryAgent retrieves formation data on the next turn.
                    # Do not silently reload just one session from disk here.
                    if persona is None:
                        await context.refresh_system_prompt()
                except Exception as exc:
                    logger.warning("Saved memory prompt refresh deferred ({})",type(exc).__name__)
            if "formation-deferred" in memory_notes:
                store_history_event(conf_uid=context.character_config.conf_uid, history_uid=context.history_uid,
                                    event_type="memory_deferred", status="pending", title="記憶待重新處理",
                                    summary="下次完成對話時重試。", detail={"turn_id":turn_id})
            elif "skipped-sensitive" in memory_notes:
                store_history_event(
                    conf_uid=context.character_config.conf_uid,
                    history_uid=context.history_uid,
                    event_type="memory_skipped",
                    status="skipped",
                    title="角色記憶未寫入",
                    summary="這次輸入看起來包含敏感資料，因此沒有寫入長期記憶。",
                    detail={"notes": memory_notes},
                )

        # Once Qt sees idle it can immediately send again or select history.
        # The memory receipt and the history refresh must refer to this turn.
        await publish_turn_complete(websocket_send)
        return full_response  # Return accumulated full_response

    except asyncio.CancelledError:
        await publish_usage("cancelled")
        logger.info(f"🤡👍 Conversation {session_emoji} cancelled because interrupted.")
        raise
    except Exception as e:
        logger.error('Error in conversation chain; payload details omitted.')
        await websocket_send(
            json.dumps({"type": "error", "message": "Conversation error; details omitted."})
        )
        await publish_turn_complete(websocket_send)
        raise
    finally:
        await publish_usage("failed")
        if voice:
            voice.finish()
        cleanup_conversation(tts_manager, session_emoji)
