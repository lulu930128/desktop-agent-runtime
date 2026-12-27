from typing import Any, Dict, List, Optional, Union
import asyncio
import json
from loguru import logger
from fastapi import WebSocket
import numpy as np

from ..agent.output_types import AudioOutput, SentenceOutput

from .conversation_utils import (
    create_batch_input,
    format_uploaded_file_display_text,
    process_agent_output,
    process_user_input,
    summarize_uploaded_files,
    finalize_conversation_turn,
    cleanup_conversation,
    EMOJI_LIST,
)
from .types import (
    BroadcastFunc,
    GroupConversationState,
    BroadcastContext,
    WebSocketSend,
)
from ..service_context import ServiceContext
from ..chat_history_manager import store_message
from ..chat_event_manager import await_history_write, store_history_event_async
from ..mcpp.privacy import project, safe_text
from .tts_manager import TTSTaskManager


async def process_group_conversation(
    client_contexts: Dict[str, ServiceContext],
    client_connections: Dict[str, WebSocket],
    broadcast_func: BroadcastFunc,
    group_members: List[str],
    initiator_client_uid: str,
    user_input: Union[str, np.ndarray],
    images: Optional[List[Dict[str, Any]]] = None,
    files: Optional[List[Dict[str, Any]]] = None,
    session_emoji: str = np.random.choice(EMOJI_LIST),
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    """Process group conversation

    Args:
        client_contexts: Dictionary of client contexts
        client_connections: Dictionary of client WebSocket connections
        broadcast_func: Function to broadcast messages to group
        group_members: List of group member UIDs
        initiator_client_uid: UID of conversation initiator
        user_input: Text or audio input from user
        images: Optional list of image data
        files: Optional list of uploaded file data
        session_emoji: Emoji identifier for the conversation
        metadata: Optional metadata for special processing flags
    """
    # Create TTSTaskManager for each member
    tts_managers = {uid: TTSTaskManager() for uid in group_members}

    try:
        logger.info(f"Group Conversation Chain {session_emoji} started!")

        # Initialize state with group_id
        state = GroupConversationState(
            group_id=f"group_{initiator_client_uid}",  # Use same format as chat_group
            session_emoji=session_emoji,
            group_queue=list(group_members),
            memory_index={
                uid: 0 for uid in group_members
            },  # Initialize memory index for each member
        )

        # Initialize group conversation context for each AI
        init_group_conversation_contexts(client_contexts)
        member_histories = [(client_contexts[uid].character_config.conf_uid, client_contexts[uid].history_uid)
                            for uid in group_members]

        # Get human name from initiator context
        initiator_context = client_contexts.get(initiator_client_uid)
        human_name = (
            initiator_context.character_config.human_name
            if initiator_context
            else "Human"
        )

        # Process initial input
        display_input_text = await process_group_input(
            user_input=user_input,
            initiator_context=initiator_context,
            initiator_ws_send=client_connections[initiator_client_uid].send_text,
            broadcast_func=broadcast_func,
            group_members=group_members,
            initiator_client_uid=initiator_client_uid,
        )
        input_text = display_input_text
        file_notes = await summarize_uploaded_files(
            files,
            initiator_context.asr_engine if initiator_context else None,
        )
        if file_notes:
            input_text = "\n\n".join(
                part
                for part in [
                    input_text,
                    "[Uploaded file analysis]\n" + "\n\n".join(file_notes),
                ]
                if part
            )
        visible_input_text = format_uploaded_file_display_text(display_input_text, files)

        # Check if we should skip storing this input to history
        skip_history = metadata and metadata.get("skip_history", False)

        if not skip_history:
            for actor, history in member_histories:
                await await_history_write(store_message,
                    conf_uid=actor, history_uid=history,
                    role="human",
                    content=visible_input_text,
                    name=human_name,
                )
        else:
            logger.debug("Skipping storing proactive speak input to group history")

        state.conversation_history = [f"{human_name}: {input_text}"]

        is_first_responder = False
        # Main conversation loop
        while state.group_queue:
            try:
                current_member_uid = state.group_queue.pop(0)

                # Native control applies to every responder in the group.
                current_metadata = {k: v for k, v in (metadata or {}).items()
                                    if k in ("reasoning_effort", "skip_history")} or None
                if is_first_responder:
                    current_metadata = metadata
                    is_first_responder = False

                await handle_group_member_turn(
                    current_member_uid=current_member_uid,
                    state=state,
                    client_contexts=client_contexts,
                    client_connections=client_connections,
                    broadcast_func=broadcast_func,
                    group_members=group_members,
                    images=images,
                    files=files,
                    tts_manager=tts_managers[current_member_uid],
                    metadata=current_metadata,
                )
            except Exception as e:
                logger.error('Error in group member turn; payload details omitted.')
                await handle_member_error(
                    broadcast_func, group_members, "Error in conversation; details omitted."
                )

    except asyncio.CancelledError:
        logger.info(
            f"🤡👍 Group Conversation {session_emoji} cancelled because interrupted."
        )
        raise
    except Exception as e:
        logger.error('Error in group conversation chain; payload details omitted.')
        await handle_member_error(
            broadcast_func, group_members, "Fatal error in conversation; details omitted."
        )
        raise
    finally:
        # Cleanup all TTS managers
        for tts_manager in tts_managers.values():
            cleanup_conversation(tts_manager, session_emoji)
        # Clean up
        GroupConversationState.remove_state(state.group_id)


def init_group_conversation_state(
    group_members: List[str], session_emoji: str
) -> GroupConversationState:
    """Initialize group conversation state"""
    return GroupConversationState(
        conversation_history=[],
        memory_index={uid: 0 for uid in group_members},
        group_queue=list(group_members),
        session_emoji=session_emoji,
    )


def init_group_conversation_contexts(
    client_contexts: Dict[str, ServiceContext],
) -> None:
    """Initialize group conversation context for each AI participant"""
    ai_names = [ctx.character_config.character_name for ctx in client_contexts.values()]

    for context in client_contexts.values():
        agent = context.agent_engine
        if hasattr(agent, "start_group_conversation"):
            agent.start_group_conversation(
                human_name="Human",
                ai_participants=[
                    name
                    for name in ai_names
                    if name != context.character_config.character_name
                ],
            )
            logger.debug(
                f"Initialized group conversation context for "
                f"{context.character_config.character_name}"
            )


async def process_group_input(
    user_input: Union[str, np.ndarray],
    initiator_context: ServiceContext,
    initiator_ws_send: WebSocketSend,
    broadcast_func: BroadcastFunc,
    group_members: List[str],
    initiator_client_uid: str,
) -> str:
    """Process and broadcast user input to group"""
    input_text = await process_user_input(
        user_input, initiator_context.asr_engine, initiator_ws_send
    )
    await broadcast_transcription(
        broadcast_func, group_members, input_text, initiator_client_uid
    )
    return input_text


async def broadcast_transcription(
    broadcast_func: BroadcastFunc,
    group_members: List[str],
    text: str,
    exclude_uid: str,
) -> None:
    """Broadcast transcription to group members"""
    await broadcast_func(
        group_members,
        {
            "type": "user-input-transcription",
            "text": text,
        },
        exclude_uid,
    )


async def handle_group_member_turn(
    current_member_uid: str,
    state: GroupConversationState,
    client_contexts: Dict[str, ServiceContext],
    client_connections: Dict[str, WebSocket],
    broadcast_func: BroadcastFunc,
    group_members: List[str],
    images: Optional[List[Dict[str, Any]]],
    files: Optional[List[Dict[str, Any]]],
    tts_manager: TTSTaskManager,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    """Handle a single group member's conversation turn"""
    from ..agent.stateless_llm.reasoning import role_turn
    from uuid import uuid4
    # Update current speaker before processing
    state.current_speaker_uid = current_member_uid

    context = client_contexts[current_member_uid]
    current_ws_send = client_connections[current_member_uid].send_text
    actor = context.character_config.conf_uid
    history = context.history_uid
    project_id = getattr(context.character_config, "active_project_id", "") or ""
    skip_history = bool((metadata or {}).get("skip_history"))
    members = [(client_contexts[uid].character_config.conf_uid, client_contexts[uid].history_uid)
               for uid in group_members]
    await broadcast_thinking_state(broadcast_func, group_members)

    new_messages = state.conversation_history[state.memory_index[current_member_uid] :]
    new_context = "\n".join(new_messages) if new_messages else ""

    llm = getattr(context.agent_engine, "_llm", None)
    reasoning = role_turn(actor, getattr(llm, "model", ""), (metadata or {}).get("reasoning_effort"))
    turn_id = uuid4().hex
    metadata = dict(metadata or {}, _reasoning_turn=reasoning, memory_turn_id=turn_id)
    batch_input = create_batch_input(
        input_text=new_context,
        images=images,
        files=files,
        from_name="Human",
        metadata=metadata,
    )

    from .single_conversation import _record_speech_status
    tool_states = {}
    pending = set()

    def observe_tool(event):
        _record_speech_status(tool_states, event)
        key = event.get("tool_id") or event.get("tool_name")
        if event.get("status") in ("running", "pending"):
            pending.add(key)
        else:
            pending.discard(key)

    state_code = "failed"
    try:
        full_response = await process_member_response(
            context=context,
            batch_input=batch_input,
            current_ws_send=current_ws_send,
            tts_manager=tts_manager,
            broadcast_func=broadcast_func,
            group_members=group_members,
            observe_tool=observe_tool,
        )
        complete = full_response and reasoning.requests and reasoning.requests[-1]["status"] == "completed"
        state_code = "completed" if complete else "incomplete"
    except asyncio.CancelledError:
        state_code = "cancelled"
        raise
    finally:
        if reasoning.requests:
            statuses = [status for name, status in tool_states.values() if name != "model"]
            detail = dict(turn_id=turn_id, project_id=project_id,
                          **reasoning.receipt(state_code, statuses + ["unknown"] * len(pending)))
            if history and not skip_history:
                await store_history_event_async(conf_uid=actor, history_uid=history, notify=current_ws_send,
                                    event_type="model_usage",
                                    title="模型用量", status=state_code, detail=detail, compact_detail=False)
            try:
                await current_ws_send(json.dumps(dict(type="model-usage", **detail)))
            except Exception:
                logger.warning("Group usage delivery unavailable")

    if full_response and not skip_history:
        for member_actor, member_history in members:
            await await_history_write(store_message, conf_uid=member_actor, history_uid=member_history,
                                      role="ai", content=full_response,
                                      name=context.character_config.character_name,
                                      avatar=context.character_config.avatar)

    if tts_manager.task_list:
        await asyncio.gather(*tts_manager.task_list)
        await current_ws_send(json.dumps({"type": "backend-synth-complete"}))

        broadcast_ctx = BroadcastContext(
            broadcast_func=broadcast_func,
            group_members=group_members,
            current_client_uid=current_member_uid,
        )

        await finalize_conversation_turn(
            tts_manager=tts_manager,
            websocket_send=current_ws_send,
            client_uid=current_member_uid,
            broadcast_ctx=broadcast_ctx,
        )

    if full_response:
        ai_message = f"{context.character_config.character_name}: {full_response}"
        state.conversation_history.append(ai_message)
        logger.info('Appended complete response; payload details omitted.')

    state.memory_index[current_member_uid] = len(state.conversation_history)
    state.group_queue.append(current_member_uid)

    # Clear speaker after turn completes
    state.current_speaker_uid = None


async def broadcast_thinking_state(
    broadcast_func: BroadcastFunc, group_members: List[str]
) -> None:
    """Broadcast thinking state to group"""
    await broadcast_func(
        group_members,
        {"type": "control", "text": "conversation-chain-start"},
    )
    await broadcast_func(
        group_members,
        {"type": "full-text", "text": "Thinking..."},
    )


async def handle_member_error(
    broadcast_func: BroadcastFunc,
    group_members: List[str],
    error_message: str,
) -> None:
    """Handle and broadcast member error"""
    await broadcast_func(
        group_members,
        {
            "type": "error",
            "message": error_message,
        },
    )


async def process_member_response(
    context: ServiceContext,
    batch_input: Any,
    current_ws_send: WebSocketSend,
    tts_manager: TTSTaskManager,
    broadcast_func: Optional[BroadcastFunc] = None,
    group_members: Optional[List[str]] = None,
    observe_tool=None,
) -> str:
    """Process group member's response, handling text/audio and tool status events."""
    full_response = ""

    try:
        # agent.chat now yields Union[SentenceOutput, Dict[str, Any]]
        engine = getattr(context, "tts_engine", None)
        if hasattr(type(engine), "for_voice_turn"):
            try:
                engine = engine.for_voice_turn()
            except (ValueError, OSError):
                logger.warning("Group voice settings unavailable; keeping display only.")
                engine = None
        agent_output_stream = context.agent_engine.chat(batch_input)

        async for output_item in agent_output_stream:
            if (
                isinstance(output_item, dict)
                and output_item.get("type") == "tool_call_status"
            ):
                output_item = project(output_item)
                if observe_tool is not None:
                    observe_tool(output_item)
                output_item["content"] = safe_text(str(output_item.get("content") or ""), limit=2048)
                if broadcast_func and group_members:
                    logger.debug('Broadcasting tool status update; payload details omitted.')
                    output_item["name"] = context.character_config.character_name
                    await broadcast_func(group_members, output_item)
                else:
                    logger.warning(
                        "Cannot broadcast tool status: broadcast_func or group_members missing."
                    )
            elif isinstance(output_item, (SentenceOutput, AudioOutput)):
                # Handle SentenceOutput or AudioOutput: Send to current user, broadcast audio later if needed
                response_part = await process_agent_output(
                    output=output_item,
                    character_config=context.character_config,
                    live2d_model=context.live2d_model,
                    tts_engine=engine,
                    websocket_send=current_ws_send,  # Send TTS/display text directly to speaker's client
                    tts_manager=tts_manager,
                    translate_engine=context.translate_engine,
                )
                full_response += response_part  # Accumulate text response
            else:
                logger.warning('Received unexpected item type from agent chat stream; payload details omitted.')

    except Exception as e:
        logger.error('Error processing group member response stream; payload details omitted.')
        await current_ws_send(
            json.dumps(
                {"type": "error", "message": "Error processing response; details omitted."}
            )
        )

    return full_response
