import asyncio
import os
import json
from typing import Optional
from uuid import uuid4
import numpy as np
from datetime import datetime
from fastapi import APIRouter, Request, WebSocket, UploadFile, File, Response
from starlette.responses import JSONResponse
from starlette.websockets import WebSocketDisconnect
from loguru import logger
from .service_context import ServiceContext
from .websocket_handler import PrimaryOccupied, WebSocketHandler
from .proxy_handler import ProxyHandler


def _tool_access(context):
    """Report only loaded identity and configuration. A policy row is not a grant."""
    role = context.character_config
    basic = role.agent_config.agent_settings.basic_memory_agent
    if basic is None:
        state = "unavailable"
    elif not basic.use_mcpp:
        state = "disabled"
    elif not basic.mcp_enabled_servers:
        state = "unselected"
    elif not context.tool_manager or not context.tool_executor:
        state = "unavailable"
    else:
        state = "ready"
    return {"actor": role.conf_uid, "name": role.character_name, "state": state}


def init_client_ws_route(default_context_cache: ServiceContext) -> APIRouter:
    """
    Create and return API routes for handling the `/client-ws` WebSocket connections.

    Args:
        default_context_cache: Default service context cache for new sessions.

    Returns:
        APIRouter: Configured router with WebSocket endpoint.
    """

    ws_handler = WebSocketHandler(default_context_cache)
    router = APIRouter(lifespan=ws_handler.desktop.workspace.lifespan)

    @router.websocket("/client-ws")
    async def websocket_endpoint(websocket: WebSocket, client_role: Optional[str] = None, agent_id: Optional[str] = None):
        """WebSocket endpoint for client connections"""
        await websocket.accept()
        client_uid = str(uuid4())

        try:
            await ws_handler.handle_new_connection(
                websocket,
                client_uid,
                client_role=client_role, agent_id=agent_id,
            )
            await ws_handler.handle_websocket_communication(websocket, client_uid)
        except PrimaryOccupied:
            try:
                await websocket.close(code=4409, reason="primary_occupied")
            except (WebSocketDisconnect, OSError, RuntimeError):
                pass
        except WebSocketDisconnect:
            await ws_handler.handle_disconnect(client_uid)
        except Exception as e:
            logger.error(f"Error in WebSocket connection ({type(e).__name__})")
            await ws_handler.handle_disconnect(client_uid)
            raise

    @router.post("/launcher/workspace")
    async def launcher_workspace(request: Request):
        from secrets import compare_digest
        from .agent_workspace.records import WorkError
        gateway = ws_handler.desktop.gateway
        headers = {"Cache-Control": "no-store"}
        try:
            if (not request.client or request.client.host not in ("127.0.0.1", "::1")
                    or "origin" in request.headers or "sec-fetch-site" in request.headers
                    or request.headers.get("content-type", "").split(";")[0].strip() != "application/json"):
                raise WorkError("DENIED")
            if not gateway:
                raise WorkError("OFFLINE")
            if not compare_digest(request.headers.get("authorization", "").encode(), ("Bearer " + gateway.token).encode()):
                raise WorkError("DENIED")
            source = request.headers.get("x-kuro-source", "web")
            if source not in ("qt", "web"):
                raise WorkError("DENIED")
            raw = await request.body()
            if len(raw) > 1024 * 1024:
                raise WorkError("INVALID")
            payload = json.loads(raw)
            result = await gateway.call(payload, local=source == "qt")
            if (source == "web" and payload["op"] == "ai.receipt"
                    and request.headers.get("accept") == "application/x-ndjson"):
                from fastapi.responses import StreamingResponse
                return StreamingResponse(gateway.watch_turn(result), media_type="application/x-ndjson",
                                         headers={**headers, "X-Accel-Buffering": "no"})
            return JSONResponse(result, headers=headers)
        except WorkError as exc:
            code = str(exc)
        except (TypeError, KeyError, ValueError, AttributeError, RecursionError):
            code = "INVALID"
        except Exception as exc:
            logger.warning("Workspace result unavailable ({})", type(exc).__name__)
            code = "UNKNOWN"
        status = {"DENIED": 403, "OFFLINE": 503, "BUSY": 409, "CONFLICT": 409,
                  "UNKNOWN": 409, "PROJECT_UNAVAILABLE": 422}.get(code, 400)
        return JSONResponse({"error": code}, status_code=status, headers=headers)

    @router.get("/launcher/status")
    async def launcher_status(request: Request, client_uid: Optional[str] = None, experience_probe: bool = False):
        """Return backend/session hot-switch availability for the launcher."""
        try:
            result = ws_handler.get_launcher_status(client_uid)
            if experience_probe:
                if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
                    return JSONResponse({"error": "Local diagnostic only"}, status_code=403)
                from .personal_experience import probe_host_access
                try:
                    result["experience_access"] = await asyncio.to_thread(probe_host_access)
                except Exception as exc:
                    result["experience_access"] = dict(status="unavailable", error=type(exc).__name__)
            return JSONResponse(result)
        except Exception as e:
            logger.exception(f"Error getting launcher status ({type(e).__name__})")
            return JSONResponse(
                {
                    "ok": False,
                    "error": "Failed to collect launcher status.",
                },
                status_code=500,
            )

    @router.post("/launcher/switch-profile")
    async def launcher_switch_profile(payload: dict):
        """Hot switch runtime config for the active frontend session or default context."""
        runtime_config = payload.get("runtime_config")
        target_client_uid = payload.get("target_client_uid")
        trigger_source = str(payload.get("trigger_source") or "launcher")

        owner = str(payload.get("profile_owner") or "")
        if payload.get("action") == "settle":
            try:
                return JSONResponse(await ws_handler.settle_profile_switch(
                    str(payload.get("request_id") or ""), owner, target_client_uid))
            except RuntimeError as exc:
                return JSONResponse({"ok": False, "error": str(exc)}, status_code=409)

        if runtime_config is None:
            return JSONResponse(
                {
                    "ok": False,
                    "error": "runtime_config is required.",
                },
                status_code=400,
            )

        try:
            result = await ws_handler.hot_switch_runtime_config(
                runtime_config,
                target_client_uid=target_client_uid,
                request_id=str(payload.get("request_id") or ""),
                owner=owner,
                trigger_source=trigger_source,
            )
            return JSONResponse(result)
        except ValueError as e:
            return JSONResponse(
                {
                    "ok": False,
                    "error": str(e),
                },
                status_code=400,
            )
        except RuntimeError as e:
            return JSONResponse(
                {
                    "ok": False,
                    "error": str(e),
                },
                status_code=409,
            )
        except Exception as e:
            logger.exception(f"Error during launcher hot switch ({type(e).__name__})")
            return JSONResponse(
                {
                    "ok": False,
                    "error": "Internal server error during launcher hot switch.",
                },
                status_code=500,
            )

    @router.post("/launcher/select-history")
    async def launcher_select_history(payload: dict):
        """Select an existing history thread for the active frontend session."""
        history_uid = str(payload.get("history_uid") or "").strip()
        target_client_uid = payload.get("target_client_uid")
        trigger_source = str(payload.get("trigger_source") or "launcher")

        if not history_uid:
            return JSONResponse(
                {
                    "ok": False,
                    "error": "history_uid is required.",
                },
                status_code=400,
            )

        try:
            result = await ws_handler.launcher_select_history(
                history_uid,
                target_client_uid=target_client_uid,
                trigger_source=trigger_source,
            )
            return JSONResponse(result)
        except ValueError as e:
            return JSONResponse(
                {
                    "ok": False,
                    "error": str(e),
                },
                status_code=400,
            )
        except RuntimeError as e:
            return JSONResponse(
                {
                    "ok": False,
                    "error": str(e),
                },
                status_code=409,
            )
        except Exception as e:
            logger.exception(f"Error selecting launcher history ({type(e).__name__})")
            return JSONResponse(
                {
                    "ok": False,
                    "error": "Internal server error during history selection.",
                },
                status_code=500,
            )

    @router.post("/launcher/create-history")
    async def launcher_create_history(payload: dict):
        """Create and select a new history thread for the active frontend session."""
        target_client_uid = payload.get("target_client_uid")
        trigger_source = str(payload.get("trigger_source") or "launcher")

        try:
            result = await ws_handler.launcher_create_history(
                target_client_uid=target_client_uid,
                trigger_source=trigger_source,
            )
            return JSONResponse(result)
        except RuntimeError as e:
            return JSONResponse(
                {
                    "ok": False,
                    "error": str(e),
                },
                status_code=409,
            )
        except Exception as e:
            logger.exception(f"Error creating launcher history ({type(e).__name__})")
            return JSONResponse(
                {
                    "ok": False,
                    "error": "Internal server error during history creation.",
                },
                status_code=500,
            )

    @router.post("/launcher/tool-inventory")
    async def launcher_tool_inventory(payload: dict):
        uid, _, error = ws_handler._resolve_launcher_target(payload.get("target_client_uid"))
        if error or not uid:
            return JSONResponse({"ok": False, "error": error or "no_active_session"}, status_code=409)
        context = ws_handler.client_contexts.get(uid)
        view = payload.get("settings_view") is True
        access = _tool_access(context) if view and context else None
        if access and access["state"] != "ready":
            return {"ok": True, "client_uid": uid, "access": access, "tools": [], "services": {}}
        if not context or not context.tool_manager or not context.tool_executor:
            return JSONResponse({"ok": False, "error": "mcp_unavailable"}, status_code=409)
        manager, executor = context.tool_manager, context.tool_executor
        await manager.refresh_changed()
        if (ws_handler.client_contexts.get(uid) is not context or context.tool_manager is not manager
                or context.tool_executor is not executor or (access and access != _tool_access(context))):
            return JSONResponse({"ok": False, "error": "tool_context_changed"}, status_code=409)
        result = {"ok": True, "client_uid": uid, **executor.inventory()}
        if access:
            result["access"] = access
        return result

    @router.post("/launcher/refresh-memory")
    async def launcher_refresh_memory(payload: dict):
        """Refresh the active system prompt after launcher-side memory changes."""
        target_client_uid = payload.get("target_client_uid")
        trigger_source = str(payload.get("trigger_source") or "launcher")

        try:
            result = await ws_handler.launcher_refresh_memory(
                target_client_uid=target_client_uid,
                trigger_source=trigger_source,
            )
            return JSONResponse(result)
        except RuntimeError as e:
            return JSONResponse(
                {
                    "ok": False,
                    "error": str(e),
                },
                status_code=409,
            )
        except Exception as e:
            logger.exception(f"Error refreshing launcher memory prompt ({type(e).__name__})")
            return JSONResponse(
                {
                    "ok": False,
                    "error": "Internal server error during memory prompt refresh.",
                },
                status_code=500,
            )

    return router


def init_proxy_route(server_url: str) -> APIRouter:
    """
    Create and return API routes for handling proxy connections.

    Args:
        server_url: The WebSocket URL of the actual server

    Returns:
        APIRouter: Configured router with proxy WebSocket endpoint
    """
    router = APIRouter()
    proxy_handler = ProxyHandler(server_url)

    @router.websocket("/proxy-ws")
    async def proxy_endpoint(websocket: WebSocket):
        """WebSocket endpoint for proxy connections"""
        try:
            await proxy_handler.handle_client_connection(websocket)
        except Exception as e:
            logger.error(f"Error in proxy connection ({type(e).__name__})")
            raise

    return router


def init_webtool_routes(default_context_cache: ServiceContext) -> APIRouter:
    """
    Create and return API routes for handling web tool interactions.

    Args:
        default_context_cache: Default service context cache for new sessions.

    Returns:
        APIRouter: Configured router with WebSocket endpoint.
    """

    router = APIRouter()

    @router.get("/web-tool")
    async def web_tool_redirect():
        """Redirect /web-tool to /web_tool/index.html"""
        return Response(status_code=302, headers={"Location": "/web-tool/index.html"})

    @router.get("/web_tool")
    async def web_tool_redirect_alt():
        """Redirect /web_tool to /web_tool/index.html"""
        return Response(status_code=302, headers={"Location": "/web-tool/index.html"})

    @router.get("/live2d-models/info")
    async def get_live2d_folder_info():
        """Get information about available Live2D models"""
        live2d_dir = "live2d-models"
        if not os.path.exists(live2d_dir):
            return JSONResponse(
                {"error": "Live2D models directory not found"}, status_code=404
            )

        valid_characters = []
        supported_extensions = [".png", ".jpg", ".jpeg"]

        for entry in os.scandir(live2d_dir):
            if entry.is_dir():
                folder_name = entry.name.replace("\\", "/")
                model3_file = os.path.join(
                    live2d_dir, folder_name, f"{folder_name}.model3.json"
                ).replace("\\", "/")

                if os.path.isfile(model3_file):
                    # Find avatar file if it exists
                    avatar_file = None
                    for ext in supported_extensions:
                        avatar_path = os.path.join(
                            live2d_dir, folder_name, f"{folder_name}{ext}"
                        )
                        if os.path.isfile(avatar_path):
                            avatar_file = avatar_path.replace("\\", "/")
                            break

                    valid_characters.append(
                        {
                            "name": folder_name,
                            "avatar": avatar_file,
                            "model_path": model3_file,
                        }
                    )
        return JSONResponse(
            {
                "type": "live2d-models/info",
                "count": len(valid_characters),
                "characters": valid_characters,
            }
        )

    @router.post("/asr")
    async def transcribe_audio(file: UploadFile = File(...)):
        """
        Endpoint for transcribing audio using the ASR engine
        """
        logger.info(f"Received audio file for transcription: {file.filename}")

        try:
            contents = await file.read()

            # Validate minimum file size
            if len(contents) < 44:  # Minimum WAV header size
                raise ValueError("Invalid WAV file: File too small")

            # Decode the WAV header and get actual audio data
            wav_header_size = 44  # Standard WAV header size
            audio_data = contents[wav_header_size:]

            # Validate audio data size
            if len(audio_data) % 2 != 0:
                raise ValueError("Invalid audio data: Buffer size must be even")

            # Convert to 16-bit PCM samples to float32
            try:
                audio_array = (
                    np.frombuffer(audio_data, dtype=np.int16).astype(np.float32)
                    / 32768.0
                )
            except ValueError as e:
                raise ValueError(
                    f"Audio format error ({type(e).__name__}). Please ensure the file is 16-bit PCM WAV format."
                )

            # Validate audio data
            if len(audio_array) == 0:
                raise ValueError("Empty audio data")

            text = await default_context_cache.asr_engine.async_transcribe_np(
                audio_array
            )
            logger.info("Transcription completed, chars={}", len(text))
            return {"text": text}

        except ValueError as e:
            logger.error(f"Audio format error ({type(e).__name__})")
            return Response(
                content=json.dumps({"error": "audio_format_error"}),
                status_code=400,
                media_type="application/json",
            )
        except Exception as e:
            logger.error(f"Error during transcription ({type(e).__name__})")
            return Response(
                content=json.dumps(
                    {"error": "Internal server error during transcription"}
                ),
                status_code=500,
                media_type="application/json",
            )

    @router.websocket("/tts-ws")
    async def tts_endpoint(websocket: WebSocket):
        """WebSocket endpoint for TTS generation"""
        await websocket.accept()
        logger.info("TTS WebSocket connection established")

        try:
            while True:
                data = await websocket.receive_json()
                text = data.get("text")
                if not text:
                    continue

                logger.info("Received TTS request, chars={}", len(text))

                # Split text into sentences
                sentences = [s.strip() for s in text.split(".") if s.strip()]

                try:
                    # Generate and send audio for each sentence
                    engine = default_context_cache.tts_engine
                    if hasattr(type(engine), "for_voice_turn"):
                        engine = engine.for_voice_turn()
                    for sentence in sentences:
                        sentence = sentence + "."  # Add back the period
                        file_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{str(uuid4())[:8]}"
                        audio_path = (
                            await engine.async_generate_audio(
                                text=sentence, file_name_no_ext=file_name
                            )
                        )
                        if not audio_path:
                            raise RuntimeError("voice_unavailable")
                        logger.info("Generated sentence audio, chars={}", len(sentence))

                        await websocket.send_json(
                            {
                                "status": "partial",
                                "audioPath": audio_path,
                                "text": sentence,
                            }
                        )

                    # Send completion signal
                    await websocket.send_json({"status": "complete"})

                except Exception as e:
                    logger.error(f"Error generating TTS ({type(e).__name__})")
                    await websocket.send_json({"status": "error", "message": "tts_generation_failed"})

        except WebSocketDisconnect:
            logger.info("TTS WebSocket client disconnected")
        except Exception as e:
            logger.error(f"Error in TTS WebSocket connection ({type(e).__name__})")
            await websocket.close()

    return router
