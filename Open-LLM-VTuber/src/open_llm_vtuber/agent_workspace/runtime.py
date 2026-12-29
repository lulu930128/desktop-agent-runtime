"""Persistent agent execution on the existing Conversation event loop."""
from __future__ import annotations

import asyncio
from contextlib import ExitStack, asynccontextmanager
from datetime import datetime
import os
from pathlib import Path
import re
import sqlite3
from time import perf_counter_ns

from loguru import logger

from kuro_launcher.tool_review import verify_workspace

from ..character_memory_repository import store_lock
from ..experience_time import through_cutoff
from ..persona import resolve
from . import exploration, group, records, life, life_budget, life_actions, life_social
from .author import STYLES, compose, summary
from .literature import Papers
from .pet_activity import PHASES, PetActivity
from .recall import authored_note, requested
from .intent import activity_requested, addresses_other_actor
from .store import Journal, WorkError, expect, pack, stamp


class Workspace:
    def __init__(self, desktop):
        self.desktop = desktop
        self.pet_activity = PetActivity(desktop)
        self.journal = None
        self.operations = None
        self.worker = None
        self.active = {}
        self.local_inference = None
        self.speaking = {}
        self.dispatched = set()
        self.playing = set()
        self.wake = asyncio.Event()
        self._watched_turns = set()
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
                self.operations.plan_changed = self.touch
                self.desktop.paused = journal.paused()
                if os.environ.get("KURO_PROJECTS_DIR"):
                    from .gateway import Gateway
                    try:
                        self.desktop.gateway = Gateway.open(self.desktop, journal)
                    except Exception as exc:
                        logger.error("Private workspace unavailable ({})", type(exc).__name__)
                if os.environ.pop("KURO_VERIFY_RETRIEVAL", "") == "1":
                    from ..memory_profile import check_retrieval
                    try:
                        self.retrieval_check = await asyncio.to_thread(check_retrieval, tuple(self.configurations()))
                    except Exception as exc:
                        self.retrieval_check = {"failure":type(exc).__name__}
                self.worker = asyncio.create_task(self._drive())
            except Exception as exc:
                self.failure = type(exc).__name__
                logger.error("Agent workspace disabled ({})", self.failure)
            try:
                yield
            finally:
                if self.worker:
                    self.stopping = True
                    self.wake.set()
                    self.worker.cancel()
                    await asyncio.gather(self.worker, return_exceptions=True)
                    running = list(self.active.values())
                    for task in running:
                        task.cancel()
                    await asyncio.gather(*running, return_exceptions=True)
                    for turn in self._watched_turns:
                        turn.remove_done_callback(self._turn_ended)
                    self._watched_turns.clear()
                    await self.pet_activity.close()
                    gateway = getattr(self.desktop, "gateway", None)
                    if gateway:
                        await gateway.close()
                        self.desktop.gateway = None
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
            if hasattr(self,"retrieval_check"):
                counts["retrievalCheck"] = self.retrieval_check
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
            if getattr(self.desktop, "gateway", None):
                for key in change:
                    try:
                        self.desktop.gateway.notify_task(key)
                    except (KeyError, TypeError, ValueError):
                        logger.warning("Task notification unavailable")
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

    def watch_turn(self, turn):
        if isinstance(turn, asyncio.Future) and not turn.done():
            if turn not in self._watched_turns:
                self._watched_turns.add(turn)
                turn.add_done_callback(self._turn_ended)
            return True
        return False

    def _turn_ended(self, turn):
        self._watched_turns.discard(turn)
        if not self.stopping:
            self.touch()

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
            if activity_requested(query):
                if addresses_other_actor(query, actor):
                    return None
                cutoff = through_cutoff(query)
                if cutoff is not None:
                    private = await asyncio.to_thread(exploration.read_history, self.journal.path, actor, cutoff)
                    private.pop("rotationThrough")
                    private = life_actions.history_for_model(private)
                    if private["recent"] or private.get("experience") or private.get("sharedLife"):
                        latest = private.get("experience", {}).get("latest")
                        if latest:
                            # Keep the latest receipt distinct from cumulative counts and prior topic revisions.
                            private["latestPeriod"] = {k: latest[0][k] for k in (
                                "job", "at", "outcome", "purpose", "status", "saved", "reflection", "toolEvents")}
                        data["privateActivity"] = private
            elif requested(query):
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
            result = await self.execute_authorized(owner, command)
        except WorkError as exc:
            result = dict(ok=False, error=str(exc))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            result = dict(ok=False, error="invalid_work_command")
        except Exception as exc:
            logger.error("Workspace command failed ({})", type(exc).__name__)
            result = dict(ok=False, error="workspace_operation_unconfirmed", unknownResult=True)
        await websocket.send_text(pack(dict(type="agent-work-result", request_id=rid, owner=owner, result=result)))

    async def execute_authorized(self, owner, command):
        """Run the same journal operation and scheduler effects after either transport authenticates."""
        expect(self.journal is not None and not self.failure, "workspace_unavailable")
        configs = self.configurations()
        baselines = {}
        if command.get("action") in {"profile", "restore"}:
            actor = command["actor"]
            expect(actor in configs, "agent_unavailable")
            baselines[actor] = self.persona(actor).content_digest
        catalog = ()
        action = command.get("action")
        if action in ("life","lifeSave") and command.get("actor") in configs:
            try:
                profile = configs[command["actor"]]
                current = life.state(self.journal, command["actor"])
                cfg = command.get("config") if action == "lifeSave" else current["config"] if current["enabled"] else {}
                if isinstance(cfg, dict) and life_budget.local_lab(cfg):
                    catalog = await life_budget.catalog(profile, only_local=True)
                else:
                    catalog = await life_budget.catalog(profile)
            except Exception:
                catalog = []
        result = self.journal.execute(command, set(configs), baselines, catalog=catalog)
        if action == "lifeExport" and not result.get("replay"):
            from .life_calendar import export
            actor = command["actor"]
            try:
                await asyncio.to_thread(export, life.state(self.journal,actor))
                result = dict(ok=True, actor=actor)
            except (ValueError,OSError):
                result = dict(ok=False, actor=actor, error="activity_space_unavailable")
            self.journal.settle(command["operation"],result)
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
            if command["action"] == "cancel" and not result.get("finishingRevision"):
                for (job, _), task in list(self.active.items()):
                    if job == command["job"]:
                        task.cancel()
            if command["action"] == "pauseAgent":
                self.desktop.paused = self.journal.paused()
            if "operation" in command and command["action"] != "receipt":
                self.touch(result.get("job"))
        return result

    def _stop(self, exc):
        if not self.failure:
            self.failure = type(exc).__name__
            logger.error("Workspace scheduler stopped ({})", self.failure)
        self.wake.set()

    async def _drive(self):
        try:
            while not self.failure and not self.stopping:
                self.wake.clear()
                gateway = getattr(self.desktop, "gateway", None)
                if gateway is not None and gateway.store.db.execute("SELECT 1 FROM erasures").fetchone():
                    from .web_archive import resume_links
                    resume_links(gateway)
                as_of = stamp()
                deadlines = []
                deadlines.append(self.pet_activity.resume(self, as_of))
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
                notify = perf_counter_ns()
                await self.publish()
                logger.trace("workspace publish us={} active={} playing={}",
                             (perf_counter_ns() - notify) // 1000, len(self.active), len(self.playing))
                delay = self.journal.wait_seconds(as_of, min(filter(None, deadlines), default=None))
                if gateway is not None and gateway.store.db.execute("SELECT 1 FROM erasures").fetchone():
                    delay = min(delay or 60,60)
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
            if job["mode"] == "explore" and not job["outcome"]:
                try:
                    self.pet_activity.completed(self.journal, steps, workspace=self)
                except Exception as exc:
                    logger.debug("Pet activity unavailable ({})", type(exc).__name__)
            self.touch(key)
            return
        session = life.owner(self.journal,job)
        local_author = False
        if session and pending[0]["state"] == "queued":
            phase = pending[0]["phase"]
            if not session["enabled"] and phase != "save":
                with self.journal.write():
                    self.journal._change("cancel",dict(job=key,operation="life_disabled"))
                    session.update(job=None,reason="disabled")
                    life.put(self.journal,session["actor"],session)
                return
            if session["paused"] and session["enabled"]:
                return
            if phase in ("choose","write"):
                locked = life.load(self.journal, "lock:" + key)
                local_author = life_budget.local_lab((locked or session)["config"])
                try:
                    life_budget.round_ready(self, session, as_of, local_author, (key, pending[0]["seq"]))
                except life_budget.Wait as wait:
                    if wait.reason == "paused":
                        return
                    if wait.reason in life.RESOURCE_WAITS:
                        # Preserve the original slot across release, restart and
                        # midnight. Do not rewrite receipts on unrelated touches.
                        if self.journal.wait_resource(pending[0], wait.reason):
                            self.changed.add(key)
                        return wait.due if wait.due > as_of else None
                    with self.journal.write():
                        if wait.due is None:
                            self.journal.block_life(key,wait.reason)
                        else:
                            life.defer(self.journal,session,wait.due,wait.reason)
                    return wait.due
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
            if job["mode"] == "explore" and step != pending[0]:
                continue
            if phase == "read":
                until = step["result"].get("deferUntil", 0)
                if until > as_of:
                    deferred = min(deferred, until) if deferred else until
                    continue
            if phase == "plan" and not job["topic"] and actor != job["actors"][0]:
                continue  # The lead chooses the common question first.
            if phase == "read" and job["mode"] != "explore" and (actor, "plan") not in done:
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
            tick = perf_counter_ns()
            claimed = self.journal.claim(key, step)
            logger.trace("workspace claim actor={} phase={} local_author={} due_lag_ms={} wake_lag_ms={} us={}",
                         actor, phase, local_author, max(0, as_of - job["due"]),
                         max(0, claimed["started"] - as_of), (perf_counter_ns() - tick) // 1000)
            index = (key, step["seq"])
            task = asyncio.create_task(self._run(job, claimed))
            self.active[index] = task
            if local_author:
                self.local_inference = index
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
        if self.local_inference == index:
            self.local_inference = None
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
        if job["mode"] != "explore" or step["phase"] not in PHASES:
            await self._execute_step(job, step)
            return
        actor = step["actor"]
        self.pet_activity.active(actor, PHASES[step["phase"]])
        cue = "idle"
        try:
            if await self._execute_step(job, step):
                cue = "failure"
        finally:
            self.pet_activity.end(actor)
            self.pet_activity.emit(actor, cue)

    async def _execute_step(self, job, step):
        actor, phase, key = step["actor"], step["phase"], step["job"]
        base, error, result = "", None, {}
        try:
            config = self.configurations().get(actor)
            expect(config and actor not in self.desktop.failures, "agent_unavailable")
            persona = self.persona(actor)
            base = persona.content_digest
            steps = self.journal.steps(key)
            if phase == "save":
                saving = asyncio.create_task(asyncio.to_thread(
                    exploration.save, actor, key, steps[0]["result"], steps[2]["result"], steps[1]["result"]))
                try:
                    result = await asyncio.shield(saving)
                except asyncio.CancelledError:
                    # Keep the sole writer lock until the irreversible filesystem operation settles.
                    await saving
                    raise
            elif phase == "read":
                plan = next(s for s in steps if s["phase"] in ("plan", "choose") and s["actor"] == actor)
                number = job["actors"].index(actor)
                topic = plan["result"]
                query = topic["publicQuery"] if job["mode"] == "explore" else topic["query"]
                result = await self.papers.search(query, job["source"], number,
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
                options = {}
                from .personal_turn import PersonalTurn
                context = next((c for uid, c in self.desktop.host.client_contexts.items()
                                if self.desktop.host.client_roles.get(uid) == "qt-primary"
                                and c.character_config.conf_uid == actor), None)
                lab = False
                if job["mode"] == "explore" and life.owner(self.journal, job):
                    options["life"] = life_budget.Session(self, step)
                    lab = life_budget.local_lab(options["life"].c)
                personal = PersonalTurn.for_step(self.journal, step, config, job["topic"], context, lab=lab)
                if personal:
                    if lab:
                        personal.pet_activity = self.pet_activity
                    options["personal"] = personal
                if job["mode"] == "explore":
                    decision = steps[0]["result"] if phase == "write" else {}
                    bibliography = decision.get("topicId") if decision.get("choice") == "continue" else None
                    activity = await asyncio.to_thread(exploration.read_history, self.journal.path, actor,
                                                       bibliography=bibliography)
                    rotation = activity.pop("rotationThrough")
                    if lab:
                        # Global traits and ordinary chat memories may include unrelated projects.
                        traits, handoff = {}, None
                        effective["selfVersion"] = 0  # No growth traits enter this model context.
                        activity["roleMemories"] = []
                        from . import peer_review
                        activity.update(peer_review.context(self.journal, actor, phase, names, topic=bibliography))
                    else:
                        activity["roleMemories"] = await asyncio.to_thread(exploration.role_memories, actor)
                    if phase == "write":
                        pick = steps[0]["result"]
                        activity["decision"] = {k: pick[k] for k in ("choice","topicId","title","reason","question")}
                        if pick["choice"] == "continue":
                            previous = next(t for t in activity["topics"] if t["topicId"] == pick["topicId"])
                            if previous.get("revision"):
                                activity["previousRevision"] = await asyncio.to_thread(exploration.read_revision, actor, previous)
                    if "life" in options:
                        activity.update(options["life"].data())
                        if phase == "choose":
                            activity.update(life_social.context(self.journal, actor, names))
                    options["activity"] = activity
                result = await compose(config, persona, job, effective, steps, traits, handoff, names, dialogue=dialogue,
                                       **options)
                if phase == "choose":
                    result["rotationThrough"] = rotation
                elif phase == "write" and job["mode"] == "explore" and activity.get("previousRevision"):
                    previous = self.journal.step(previous["revision"], 2)
                    if previous["actor"] == actor and previous["state"] == "done":
                        result["comparison"] = await asyncio.to_thread(
                            life_actions.compare, previous["result"]["text"], result["text"], decision.get("purpose"))
                        result["comparison"]["previous"] = previous["job"]
        except life_budget.Wait as wait:
            self.journal.wait_life(step, wait)
            return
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
        uncertain = phase in {"choose", "plan", "write", "synthesis"} and error in {"model_connection", "work_step_failed"}
        tick = perf_counter_ns()
        committed = self.journal.finish(step, result, base, error=error, unknown=uncertain)
        logger.trace("workspace finish actor={} phase={} elapsed_ms={} commit_us={} committed={}",
                     actor, phase, max(0, stamp() - step["started"]),
                     (perf_counter_ns() - tick) // 1000, committed)
        return bool(committed and error and job["mode"] == "explore"
                    and self.journal.step(key, step["seq"])["state"] in ("failed", "unknown"))
