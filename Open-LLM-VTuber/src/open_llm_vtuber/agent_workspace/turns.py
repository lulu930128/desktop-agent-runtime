"""One actor lease per turn. Keep Qt's selected history independent of Web."""
from __future__ import annotations

import asyncio
from copy import copy
import json
import re
import os
from pathlib import Path
from uuid import UUID

from loguru import logger

from .. import chat_history_manager as history_owner
from ..conversations.primary_output import PrimaryConversationOutput
from . import projects
from .receipts import now, digest
from .records import expect, WorkError
from .store import pack


def check_history(actor, history):
    expect(isinstance(history, str) and history and not re.search(r'[\\/:*?"<>|\x00]', history), "INVALID")
    path = Path(history_owner._get_safe_history_path(actor, history))
    expect(path.stem == history and path.is_file() and not path.is_symlink() and not path.parent.is_symlink()
           and path.name in os.listdir(path.parent), "HISTORY_UNAVAILABLE")


def history_view(actor, history, **options):
    from ..conversation_history_index import _CONVERSATION_HISTORY_INDEX

    check_history(actor, history)
    for _ in range(3):
        try:
            result = _CONVERSATION_HISTORY_INDEX.read_page(actor, history, 0, "", "", web=options)
        except FileNotFoundError:
            raise WorkError("HISTORY_UNAVAILABLE") from None
        if result.get("changed"):
            continue
        for row in result.get("timeline", ()):
            ordinal = row.pop("ordinal")
            if not row["message_id"]:
                original = {key: row[key] for key in ("role", "timestamp", "content")}
                row["message_id"] = digest([actor, history, ordinal, original])
        return result
    raise WorkError("CONFLICT")


def timeline(actor, history):
    return history_view(actor, history, size=None)["timeline"]


def capture(receipt, event):
    kind = event.get("type")
    if kind == "tool_call_status":
        name = event.get("tool_name", "")
        key = event.get("tool_id") or name
        row = dict(id=key, name=name, state=event["status"], at=event.get("timestamp") or now(),
                   server=name.partition("::")[0] if "::" in name else None,
                   evidence={k: event[k] for k in ("stage", "outcome", "reason_code", "result_received",
                             "may_have_executed", "source_fields", "market", "operation_id") if k in event})
        from kuro_launcher.tool_policy_settings import tool_action
        from ..mcpp.tool_identity import split_identity
        owner, wire = split_identity(name)
        row["server"] = owner or None
        row["label"] = tool_action(name)
        previous = next((t for t in receipt["tools"] if t["id"] == key), None)
        if previous:
            row["offset"] = previous.get("offset")
            if previous.get("started"):
                row["started"] = previous["started"]
            previous.update(row)
        else:
            row["offset"] = len(receipt["text"].encode("utf-16-le")) // 2
            receipt["tools"].append(row)
        if row["state"] == "running" and not row.get("started"):
            (previous or row)["started"] = row["at"]
        receipt["progress"] = "tool" if any(t["state"] in ("running", "pending") for t in receipt["tools"]) else "generating"
    elif kind == "model-usage":
        receipt["usage"] = event.get("requests")
        if event.get("status") not in ("completed", "cancelled"):
            receipt["error"] = "MODEL_INCOMPLETE"
    elif kind == "error":
        receipt["error"] = "CONVERSATION_FAILED"
    elif kind == "control" and event.get("text") == "conversation-chain-start":
        receipt["turn"] = event.get("turn_id", receipt["turn"])
        receipt["progress"] = "generating"
    elif kind == "audio" and event.get("display_append"):
        text = event.get("display_text") or {}
        receipt["text"] += text.get("text", "") if isinstance(text, dict) else str(text)
        receipt.update(updated=now(), progress="generating")
        return False
    elif kind == "speech-status":
        receipt["speech"] = {k: event[k] for k in ("status", "reason", "speech_request_id") if k in event}
    else:
        return False
    return True


async def isolate(context, receipt, project, query, explicit, core="", prepared_llm=None):
    """Rebind the agent's closure, not its shared client, transport or policy."""
    from ..agent.agents.basic_memory_agent import BasicMemoryAgent
    from ..agent.stateless_llm.openai_compatible_llm import AsyncLLM
    from ..agent.stateless_llm.reasoning import capability
    from ..mcpp.json_detector import StreamJSONDetector
    result = copy(context)
    agent = result.agent_engine = copy(context.agent_engine)
    # Only the per-turn agent can offer a draft. The executor and Qt are shared.
    agent.web_calendar_offer = None
    if receipt.get("source") == "web":
        from .web_calendar import offer_create
        agent.web_calendar_offer = lambda name, args: offer_create(receipt, name, args)
    expect(isinstance(agent, BasicMemoryAgent), "UNSUPPORTED_AGENT")
    role = result.character_config = copy(context.character_config)
    role.active_project_id = receipt["project"]
    settings = receipt["settings"]
    result.history_uid = receipt["history"]
    llm = prepared_llm or agent._llm
    if prepared_llm is None and settings["model"] and settings["model"] != getattr(llm, "model", None):
        expect(isinstance(llm, AsyncLLM) and not getattr(context.config, "local_only", False), "MODEL_UNAVAILABLE")
        cap = capability("openai_compatible_llm", settings["model"], str(llm.client.base_url))
        expect(cap.status != "unknown", "MODEL_UNAVAILABLE")
        llm = copy(llm)
        llm.model = settings["model"]
        llm.reasoning_capability = cap
        llm._uses_responses = cap.route == "responses"
    agent._json_detector = StreamJSONDetector()
    agent._set_llm(llm)
    agent.project_tools = tuple(project["tools"]) if project else ()
    agent.project_memory = project["memory"] if project else ""
    agent.market_project = bool(project and ("omi-search" in agent.project_tools or
        any(name.startswith("omi-search::") for name in agent.project_tools) or
        re.search(r"\bOMI\b", project["instructions"], re.I)))
    if project or explicit or getattr(context.character_config, "active_project_id", ""):
        role.project_prompt_path = role.tool_prompt_path = role.response_style_prompt_path = ""
        base = await result.construct_system_prompt(role, role.persona_prompt, persona=result.persona)
    else:
        base = context.system_prompt
    rendered = projects.render(project, query)
    from .turn_stream import FORMAT_HINT
    result.system_prompt = "\n\n".join(x for x in (base,
        "[Workspace Core Instructions]\n" + core if core else "", rendered,
        FORMAT_HINT if receipt.get("renderer") == "web-v1" else "",
        "[Response Style]\n" + settings["style"] if settings["style"] else "") if x)
    receipt["settings"]["promptDigest"] = digest(result.system_prompt)
    agent.set_system(result.system_prompt)
    await asyncio.to_thread(agent.set_memory_from_history, receipt["actor"], receipt["history"])
    return result


class Turns:
    def notify_turn(self, receipt):
        for event in self.turn_listeners.get(receipt["request"], ()):
            event.set()

    def watch_turn(self, receipt):
        from .turn_stream import watch
        return watch(self, receipt)

    def start(self, actor, history, args, request, local, native, *, catalog=None):
        uid, context = self.target(actor)
        expect(self.host._is_client_idle_for_switch(uid)[0] and not getattr(context, "qt_profile_switching", False)
               and actor not in self.active and actor not in self.refreshing, "BUSY")
        expect(actor not in self.desktop.paused, "PAUSED")
        query = args["message"]
        expect(isinstance(query, str) and (query.strip() or native) and len(query) <= 131072, "INVALID")
        if native and not local:
            expect(args.get("media") and native.keys() <= {"images", "files"}
                   and (native.get("images") or native.get("files")), "INVALID")
            # History already shows uploaded filenames. The image route only
            # carries pixels to the model, so leave a count in the visible turn.
            if not query.strip():
                query = "請分析我附上的檔案。"
            if native.get("images"):
                query += f"\n圖片：{len(native['images'])} 張"
        if history:
            check_history(actor, history)
        bindings = self.store.bindings(actor)
        explicit = history in bindings or "project" in args or not history
        key = bindings.get(history, "")
        if not history:
            key = args.get("project", "")
        expect(key == args.get("project", key), "CONFLICT")
        project = self.projects.read(key) if key else None
        config = self.settings(actor, history, project, context, catalog, include_core=not local)
        settings = dict(config["effective"], sources=dict(config["sources"]), version=config["version"])
        if not local and ("turn" in args or "settingsVersion" in args):
            from .turn_models import validate
            validate(args, config, catalog)
            for field, value in args.get("turn", {}).items():
                settings[field] = value
                settings["sources"][field] = "turn"
        if not local and config.get("fallbackFrom") and settings["model"] == config["effective"]["model"]:
            settings["fallbackFrom"] = config["fallbackFrom"]
        if local and native and "reasoning_effort" in native:
            projects.validate({"thinking": native["reasoning_effort"]})
            settings["thinking"] = native["reasoning_effort"]
            settings["sources"]["thinking"] = "turn"
        if not history:
            history = history_owner.create_new_history(actor, origin=args.get("origin", "normal"))
            expect(history, "HISTORY_UNAVAILABLE")
        if history not in bindings:
            self.store.bind(actor, history, key)
        receipt = dict(id=request, request=request, turn=UUID(request).hex, actor=actor, history=history,
                       project=key, revision=project["revision"] if project else 0,
                       source="qt" if local else "web", target="desktop", state="pending", progress="accepted",
                       text="", settings=settings, tools=[], started=now(), updated=now())
        if not local and args.get("renderer") == "web-v1":
            receipt["renderer"] = "web-v1"
        self.store.save(request, receipt, "pending")
        task = asyncio.create_task(self.run(uid, context, receipt, project, query, explicit, native, config.get("coreInstructions", ""), catalog))
        # A completed output's ending flag must never queue a second request
        # over this turn while its isolated context is still loading.
        self.host.primary_outputs.pop(uid, None)
        self.host.current_conversation_tasks[uid] = task
        self.active[actor] = (task, receipt, uid)
        task.add_done_callback(lambda future: self.complete(future, receipt))
        return dict(receipt)

    async def changed(self, receipt):
        try:
            uid, _ = self.target(receipt["actor"])
            event = {k: receipt[k] for k in ("actor", "history", "request", "state")}
            await asyncio.wait_for(self.host.client_connections[uid].send_text(
                pack(dict(event, type="workspace-changed"))), 2)
        except Exception:
            logger.debug("Workspace listener unavailable")

    async def run(self, uid, original, receipt, project, query, explicit, native, core="", catalog=None):
        from contextlib import AsyncExitStack
        from .turn_models import prepare
        async with AsyncExitStack() as stack:
            llm = None
            if receipt["source"] == "web" and catalog and catalog["managed"]:
                if receipt["settings"]["model"].startswith("ollama:"):
                    receipt.update(progress="載入本機模型", updated=now())
                    self.notify_turn(receipt)
                llm = await prepare(original.agent_engine._llm, receipt["settings"], catalog,
                                    self.store.read(("selection", receipt["actor"])).get("lastLocal", {}), stack)
            await self.run_prepared(uid, original, receipt, project, query, explicit, native, core, llm)

    async def run_prepared(self, uid, original, receipt, project, query, explicit, native, core, llm):
        from kuro_launcher.tool_review import ToolReviews
        from ..conversations.single_conversation import process_single_conversation
        from .voice import bind_turn
        actor = receipt["actor"]
        await self.changed(receipt)
        context = await isolate(original, receipt, project, query, explicit, core, llm)
        if receipt.get("renderer") == "web-v1":
            def activity(stage, summary):
                if receipt["settings"].get("provider") == "ollama":
                    done = sum(t["state"] == "completed" for t in receipt["tools"])
                    if done:
                        summary += f" · 已完成 {done} 次工具操作"
                receipt.update(progress=stage, publicSummary=summary, updated=now())
                self.notify_turn(receipt)
            context.agent_engine.web_activity = activity
        identity = dict(conf_uid=actor, history_uid=receipt["history"], client_uid=uid,
                        context_id=self.host._history_identity(original)["context_id"])
        socket = self.host.client_connections.get(uid)
        # Resolved Web media is not a paired Qt connection or microphone event.
        qt = native if receipt["source"] == "qt" else None

        async def emit(raw):
            event = json.loads(raw)
            if capture(receipt, event):
                if event.get("type") == "tool_call_status" and receipt["settings"].get("provider") == "ollama":
                    label = event.get("tool_name", "").split("::")[-1]
                    if label and label.isascii() and label.replace("_", "").isalnum():
                        verb = {"completed": "已完成", "error": "未完成", "pending": "等待確認"}.get(event.get("status"), "執行中")
                        receipt["progress"] = f"{verb} · {label[:64]}"
                self.store.save(receipt["id"], receipt, "pending")
                self.notify_turn(receipt)
            elif event.get("type") == "audio" and event.get("display_append"):
                self.notify_turn(receipt)
            if qt and socket:
                try:
                    await socket.send_text(raw)
                except Exception:
                    logger.debug("Qt detached during turn")

        def current():
            if (self.host.client_contexts.get(uid) is original and original.history_uid == receipt["history"]
                    and not getattr(original, "qt_profile_switching", False)
                    and self.host._history_identity(original)["context_id"] == identity["context_id"]):
                return identity
            return {}

        executor = context.tool_executor
        if executor is not None:
            executor.reviews = ToolReviews.paired(executor.reviews, (qt or {}).get("review_verifier"),
                                                 current, socket.send_text if socket else emit)
        output = PrimaryConversationOutput(emit, lambda: self.desktop.recipients(actor), identity=identity)
        output.speech_lock = self.desktop.speech
        output.playback_lock = self.desktop.playback
        output.workspace_turn_id = receipt["turn"]

        def voice_policy():
            policy = {}
            for scope, key in self.keys(actor, receipt["history"]).items():
                if scope == "conversation" and receipt["project"]:
                    policy.update(self.projects.read(receipt["project"])["voice"])
                policy.update(self.store.read(key).get("voice", {}))
            return policy

        bind_turn(self.desktop, output, actor=actor, history=receipt["history"], request=receipt["id"],
                  project=receipt["project"], source=receipt["source"], policy=voice_policy)
        self.host.primary_outputs[uid] = output
        metadata = {}
        if receipt["settings"]["thinking"] == "default":
            metadata["_workspace_model_default"] = True
        elif receipt["settings"]["thinking"]:
            metadata["reasoning_effort"] = receipt["settings"]["thinking"]
        try:
            await process_single_conversation(context=context, websocket_send=output, client_uid=uid,
                user_input=(qt or {}).get("audio", query), images=(native or {}).get("images"),
                files=(native or {}).get("files"), session_emoji="💬", metadata=metadata)
            answer = (await asyncio.to_thread(history_view, actor, receipt["history"], turn=receipt["turn"]))["answer"]
            expect(answer and answer["completion"] == "complete", "ANSWER_UNCONFIRMED")
            receipt["text"] = answer["content"]
        finally:
            output.voice_turn.finish()
            if current():
                original.last_chat_speech = getattr(context, "last_chat_speech", None)
                await asyncio.to_thread(original.agent_engine.set_memory_from_history, actor, receipt["history"])

    def complete(self, task, receipt):
        self.active.pop(receipt["actor"], None)
        if task.cancelled():
            state = "cancelled"
        else:
            failure = task.exception()
            if failure:
                logger.warning("Workspace turn stopped ({})", type(failure).__name__)
                receipt.setdefault("error", str(failure) if isinstance(failure, WorkError) else "CONVERSATION_FAILED")
            state = "failed" if receipt.get("error") else "finished"
        receipt.update(state=state, progress=state)
        self.store.save(receipt["id"], receipt, state)
        self.notify_turn(receipt)
        asyncio.create_task(self.changed(receipt))
