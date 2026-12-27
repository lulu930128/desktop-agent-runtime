"""One reservation per actual author round. No model settings in actor data."""

import asyncio
from time import perf_counter_ns
from uuid import uuid4

import httpx
from loguru import logger

from . import life, life_time as clock
from .records import expect


class Wait(Exception):
    def __init__(self, reason, due):
        self.reason, self.due = reason, due


def totals(j, actor, c, now, reset=0):
    day = clock.local(c, now).date()
    start, end = clock.wall(c, day, "00:00"), clock.tomorrow(c, now)
    total = dict(tokens=0, activeMs=0, spent=0, spentMs=0, externalMs=0, unknown=0, date=str(day), recent=[])
    for row in j.db.execute(
        """SELECT digest,result FROM commands WHERE operation GLOB ?
                             AND stamp>=? ORDER BY stamp DESC""",
        ("life:use:" + actor + ":*", start),
    ):
        r = life.verified(row)
        duration = max(0, min(end, r.get("end", r["start"])) - max(start, r["start"]))
        total["externalMs" if r["phase"] == "read" else "activeMs"] += duration
        if r["phase"] != "read":
            total["spentMs"] += max(0, min(end, r.get("end", r["start"])) - max(start, reset, r["start"]))
        if start <= r["start"] < end and r.get("model"):
            if r.get("tokens") is None and not r.get("rejected"):
                total["unknown"] += 1
            elif r.get("tokens") is not None:
                total["tokens"] += r["tokens"]
                if r["start"] >= reset:
                    total["spent"] += r["tokens"]
            if len(total["recent"]) < 20:
                total["recent"].append(r)
    return total


def interval(j, step, now):
    if life.load(j, "lock:" + step["job"]):
        start = step["started"]
        prior = life.load(j, "elapsed:" + step["attempt"], {"end": start})
        if now > prior["end"]:
            row = dict(job=step["job"], phase=step["phase"], start=prior["end"], end=now)
            life.put(j, "use:" + step["actor"] + ":" + uuid4().hex, row)
            life.put(j, "elapsed:" + step["attempt"], {"end": now})


def limits(j, s, now):
    c = s["config"]
    if s.get("unknown"):
        raise Wait("unconfirmed_usage", None)
    if not s["enabled"] or s["paused"] or s["actor"] in j.paused():
        raise Wait("paused", now)
    if (due := clock.opening(c, now)) > now:
        raise Wait("window", due)
    used = totals(j, s["actor"], c, now, s.get("reset", 0))
    reason = exhausted(c, used)
    if reason:
        raise Wait(reason, clock.opening(c, clock.tomorrow(c, now)))


def exhausted(c, used):
    if c["limitTokens"] and used["spent"] >= c["tokens"]:
        return "tokens"
    if c["limitTime"] and used["spentMs"] >= c["minutes"] * 60000:
        return "time"
    return None


def local_lab(config):
    model = config.get("model")
    return isinstance(model, str) and model.startswith("ollama:")


async def catalog(profile, *, only_local=False, target=None):
    """List selectable settings or revalidate the exact model of a locked round."""
    from . import turn_models, local_choices
    from ..agent.stateless_llm.reasoning import capability
    from ..agent.stateless_llm_factory import LLMFactory
    from .author import close_model

    role = profile.character_config
    agent = role.agent_config
    provider = agent.agent_settings.basic_memory_agent.llm_provider
    spec, configured, _ = await asyncio.to_thread(turn_models.launcher, role.conf_uid)
    fixed = getattr(spec, "model", None)
    items = []
    if not (only_local or profile.local_only or getattr(spec, "local_only", False)) and provider == "openai_llm":
        options = agent.llm_configs.openai_llm.model_dump()
        endpoint = options.get("base_url")
        if str(endpoint).rstrip("/") == "https://api.openai.com/v1":
            llm = LLMFactory.create_llm(provider, **options)
            try:
                account, stale = await turn_models.account_models(llm)
            finally:
                await close_model(llm)
            for name in configured:
                if (fixed and fixed != name) or (target is not None and name != target):
                    continue
                cap = capability(provider, name, endpoint)
                reason = (
                    "account_unavailable"
                    if stale
                    else "not_authorized"
                    if name not in (account or ())
                    else "unknown_capability"
                    if cap.status == "unknown"
                    else ""
                )
                items.append(
                    dict(
                        id=name,
                        name=name,
                        provider="openai",
                        levels=list(cap.levels),
                        selectable=not reason,
                        reason=reason,
                    )
                )
    # A cloud job must not wait behind a peer's Ollama /tags and /show calls.
    # Settings still ask for the complete catalog by omitting target.
    if target is not None and not local_lab({"model": target}):
        return items
    if not fixed or profile.local_only or getattr(spec, "local_only", False) or fixed in local_choices.CONTEXT:
        try:
            local = await local_choices.discover(target=target) if target else await local_choices.discover()
        except Exception:
            if target:
                raise
            local = []
        items.extend(m for m in local if not fixed or m["name"] == fixed)
    return items


def foreground_busy(desktop, actor, *, local=False):
    return bool(_foreground_turn(desktop, actor, local))


def _foreground_turn(desktop, actor, local):
    """Observe actual turns, including a peer using the same local provider."""
    gateway = getattr(desktop, "gateway", None)
    host = desktop.host
    for peer, active in getattr(gateway, "active", {}).items():
        if isinstance(active, tuple) and len(active) >= 2:
            task, receipt = active[:2]
            if peer == actor or (local and local_lab(receipt.get("settings", {}))):
                return task if isinstance(task, asyncio.Future) else True
        elif peer == actor:
            return True
    if actor in getattr(gateway, "refreshing", ()):
        return True
    groups = getattr(host, "chat_group_manager", None)
    tasks = getattr(host, "current_conversation_tasks", {})
    for ids in desktop.channels.values():
        for peer, uid in ids.items():
            if peer != actor:
                if not local:
                    continue
                context = getattr(host, "client_contexts", {}).get(uid)
                if not getattr(getattr(context, "config", None), "local_only", False):
                    continue
            group = groups.get_client_group(uid) if groups else None
            task = tasks.get(group.group_id if group else uid)
            if task and not task.done():
                return task
    return False


def round_ready(workspace, session, now, local, position):
    """Same gate at dispatch and immediately before reserving usage."""
    limits(workspace.journal, session, now)
    turn = _foreground_turn(workspace.desktop, session["actor"], local)
    if turn:
        # A refresh or transport without a Future still needs a safety wake.
        watch = getattr(workspace, "watch_turn", None)
        raise Wait("chat", now if watch and watch(turn) else now + 3000)
    if local and workspace.local_inference not in (None, position):
        # _retire always wakes the scheduler, including on cancellation.
        raise Wait("local_inference", now)


class Session:
    def __init__(self, workspace, step):
        self.workspace, self.step = workspace, step
        self.j = workspace.journal
        self.actor, self.key = step["actor"], step["job"]
        self.lock = life.load(self.j, "lock:" + self.key)
        self.c = self.lock["config"]
        self.checkpoint = "round:" + self.key + ":" + str(step["seq"])

    def data(self):
        from .store import stamp

        s = life.state(self.j, self.actor)
        c = s["config"]
        return dict(
            localTime=clock.local(c, stamp()).isoformat(),
            window="all day" if c["allDay"] else [c["start"], c["end"]],
            plans=[dict(p, localAt=clock.local(c, p["at"]).isoformat())
                   for p in s["plans"].values() if not p["cancelled"]][-50:],
        )

    async def resolve(self, profile):
        from .store import stamp

        start = stamp()
        tick = perf_counter_ns()
        try:
            return await self._resolve(profile)
        finally:
            # Preserve preceding tool work, but never bill catalog/probe latency
            # as active author time, including an unsuccessful availability check.
            end = stamp()
            if end > start:
                with self.j.write():
                    interval(self.j, self.step, start)
                    life.put(self.j, "elapsed:" + self.step["attempt"], {"end": end})
            logger.trace("life probe actor={} local={} us={}", self.actor,
                         local_lab(self.c), (perf_counter_ns() - tick) // 1000)

    async def _resolve(self, profile):
        from . import local_choices
        from .store import stamp

        def unavailable(reason):
            return Wait(reason, clock.base(life.state(self.j, self.actor)["config"], stamp()))

        local = local_lab(self.c)
        try:
            rows = await catalog(profile, only_local=local, target=self.c["model"])
        except httpx.TransportError:
            raise unavailable("model_connection_unavailable") from None
        except (httpx.HTTPStatusError, KeyError, TypeError, ValueError):
            raise unavailable("model_catalog_unavailable") from None
        except Exception:
            raise unavailable("model_unavailable") from None
        item = next((m for m in rows if m["id"] == self.c["model"]), None)
        if not item or (local and (item["provider"] != "ollama" or local_choices.identity(item["name"]) != item["id"])):
            raise unavailable("model_unavailable")
        if not item["selectable"] or (self.c["thinking"] != "default" and self.c["thinking"] not in item["levels"]):
            raise unavailable("model_capability_unavailable" if local else "model_unavailable")
        if hasattr(self, "item") and (item["name"], item["provider"]) != (
            self.item["name"],
            self.item["provider"],
        ):
            raise unavailable("model_unavailable")
        self.item = item
        if item["provider"] == "ollama":
            return (
                "ollama_llm",
                dict(
                    model=item["name"],
                    base_url=local_choices.ORIGIN + "/v1",
                    unload_at_exit=False,
                    work_num_ctx=16384 if item["name"] == local_choices.PREFERRED else item.get("workContext", item.get("contextDefault")),
                ),
                True,
            )
        expect(not profile.local_only and item["provider"] == "openai", "model_unavailable")
        options = profile.character_config.agent_config.llm_configs.openai_llm.model_dump()
        return "openai_llm", dict(options, model=item["name"]), False

    def before(self):
        from .store import stamp

        j, actor, now = self.j, self.actor, stamp()
        with j.write():
            interval(j, self.step, now)
        with j.write():
            s = life.state(j, actor)
            live = j.step(self.key, self.step["seq"])
            expect(
                live["attempt"] == self.step["attempt"]
                and live["state"] == "running"
                and self.key == s["job"],
                "step_claim_conflict",
            )
            if j.job(self.key)["state"] == "paused":
                raise Wait("paused", now)
            round_ready(self.workspace, s, now, local_lab(self.c), (self.key, self.step["seq"]))
            profile = self.workspace.configurations()[actor]
            expect(not profile.local_only or self.item["provider"] == "ollama", "model_unavailable")
            rid = uuid4().hex
            s["unknown"] = rid
            life.put(j, actor, s)
            self.request = dict(
                id=rid,
                job=self.key,
                phase=self.step["phase"],
                version=self.lock["version"],
                model=self.c["model"],
                start=now,
            )
            life.put(j, "use:" + actor + ":" + rid, self.request)

    def after(self, usage, turn, rejected=False):
        from .store import stamp

        j, r = self.j, self.request
        with j.write():
            now = stamp()
            s = life.state(j, self.actor)
            values = [(usage or {}).get(k) for k in ("input_tokens", "output_tokens")]
            if all(type(n) is int and n >= 0 for n in values):
                r.update(tokens=sum(values), usage=usage)
            if rejected:
                r.update(rejected=True)
            if s.get("unknown") == r["id"] and ("tokens" in r or rejected):
                s.pop("unknown")
                if not rejected:
                    s.pop("probeFailures", None)
                life.put(j, self.actor, s)
            if turn.requests:
                row = turn.requests[-1]
                r.update(meter=row.get("meter_id"), reported=row.get("reported_model"))
                if local_lab(self.c):
                    fields = ("status", "ollama_error", "http_status", "load_ns", "prompt_eval_ns",
                              "eval_ns", "requested_context", "context_length", "size", "size_vram")
                    r.update({k: row[k] for k in fields if k in row})
                    if r.get("eval_ns") and type(row.get("output_tokens")) is int:
                        r["tokensPerSecond"] = round(row["output_tokens"] * 1e9 / r["eval_ns"], 2)
            r["end"] = now
            life.put(j, "use:" + self.actor + ":" + r["id"], r)
            # The model interval is already accounted. Charge only other step time here.
            interval(j, self.step, r["start"])
            life.put(j, "elapsed:" + self.step["attempt"], {"end": now})

    def save(self, **data):
        with self.j.write():
            life.put(self.j, self.checkpoint, dict(data, localLab=local_lab(self.c)))

    def read(self):
        data = life.load(self.j, self.checkpoint, {})
        if data and data.get("localLab", False) != local_lab(self.c):
            raise Wait("model_unavailable", None)
        return data
