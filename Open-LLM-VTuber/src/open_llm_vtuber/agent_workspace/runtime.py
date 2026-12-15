"""Persistent agent execution on the existing Conversation event loop."""
from __future__ import annotations

import asyncio
from contextlib import ExitStack, asynccontextmanager
from datetime import datetime
import os
from pathlib import Path
import re
import sqlite3

from loguru import logger

from kuro_launcher.tool_review import verify_workspace

from ..character_memory_repository import store_lock
from ..experience_time import through_cutoff
from ..persona import resolve
from . import group, records
from .author import STYLES, compose, summary
from .literature import Papers
from .recall import authored_note, requested
from .store import Journal, WorkError, expect, pack, stamp


class Workspace:
    def __init__(self, desktop):
        self.desktop = desktop
        self.journal = None
        self.operations = None
        self.worker = None
        self.active = {}
        self.speaking = {}
        self.dispatched = set()
        self.playing = set()
        self.wake = asyncio.Event()
        self.changed = set()
        self.failure = ""
        self.stopping = False

    @asynccontextmanager
    async def lifespan(self, app):
        path = os.environ.get("KURO_AGENT_WORK_FILE")
        if not path:
            yield
            return
        with ExitStack() as stack:
            try:
                location = Path(path)
                if not location.is_absolute():
                    raise ValueError("workspace_absolute_path_required")
                location.parent.mkdir(parents=True, exist_ok=True)
                stack.enter_context(store_lock(location))
                journal = Journal(location)
                stack.callback(journal.close)
                self.papers = Papers(journal.source_cooldowns())
                from ..mcpp.operation_journal import OperationJournal
                self.journal = journal
                self.operations = OperationJournal(journal)
                self.desktop.paused = journal.paused()
                self.worker = asyncio.create_task(self._drive())
            except Exception as exc:
                self.failure = type(exc).__name__
                logger.error("Agent workspace disabled ({})", self.failure)
            try:
                yield
            finally:
                if self.worker:
                    self.stopping = True
                    self.worker.cancel()
                    await asyncio.gather(self.worker, return_exceptions=True)
                    running = list(self.active.values())
                    for task in running:
                        task.cancel()
                    await asyncio.gather(*running, return_exceptions=True)
                    await self.papers.close()
                    self.journal = None
                    self.operations = None

    def configurations(self):
        return {self.desktop.primary_actor:self.desktop.default.config, **self.desktop.peers()}

    def persona(self, actor):
        for uid, ctx in self.desktop.host.client_contexts.items():
            if (self.desktop.host.client_roles.get(uid) == "qt-primary"
                    and ctx.character_config.conf_uid == actor and ctx.persona):
                return ctx.persona
        if actor == self.desktop.primary_actor and self.desktop.default.persona:
            return self.desktop.default.persona
        return resolve(self.configurations()[actor].character_config)

    def status(self):
        if not self.journal:
            return dict(state="unavailable" if self.failure else "disabled")
        try:
            counts = self.journal.counts()
        except sqlite3.Error as exc:
            self._stop(exc)
            counts = {}
        return dict(state="failed" if self.failure else "ready", paused=sorted(self.desktop.paused), **counts)

    async def publish(self, owner=None):
        if not self.journal:
            return
        change = [] if owner else list(self.changed)
        if not owner:
            self.changed.clear()
        status = self.status()
        for uid in ([owner] if owner else list(self.desktop.channels)):
            connection = self.desktop.host.client_connections.get(uid)
            if connection:
                try:
                    await connection.send_text(pack(dict(type="agent-work-status", owner=uid, changed=change, **status)))
                except Exception as exc:
                    # Frameworks use different disconnect exceptions. A lost UI
                    # transport must never stop durable work or other agents.
                    logger.debug("Workspace status delivery failed ({})", type(exc).__name__)

    def touch(self, job=None):
        if job:
            self.changed.add(job)
        self.wake.set()

    def bind(self, context):
        executor = getattr(context, "tool_executor", None)
        if executor is not None and (self.journal or self.failure):
            executor.bind_operations(self.operations, context.character_config.conf_uid)
        if self.journal and context.agent_engine:
            context.agent_engine.workspace_context = self.context

    async def context(self, actor, baseline, query):
        """Return this actor's private data and an optional, code-owned style hint."""
        if not self.journal:
            return None
        try:
            data = {}
            style = ""
            if requested(query):
                work = await asyncio.to_thread(authored_note, self.journal.path, actor, query)
                if work:
                    joint = work.get("jointPublication")
                    if work["references"] or joint:
                        names = {uid: cfg.character_config.character_name for uid, cfg in self.configurations().items()}
                        for item in work["references"]:
                            item["collectorName"] = names.get(item["collectedBy"], "")
                        if joint:
                            for item in joint["contributions"]:
                                item["name"] = names.get(item["actor"], "")
                            for source in joint["sources"]:
                                for author in source["citedBy"]:
                                    author["name"] = names.get(author["actor"], "")
                    data["authoredWork"] = work
            if self.journal:
                current = self.journal.current(actor)
                traits = current["traits"]
                cutoff = through_cutoff(query)
                if current["base"] == baseline and traits and cutoff is not None and (
                    not cutoff or datetime.fromtimestamp(current["stamp"]/1000).date().isoformat() <= cutoff
                ):
                    style = STYLES.get(traits["style"], "")
                    data["self"] = dict(actor=actor, version=current["version"], sourceJob=current["job"],
                                        restoredFrom=current["restored"], updatedAtMs=current["stamp"],
                                        interest=traits["interest"], view=traits["view"], style=traits["style"])
            return (pack(data), style) if data else None
        except (sqlite3.Error, KeyError, TypeError, OSError, ValueError):
            logger.warning("Agent note unavailable")
            return None

    async def command(self, websocket, owner, payload):
        rid = payload.get("request_id")
        command = payload.get("command")
        if (not isinstance(rid, str) or not re.fullmatch("[0-9a-f]{32}", rid)
                or not verify_workspace(owner, rid, command, payload.get("signature"))):
            return
        try:
            expect(self.journal is not None and not self.failure, "workspace_unavailable")
            configs = self.configurations()
            baselines = {}
            if command.get("action") in {"profile", "restore"}:
                actor = command["actor"]
                expect(actor in configs, "agent_unavailable")
                baselines[actor] = self.persona(actor).content_digest
            result = self.journal.execute(command, set(configs), baselines)
            if command["action"] == "detail":
                for step in result["job"]["steps"]:
                    if step["phase"] == "speak" and step["state"] == "running":
                        step["playing"] = (command["job"], step["seq"]) in self.playing
            if not result.get("replay"):
                if command["action"] == "restartAgent":
                    try:
                        await self.desktop.restart(owner, command["actor"], command["operation"])
                        result = dict(ok=True, actor=command["actor"])
                    except Exception as exc:
                        result = dict(ok=False, error="agent_restart_failed", reason=type(exc).__name__)
                    self.journal.settle(command["operation"], result)
                if command["action"] == "cancel":
                    for (job, _), task in list(self.active.items()):
                        if job == command["job"]:
                            task.cancel()
                if command["action"] == "pauseAgent":
                    self.desktop.paused = self.journal.paused()
                if "operation" in command and command["action"] != "receipt":
                    self.touch(result.get("job"))
        except WorkError as exc:
            result = dict(ok=False, error=str(exc))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            result = dict(ok=False, error="invalid_work_command")
        except Exception as exc:
            logger.error("Workspace command failed ({})", type(exc).__name__)
            result = dict(ok=False, error="workspace_operation_unconfirmed", unknownResult=True)
        await websocket.send_text(pack(dict(type="agent-work-result", request_id=rid, owner=owner, result=result)))

    def _stop(self, exc):
        if not self.failure:
            self.failure = type(exc).__name__
            logger.error("Workspace scheduler stopped ({})", self.failure)
        self.wake.set()

    async def _drive(self):
        try:
            while not self.failure:
                self.wake.clear()
                as_of = stamp()
                deadlines = []
                for key in self.journal.ready(as_of):
                    try:
                        deadlines.append(self._dispatch(key, as_of))
                    except (ValueError, KeyError, TypeError, IndexError, AttributeError,
                            OverflowError, RecursionError) as exc:
                        # Job-local data must not disable unrelated actors. DB
                        # errors still stop all new claims until the owner recovers.
                        self.journal.block_invalid(key)
                        self.changed.add(key)
                        logger.warning("Blocked invalid work item ({})", type(exc).__name__)
                await self.publish()
                delay = self.journal.wait_seconds(as_of, min(filter(None, deadlines), default=None))
                try:
                    await asyncio.wait_for(self.wake.wait(), delay)
                except asyncio.TimeoutError:
                    pass
        except Exception as exc:
            self._stop(exc)

    def _dispatch(self, key, as_of=None):
        as_of = stamp() if as_of is None else as_of
        deferred = None
        job = self.journal.job(key)
        steps = self.journal.steps(key)
        records.validate(job, steps)
        items = [row for s in steps if s["phase"] == "read" for row in s["result"].get("items", [])]
        done = {(step["actor"], step["phase"]) for step in steps if step["state"] in {"done", "skipped"}}
        pending = [step for step in steps if step["state"] not in {"done", "skipped", "cancelled"}]
        if not pending:
            self.journal.complete(job, items)
            self.touch(key)
            return
        all_read = all((a, "read") in done for a in job["actors"])
        if job["mode"] == "research" and all_read and not job["outcome"] and not self.journal.has_new(job, items):
            self.journal.complete(job, items, quiet=True)
            self.touch(key)
            return
        for step in pending:
            actor, phase = step["actor"], step["phase"]
            if (step["state"] != "queued" or actor in self.desktop.paused
                    or (key, step["seq"]) in self.active):
                continue
            if phase == "read":
                until = step["result"].get("deferUntil", 0)
                if until > as_of:
                    deferred = min(deferred, until) if deferred else until
                    continue
            if phase == "plan" and not job["topic"] and actor != job["actors"][0]:
                continue  # The lead chooses the common question first.
            if phase == "read" and (actor, "plan") not in done:
                continue
            if phase == "write" and job["mode"] == "group":
                before = job["actors"][:job["actors"].index(actor)]
                if not all((speaker,"write") in done for speaker in before):
                    continue
            if phase == "write" and job["mode"] == "research":
                if (actor, "read") not in done or (job["repeatDays"] and not all_read):
                    continue
            if phase == "synthesis" and not all((a, "write") in done for a in job["actors"]):
                continue
            if phase == "speak" and any(
                earlier["seq"] < step["seq"] and (key, earlier["seq"]) not in self.dispatched
                for earlier in pending
            ):
                continue
            claimed = self.journal.claim(key, step)
            index = (key, step["seq"])
            task = asyncio.create_task(self._run(job, claimed))
            self.active[index] = task
            task.add_done_callback(lambda future, position=index, attempt=claimed["attempt"]:
                                   self._retire(position, attempt, future))
            self.changed.add(key)
        return deferred

    def audio_dispatched(self, job, seq):
        self.dispatched.add((job, seq))
        self.touch(job)

    def playback_changed(self, step, playing):
        index = (step["job"], step["seq"])
        if playing:
            self.playing.add(index)
        else:
            self.playing.discard(index)
        self.touch(index[0])

    def _retire(self, index, attempt, task):
        self.playing.discard(index)
        self.dispatched.discard(index)
        self.active.pop(index, None)
        failure = None if task.cancelled() else task.exception()
        if not self.stopping and (task.cancelled() or failure):
            if isinstance(failure, sqlite3.Error):
                self._stop(failure)
            else:
                try:
                    self.journal.lost_receipt(*index, attempt)
                except sqlite3.Error as exc:
                    self._stop(exc)
                if failure:
                    logger.error("Work receipt unavailable ({})", type(failure).__name__)
        self.touch(index[0])

    async def _run(self, job, step):
        actor, phase, key = step["actor"], step["phase"], step["job"]
        base, error, result = "", None, {}
        try:
            config = self.configurations().get(actor)
            expect(config and actor not in self.desktop.failures, "agent_unavailable")
            persona = self.persona(actor)
            base = persona.content_digest
            steps = self.journal.steps(key)
            if phase == "read":
                plan = next(s for s in steps if s["phase"] == "plan" and s["actor"] == actor)
                number = job["actors"].index(actor)
                topic = plan["result"]
                result = await self.papers.search(topic["query"], job["source"], number,
                                                  focus=topic.get("focus", ""),
                                                  preferred=topic.get("preferred", ""))
                for i, item in enumerate(result["items"], 1):
                    item["label"] = f"S{number+1}.{i}"
                error = result.get("error")
            elif phase == "speak":
                from .voice import present
                source = step["result"].get("target")
                if source is None:
                    source = next(s["seq"] for s in steps if s["actor"] == actor and s["phase"] == "write")
                result = await present(self.desktop, actor, step, steps[source]["result"], source)
                error = result.get("error")
            else:
                handoff = None
                if job["parent"] and job["mode"] != "group":
                    parent = self.journal.job(job["parent"])
                    handoff = summary(parent, self.journal.steps(parent["id"]), handoff=True)
                latest = self.journal.current(actor)
                traits = latest["traits"] if latest["base"] == base else {}
                names = {uid: profile.character_config.character_name for uid, profile in self.configurations().items()}
                if handoff:
                    for row in handoff["findings"]:
                        row["author"] = names.get(row["author"], row["author"])
                # Leave the claim version intact for the publication fence.
                effective = dict(step, selfVersion=latest["version"] if traits else 0)
                dialogue = None
                if job["mode"] == "group":
                    uid = next((ids[actor] for ids in self.desktop.channels.values() if actor in ids), None)
                    engine = getattr(self.desktop.host.client_contexts.get(uid), "agent_engine", None)
                    dialogue = group.discussion(self.journal, job, effective, steps, names, engine)
                result = await compose(config, persona, job, effective, steps, traits, handoff, names, dialogue=dialogue)
        except asyncio.CancelledError as exc:
            if getattr(exc, "telemetry", None):
                self.journal.record_cancelled_usage(step, exc.telemetry)
            raise
        except WorkError as exc:
            result = getattr(exc, "telemetry", {})
            error = str(exc)
        except Exception as exc:
            logger.warning("Work step {} {} failed ({})", actor, phase, type(exc).__name__)
            error = "work_step_failed"
        uncertain = phase in {"plan", "write", "synthesis"} and error in {"model_connection", "work_step_failed"}
        self.journal.finish(step, result, base, error=error, unknown=uncertain)
