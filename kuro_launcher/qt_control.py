"""Typed local commands on the existing Qt owner and its worker pool."""
import json
import math
import os
import re
import time

import win32pipe
import win32ts

from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalServer

from .config import pet_enabled, set_pet_enabled
from .desktop_ipc import ACTIONS, LIMIT, PIPE, SESSION, SETTINGS, Refused, frame, record_exit
from .qt_web_release import loaded_pin
from .mail_environment import mail_enabled
from .runtime_revision import adoption, hot_settings, inventory
from .utils import get_listening_pid_windows, listener_snapshot, port_is_open, http_get_json


def calendar_status(calendar):
    # Only Core's public diagnostics. Never forward the calendar list or account.
    result = {k: calendar[k] for k in ("status", "clientConfigured", "clientSource", "stale", "syncing",
                                       "credentialPresent", "authorization", "lastSync", "role", "coverage")
              if k in calendar}
    detail = calendar.get("authorizationFailure")
    if isinstance(detail, dict):
        result["authorizationFailure"] = {k: detail.get(k) for k in
                                          ("stage", "httpStatus", "reason", "summary")}
    return result


def live(proc):
    return proc.pid if proc is not None and proc.poll() is None else None


def bridge_status(cfg, owned):
    listener = get_listening_pid_windows(cfg.bridge_port, cfg.bridge_host)
    ownership = "owned" if owned and listener == owned else "unowned"
    valid = False
    revision = None
    if listener and (not owned or listener == owned):
        try:
            schema = http_get_json(cfg.bridge_url.rstrip("/") + "/openapi.json", timeout=1)
            paths = schema["paths"]
            revision = (schema.get("info") or {}).get("x-kuro-revision")
            valid = all("post" in paths[path] for path in ("/translate", "/translate_debug", "/render_spoken"))
        except Exception:
            pass
    report = dict(pid=listener, ownership=ownership if listener else "unknown", contract=valid)
    if ownership == "owned" and valid and isinstance(revision, str) and re.fullmatch("[0-9a-f]{16}", revision):
        report["revision"] = revision
    return report


@listener_snapshot()
def observe(c):
    life, cfg = c.lifecycle, c.cfg
    result = dict(desired=dict(running=life.desired_running and not life.closing,
                               pet=pet_enabled(SETTINGS)),
                  phase=life.phase, restartRequired=life.revision != life.disk_revision,
                  voice=life.voice.get("state", "unknown"), inference="unknown", playback="unknown")
    result["health"] = life.snapshot()["units"]
    result["handshakes"] = []
    if not life.lock.acquire(blocking=False):
        return dict(result, state="starting" if life.phase == "starting" else "unknown",
                    reason="lifecycle_busy")
    try:
        pids = owned_pids(c)
    finally:
        life.lock.release()
    # Never hold the lifecycle lock over network probes. A status poll must not
    # make an unrelated UI start coalesce with a read. Discard a racing sample.
    checks = {}
    checks["llm"] = bool(pids["llm"] and get_listening_pid_windows(cfg.llm_port, cfg.llm_host) == pids["llm"])
    llm, core, shell = {}, {}, {}
    if checks["llm"]:
        try:
            report = http_get_json(c.llm_launcher_endpoint("/launcher/status"), timeout=1)
            if report.get("ok") and report.get("backend_pid") == pids["llm"]:
                llm = report
                result["handshakes"] = [row["agent_id"] for row in report.get("agents", ())
                                        if row.get("status") == "ready" and row.get("client_uid")]
        except Exception:
            pass  # A timeout is unknown. Never infer the child revision from this process.
    checks["llm"] = bool(llm and llm.get("default_conf_uid") and isinstance(llm.get("agents"), list))
    if mail_enabled(cfg):
        checks["mail"] = bool(pids["mail"] and c.mail_poller_runtime.boot_revision(pids["mail"])
                              and result["health"].get("mail", {}).get("cadence") != "overdue")
    result["bridge"] = bridge_status(cfg, pids["bridge"])
    checks["bridge"] = result["bridge"]["contract"] or "bridge" in life.suppressed
    if cfg.core_enabled:
        try:
            ready=c.core_runtime.ready()
            checks["core"] = True
            if isinstance(ready,dict) and ready.get("instanceId"):
                core = ready
                result["coreIdentity"]={"instanceId":ready["instanceId"],"schema":ready["capabilities"]["schedule"]["schema"]}
        except Exception:
            checks["core"] = False
        if checks["core"]:
            # Optional integration readiness must not gate local scheduling.
            try:
                calendar = c.core_runtime.request("/v1/schedule/calendar")["calendar"]
                result["calendar"] = calendar_status(calendar)
            except Exception:
                result["calendar"] = {"status": "unavailable"}
            # Only expose snapshot identity and coverage. Never forward items,
            # account identifiers or credentials to the CLI.
            try:
                agenda = c.core_runtime.request("/v1/schedule/agenda")
                result["agenda"] = {k: agenda[k] for k in
                                    ("contract", "schema", "instanceId", "version", "asOf", "coverage")}
            except Exception:
                result["agenda"] = {"status": "unavailable"}
    pet = "stopped"
    if pids["pet"] or port_is_open(cfg.pet_control_host, cfg.pet_control_port, .2):
        try:
            status = c._read_pet_shell_status()
            if pids["pet"]:
                shell = status
            renderer = status.get("renderer") or {}
            from .runtime_health import presentations
            result["presentations"] = presentations(getattr(c, "desktop_agents", {}), status, llm)
            good = (all(item["ready"] for item in result["presentations"].values())
                    if result["presentations"] else renderer.get("available") is True and renderer.get("wsConnected") is True)
            pet = "ready" if pids["pet"] and good else "degraded"
        except Exception:
            pet = "unknown"
    agents = getattr(c, "desktop_agents", {})
    headless = bool(agents) and all(spec.headless for spec in agents.values())
    checks["pet"] = pet == ("ready" if result["desired"]["pet"] and not headless else "stopped")
    disabled = set()
    if not cfg.core_enabled:
        disabled.add("core")
    if not mail_enabled(cfg):
        disabled.add("mail")
    if (not result["desired"]["pet"] or headless) and not shell:
        disabled.update(("pet", "presentation"))
    disk = inventory(cfg.root)
    version = adoption(life.boot_inputs, disk, llm=llm, core=core, pet=shell, bridge=result["bridge"],
                       mail=c.mail_poller_runtime.boot_revision(pids["mail"]) if pids["mail"] else None,
                       disabled=disabled)
    version["nextRead"] = hot_settings(cfg.root)
    result["adoption"] = version
    result["capacity"] = getattr(c, "capacity_status", {"state":"pending"})
    from .procs import capture_failures
    result["logLifecycle"] = dict(getattr(c, "log_status", {"state":"pending"}),
                                  captureFailures=capture_failures())
    result["restartRequired"] = version["state"] == "pending" or None in disk.values()
    if not life.lock.acquire(blocking=False):
        return dict(result, reason="lifecycle_busy")
    try:
        if pids != owned_pids(c) or result["phase"] != life.phase or result["desired"]["pet"] != pet_enabled(SETTINGS):
            return dict(result, reason="observation_changed")
        return dict(result, pids=pids, checks=checks, pet=pet)
    finally:
        life.lock.release()


def owned_pids(c):
    pids = {name: live(proc.popen if proc else None) for name, proc in
            (("llm", c.proc_llm), ("bridge", c.proc_bridge), ("core", c.core_runtime.proc),
             ("tts", c.proc_tts))}
    pids.update(pet=live(c.proc_pet_electron), mail=live(c.mail_poller_runtime.proc))
    return pids


def classify(snapshot, profile_connected, starting, closing):
    if closing:
        return "degraded", "owner_stopping"
    if starting or snapshot["phase"] == "starting":
        return "starting", "profile_starting"
    if snapshot["phase"] == "failed":
        return "failed", "profile_failed"
    if "checks" not in snapshot:
        return "unknown", snapshot["reason"]
    snapshot["checks"]["profile"] = profile_connected and snapshot["phase"] == "ready"
    missing = [k for k, ok in snapshot["checks"].items() if not ok]
    if missing:
        return "degraded", "unverified_" + "_".join(missing)
    return "ready", "verified"


def desktop_status(port, controller=None):
    """Owner-local diagnostics. No messages, filenames, prompts or tool arguments."""
    status = port.agents.status()
    keys = ("id", "ready", "active", "state", "paused", "unread", "working",
            "visible", "presentation", "petState", "headless", "model", "project", "local",
            "connected", "handshake", "rendererReady", "petConnected", "modelReady")
    actors = [{key: item.get(key) for key in keys} for item in status["agents"]]
    today = getattr(port, "today_status", None)
    pin = loaded_pin(controller)
    return dict(bundle=pin.fingerprint if pin else None,
                bundleBoot=controller.lifecycle.boot_id if pin else None,
                bundleManifest=pin.manifest_sha256 if pin else None,
                agents=actors, count=len(actors),
                today=today if isinstance(today, dict) else None,
                ready=sum(bool(item["ready"]) for item in actors), workUnread=status["workUnread"],
                workRequests=len(port.agents.pending), mutationPending=bool(port.broker.mutation_pending),
                uncertain=bool(port.broker.uncertain))


def status_frame(payload):
    try:
        return frame(payload)
    except Refused:
        # The existing local IPC has a byte limit. Preserve the owner and
        # aggregate response even if an expanded roster exceeds one frame.
        slim = dict(payload)
        capacity = slim.get("capacity", {})
        trend = capacity.get("trend", {})
        if trend.get("owners"):
            brief = dict(trend, detailsOmitted=True)
            del brief["owners"]
            slim["capacity"] = dict(capacity, trend=brief)
            try:
                return frame(slim)
            except Refused:
                pass
        for section, key in (("desktop", "today"), ("desktop", "agents"), ("adoption", "sessions")):
            if slim.get(section, {}).get(key):
                slim[section] = dict(slim[section], detailsOmitted=True)
                del slim[section][key]
                try:
                    return frame(slim)
                except Refused:
                    continue
        raise


class DesktopControl:
    def __init__(self, window):
        self.w = window
        self.c = window.controller
        self.worker = window.work_web_candidate.owner_port.run_worker
        self.stopping = self.closed = False
        self.last = None
        self.server = QLocalServer(window)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self.accept)
        if not self.server.listen(PIPE):
            raise RuntimeError("desktop_control_unavailable")

    def accept(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            try:
                peer = win32pipe.GetNamedPipeClientProcessId(int(sock.socketDescriptor()))
                if win32ts.ProcessIdToSessionId(peer) != SESSION:
                    raise ValueError
            except Exception:
                sock.abort()
                sock.deleteLater()
                continue
            sock.setReadBufferSize(LIMIT + 1)
            sock.disconnected.connect(sock.deleteLater)
            timer = QTimer(sock)
            timer.setSingleShot(True)
            timer.timeout.connect(sock.abort)
            timer.start(5000)
            sock.readyRead.connect(lambda s=sock, t=timer: self.read(s, t))
            self.read(sock, timer)

    def read(self, sock, timer):
        if not timer.isActive():
            return
        if sock.bytesAvailable() > LIMIT:
            sock.abort()
            return
        if not sock.canReadLine():
            return
        timer.stop()
        try:
            req = json.loads(bytes(sock.readLine()))
            if (set(req) != {"v", "action", "id", "deadline"} or req["v"] != 1
                    or req["action"] not in ACTIONS or not re.fullmatch("[0-9a-f]{32}", req["id"])
                    or not math.isfinite(req["deadline"]) or time.monotonic() >= req["deadline"]):
                raise ValueError
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            sock.abort()
            return

        def reply(result):
            payload = dict(result, v=1, id=req["id"], pid=os.getpid(), session=SESSION,
                           boot=self.c.lifecycle.boot_id, revision=self.c.lifecycle.revision,
                           hwnd=int(self.w.winId()), visible=self.w.isVisible() and not self.w.isMinimized(),
                           last=self.last)
            try:
                sock.write(status_frame(payload))
                sock.flush()
                QTimer.singleShot(5000, sock, sock.abort)
            except RuntimeError:
                pass  # A disconnected client cannot cancel an accepted stop.

        action = req["action"]
        if action == "status":
            self.worker(lambda: observe(self.c), lambda value: self.report(value, reply))
            return
        if self.stopping or (self.c.lifecycle.closing and action != "stop"):
            reply(dict(error="owner_stopping"))
            return
        self.last = dict(id=req["id"], action=action, result="accepted")

        def done(result):
            if self.last["id"] == req["id"]:
                self.last["result"] = result.get("error", "scheduled" if result.get("scheduled") else "applied")
            reply(result)

        if action == "stop":
            self.stop(done, sock)
        elif action in ("show", "hide"):
            (self.w.reveal if action == "show" else self.w.hide)()
            done({})
        elif action == "start":
            self.ensure_profile()
            done({"scheduled": True})
        else:
            self.worker(lambda: self.change_pet(action == "pet-start", req["deadline"]), done)

    def ensure_profile(self):
        life = self.c.lifecycle
        self.w._remote_started = True
        if "start-profile" in self.w._lifecycle_tasks or life.phase == "starting":
            return
        self.w.chat_auto_connect_paused = False
        self.w._run_task("start-profile", self.c.ensure_profile_running)

    def change_pet(self, enabled, deadline):
        c = self.c
        with c.lifecycle.lock:
            if c.lifecycle.closing or time.monotonic() >= deadline:
                return dict(error="expired_or_stopping")
            set_pet_enabled(SETTINGS, enabled)
            if enabled:
                if not live(c.proc_pet_electron):
                    c.start_preferred_pet()
            else:
                c.stop_pet_electron()
        return {}

    def report(self, value, reply):
        if "phase" not in value:
            reply(dict(error="observation_failed"))
            return
        port = getattr(getattr(self.w, "work_web_candidate", None), "owner_port", None)
        chat = getattr(getattr(port, "adapter", None), "chat", self.w.chat_client)
        character = self.c.selected_character()
        project = self.c.selected_project()
        value["chat"] = dict(connected=bool(chat.connected), handshake=bool(chat.history_ready),
                             characterMatch=bool(character and chat.conf_uid == character.conf_uid),
                             projectMatch=bool(project and chat.active_project_id == project.project_id))
        if getattr(port, "agents", None):
            value["desktop"] = dict(desktop_status(port, self.c), taskbar=bool(getattr(self.w, "taskbar_panel", False)))
            sessions = value.pop("handshakes", None)
            if sessions is not None:
                for item in value["desktop"]["agents"]:
                    item["handshake"] = item["handshake"] and item["id"] in sessions
                    item["ready"] = item["ready"] and item["handshake"]
                value["desktop"]["ready"] = sum(bool(a["ready"]) for a in value["desktop"]["agents"])
            if "checks" in value:
                value["checks"]["agents"] = value["desktop"]["ready"] == value["desktop"]["count"]
            for item in value["desktop"]["agents"]:
                sample = value.get("presentations", {}).get(item["id"])
                if sample:
                    item.update({k:v for k,v in sample.items() if k != "ready"})
            value.pop("presentations", None)
        connected = all(value["chat"].values())
        state, reason = classify(value, connected, "start-profile" in self.w._lifecycle_tasks,
                                 self.c.lifecycle.closing)
        reply(dict(value, state=state, reason=reason))

    def stop(self, done, sock=None):
        if self.stopping:
            done(dict(error="stop_pending"))
            return
        self.stopping = self.c.lifecycle.closing = True
        self.c.lifecycle.desired_running = False
        delivery = getattr(self.w, "schedule_delivery", None)
        if delivery is not None:
            delivery.begin_stop()

        def close():
            if delivery is not None and delivery.drain() is False:
                return dict(error="delivery_pending")
            with self.c.lifecycle.lock:
                tracked = record_exit(self.c, (self.last or {}).get("id"))
                self.c.close()
            return dict(cleaned=True, tracked=tracked)

        def finish(result):
            if result.get("error") == "delivery_pending":
                # Keep the shutdown fence and original caller while the single
                # in-flight receipt settles. Never initiate another claim.
                QTimer.singleShot(100, self.w, lambda: self.worker(close, finish))
                return
            if not result.get("cleaned"):
                self.stopping = False
                self.c.log("Desktop cleanup failed. Retained owned handles for retry.")
                done(dict(error="cleanup_failed"))
                return
            self.closed = True
            done(result)
            # Let the caller consume the cleanup receipt before destroying the pipe.
            # A lost caller must not strand a cleaned owner.
            try:
                if sock is not None and sock.isOpen():
                    sock.disconnected.connect(self.w.quit_application)
                    QTimer.singleShot(5000, self.w, self.w.quit_application)
                    return
            except RuntimeError:
                pass
            self.w.quit_application()

        self.worker(close, finish)
