"""Readiness and scoped repair for children held by this launcher."""
from .config import pet_enabled
from .mail_environment import mail_enabled
from .utils import get_listening_pid_windows, listener_snapshot, http_get_json, port_is_open

LOCAL = {"127.0.0.1", "localhost", "::1"}


def presentations(agents, shell, report):
    rows = {r["agentId"]: r for r in shell.get("agents", []) if r.get("agentId")}
    initialized = report.get("initialized_presentations", ())
    result = {}
    for actor, spec in agents.items():
        if spec.headless:
            continue
        pet = rows.get(actor, {})
        renderer = pet.get("renderer") or {}
        capability = pet.get("capability") or {}
        state = capability.get("state", "unavailable")
        result[actor] = row = dict(rendererReady=renderer.get("available") is True,
                                   modelReady=capability.get("modelReady") is True,
                                   petConnected=renderer.get("wsConnected") is True,
                                   petHandshake=actor in initialized, petState=state,
                                   visible=pet.get("visible"))
        row["ready"] = bool(row["rendererReady"] and row["modelReady"] and row["petConnected"]
                            and row["petHandshake"] and state in ("ready", "hidden"))
    return result


def child(c, name):
    if name == "mail":
        return c.mail_poller_runtime.proc
    if name == "pet":
        return c.proc_pet_electron
    proc = c.core_runtime.proc if name == "core" else getattr(c, "proc_" + ("llm" if name == "conversation" else name))
    return proc.popen if proc else None


def listener(endpoint):
    if not endpoint:
        return None
    host, port = endpoint
    pid = get_listening_pid_windows(port, host)
    if pid:
        return pid
    # A live listener with no verifiable PID cannot be acquired or killed.
    return -1 if port_is_open(host, port, .2) else None


def probe(c, name, endpoint, proc):
    if endpoint and endpoint[0] not in LOCAL:
        return "external", {}
    pid = listener(endpoint)
    alive = proc is not None and proc.poll() is None
    if pid and (not alive or pid != proc.pid):
        return "external", {}
    if not alive:
        return "exited", {}
    if endpoint and not pid:
        return "unhealthy", {}
    if name == "core":
        return "ready", c.core_runtime.ready()
    if name == "mail":
        boot = c.mail_poller_runtime.boot_revision(proc.pid)
        cadence = c.mail_poller_runtime.cadence() if boot else "unknown"
        return ("ready" if boot and cadence != "overdue" else "unhealthy"), dict(cadence=cadence)
    if name == "bridge":
        from .qt_control import bridge_status
        info = bridge_status(c.cfg, proc.pid)
        return ("ready" if info["contract"] else "unhealthy"), info
    if name == "pet":
        return "ready", c._read_pet_shell_status()
    info = http_get_json(c.llm_launcher_endpoint("/launcher/status"), timeout=1.5)
    if info.get("backend_pid") not in (None, proc.pid):
        return "external", {}
    if not (info.get("ok") is True and info.get("backend_pid") == proc.pid
            and isinstance(info.get("agents"), list) and info.get("default_conf_uid")):
        return "unhealthy", info
    uid = c.lifecycle.activity.get("uid")
    roles = info.get("client_roles", {})
    if uid and roles.get(uid) == "qt-primary" and any(
            row.get("client_uid") == uid and row.get("status") == "ready" for row in info["agents"]):
        return "ready", info
    return ("occupied" if info.get("controllable_client_uids") else "awaiting_handshake"), info


def busy(c, report):
    return bool(c.lifecycle.activity.get("busy") or report.get("switches_in_flight")
                or (report.get("agent_work") or {}).get("working")
                or any(r.get("busy") for r in report.get("agents", ())))


def repair(c, name, endpoint, proc):
    # Only use held handles. Never resolve a listener PID into a kill target.
    if child(c, name) is not proc:
        return
    if proc and proc.poll() is None and c.lifecycle.activity.get("busy"):
        return
    if name == "conversation":
        if c.proc_llm:
            c.proc_llm.stop()
            c.proc_llm = None
    elif name == "bridge":
        c._stop_bridge_impl()
    elif name == "pet":
        c.stop_pet_electron(silent=True)
    else:
        owner = c.core_runtime if name == "core" else c.mail_poller_runtime
        owner.stop()
    if c.lifecycle.closing or not c.lifecycle.desired_running or listener(endpoint):
        return
    if name == "conversation":
        from .services import start_llm
        # Restart the saved runtime profile. Do not switch role, regenerate
        # settings, choose a history, or cycle any other child.
        c.proc_llm = start_llm(c.cfg, c.log, logs_root=c.cfg.logs_dir, run_id=c.current_run_id,
                               core_environment=c.core_runtime.child_environment())
    elif name == "bridge":
        c._ensure_bridge_on_start()
    elif name == "pet":
        c.start_preferred_pet()
    else:
        owner.start()


def reconcile(c):
    """Called with the lifecycle lock. Qt owns the activity snapshot."""
    life, cfg = c.lifecycle, c.cfg
    if life.phase == "starting" or life.closing or not life.desired_running:
        return
    revision_pending = life.snapshot()["restartRequired"]
    if not getattr(c, "current_run_id", None) and not getattr(c, "proc_llm", None):
        # A failed initial startup has no adopted profile to resume.
        if (not revision_pending and not busy(c, {}) and cfg.llm_host in LOCAL
                and not life.activity.get("paused") and not life.activity.get("occupied")
                and "bridge" not in life.suppressed
                and life.verify_recovery() and not listener((cfg.llm_host, cfg.llm_port))):
            try:
                c.start_profile(_automatic=True)
            except Exception:
                pass  # lifecycle.start records the cause and retry deadline
        return
    agents = getattr(c, "desktop_agents", {})
    pet_wanted = pet_enabled(cfg.root / "kuro_launcher.settings.yaml") and (
        not agents or any(not s.headless for s in agents.values()))
    endpoints = dict(conversation=(cfg.llm_host, cfg.llm_port), core=("127.0.0.1", cfg.core_port),
                     mail=None, bridge=(cfg.bridge_host, cfg.bridge_port),
                     pet=(cfg.pet_control_host, cfg.pet_control_port))
    enabled = dict(core=cfg.core_enabled, mail=mail_enabled(cfg), pet=pet_wanted)
    report = {}
    sample = {}
    for name, endpoint in endpoints.items():
        if life.closing or not life.desired_running:
            break
        if not enabled.get(name, True) or name in life.suppressed:
            life.sample(name, "disabled")
            continue
        proc = child(c, name)
        try:
            with listener_snapshot(sample):
                state, info = probe(c, name, endpoint, proc)
        except Exception:
            state, info = "unhealthy", {}
        if state == "external" and proc is None:
            life.external.add(name)
        elif proc is not None:
            life.external.discard(name)
        elif name in life.external:
            state = "external"
        if name == "conversation":
            report = info
            if (life.activity.get("occupied") and state != "exited") or life.activity.get("paused"):
                state = "occupied" if life.activity.get("occupied") else "paused"
            if state == "ready" and life.phase == "failed":
                life.record("ready")
        due = life.sample(name, state)
        if name == "mail":
            life.units[name]["cadence"] = info.get("cadence", "unknown")
        # A dead child cannot finish the old task. Its stale busy/uncertain
        # snapshot must not prevent starting a fresh owner with no redispatch.
        if revision_pending or (state != "exited" and busy(c, report)):
            continue
        if name == "pet" and state == "ready":
            repair_renderers(c, proc, endpoint, info, report)
        if not due:
            continue
        if state != "exited" and name == "core" and getattr(getattr(c, "schedule_delivery", None), "busy", False):
            continue
        if proc is not child(c, name):
            continue
        if name == "conversation" and state == "unhealthy" and report.get("controllable_client_uids"):
            if life.activity.get("uid") not in report["controllable_client_uids"]:
                continue
        if not life.verify_recovery():
            return
        if name in life.suppressed or (state != "exited" and busy(c, report)):
            continue
        pid = listener(endpoint)
        if pid and (state == "exited" or not proc or pid != proc.pid):
            continue
        life.recover(name, lambda: repair(c, name, endpoint, proc))
        sample.clear()


def repair_renderers(c, proc, endpoint, shell, report):
    life = c.lifecycle
    rows = {r["agentId"]: r for r in shell.get("agents", []) if r.get("agentId")}
    for actor, info in presentations(c.desktop_agents, shell, report).items():
        row = rows.get(actor)
        state = "ready" if info["ready"] else "unhealthy"
        if not row or not row.get("presentationInstance"):
            state = "unavailable"
        elif info["petState"] == "loading" or life.units["conversation"]["state"] != "ready":
            state = "waiting"
        if not life.sample("pet/" + actor, state):
            continue
        if not life.verify_recovery() or "pet" in life.suppressed or busy(c, report):
            return
        if child(c, "pet") is not proc or proc.poll() is not None or listener(endpoint) != proc.pid:
            return
        life.recover("pet/" + actor, lambda: c.run_pet_command("reload-frontend", dict(
            agentId=actor, expectedPresentation=row["presentationInstance"], expectedInstanceId=shell["instanceId"])))
