"""Kuro desktop client. Only the formal Qt process owns services."""
import argparse
import json
import math
import os
import subprocess
import sys
import time
import uuid

import pywintypes
import win32pipe

from .config import load_config, pet_enabled, set_pet_enabled
from .utils import port_is_open
from .desktop_ipc import (PIPE, ROOT, SESSION, SETTINGS, PYTHON, EXIT_RECORD, Refused, inventory, tree, pending_exit, check_desktop, exchange,
                          exclusive, instance_present, remaining)



def discover():
    pid, rows, services = inventory()
    if not pid and instance_present():
        raise Refused("unverified_owner")
    if not pid and pending_exit(rows):
        raise Refused("previous_children_still_running")
    return pid, rows, services


def check_cold_ports():
    # A reusable translation Bridge belongs to its original owner.
    cfg = load_config(SETTINGS)
    for host, port in ((cfg.llm_host, cfg.llm_port), (cfg.pet_control_host, cfg.pet_control_port),
                       ("127.0.0.1", cfg.core_port)):
        if port_is_open(host, port, .2):
            raise Refused("unverified_listener")


def available():
    try:
        win32pipe.WaitNamedPipe("\\\\.\\pipe\\" + PIPE, 1)
        return True
    except pywintypes.error as exc:
        if exc.winerror in (2, 121, 231):
            return False
        raise


def offline_pet():
    cfg = load_config(SETTINGS)
    return "unknown" if port_is_open(cfg.pet_control_host, cfg.pet_control_port, .2) else "stopped"


def stopped():
    previous = {}
    if EXIT_RECORD.exists():
        record = json.loads(EXIT_RECORD.read_text(encoding="utf-8"))
        previous = {key: record.get(key) for key in ("boot", "operation")}
    return dict(state="stopped", pid=None, session=SESSION, pet=offline_pet(), lastExit=previous,
                desired=dict(running=False, pet=pet_enabled(SETTINGS)),
                voice="unknown", inference="unknown", playback="unknown")


def spawn():
    # The desktop outlives this Bridge command. Do not forward its control environment.
    env = {key: os.environ[key] for key in os.environ if not key.upper().startswith("CODEX_")}
    return subprocess.Popen([str(PYTHON), str(ROOT / "launcher_qt.py")], cwd=ROOT, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)


class Command:
    def __init__(self, action, timeout, expected=None):
        self.action, self.expected = action, expected
        self.id = uuid.uuid4().hex
        self.deadline = time.monotonic() + timeout
        self.last = dict(state="unknown", session=SESSION)
        self.previous = None
        self.unowned = []

    def pause(self):
        time.sleep(min(.25, remaining(self.deadline)))

    def call(self, pid, action):
        reply = exchange(pid, action, self.id, self.deadline)
        if reply.get("error"):
            raise Refused("owner_" + reply["error"] if reply["error"] in
                          ("owner_stopping", "cleanup_failed", "stop_pending", "observation_failed",
                           "expired_or_stopping") else "owner_operation_failed")
        if action == "status":
            self.last = reply
        return reply

    def wait_exit(self, pid, rows):
        tracked = {pid: rows[pid][1]}
        for child in self.last.get("pids", {}).values():
            if child in rows and rows[child][0] == pid:
                tracked.update(tree(rows, child))
        receipt = self.call(pid, "stop")
        if receipt.get("cleaned") is not True or receipt.get("boot") != self.last.get("boot"):
            raise Refused("cleanup_unconfirmed")
        tracked.update({int(p): born for p, born in receipt.get("tracked", {}).items()})
        self.previous = dict(pid=pid, boot=receipt["boot"], children=sorted(set(tracked) - {pid}))
        while True:
            remaining(self.deadline)
            owner, current, services = inventory()
            alive = [p for p, born in tracked.items() if p in current and current[p][1] == born]
            self.last = dict(state="unknown", reason="waiting_for_exit", remaining=alive,
                             services=services, session=SESSION)
            if not alive and not owner and not instance_present():
                self.unowned = sorted(services)
                self.last = stopped()
                return
            if owner and owner != pid:
                raise Refused("unexpected_replacement")
            self.pause()

    def prepare(self):
        action = self.action
        pid, rows, services = discover()
        remaining(self.deadline)
        self.unowned = sorted(set(services) - set(tree(rows, pid) if pid else ()))
        if pid:
            self.last.update(pid=pid)
            if not available():
                raise Refused("owner_control_unavailable")
            current = self.call(pid, "status")
            while action == "status" and current.get("reason") in ("lifecycle_busy", "observation_changed"):
                self.pause()
                current = self.call(pid, "status")
            if self.expected and current["boot"] != self.expected:
                raise Refused("stale_restart")
        else:
            self.last = stopped()
            if self.expected:
                raise Refused("stale_restart")
        if action == "status":
            return "observed"
        if action in ("show", "hide"):
            if not pid:
                raise Refused("no_owner")
            receipt = self.call(pid, action)
            after = self.call(pid, "status")
            if (after["boot"] != receipt["boot"] or after["hwnd"] != receipt["hwnd"]
                    or after["visible"] != (action == "show")):
                raise Refused("visibility_unconfirmed")
            return "shown" if action == "show" else "hidden"
        if action in ("stop", "restart") and pid:
            self.wait_exit(pid, rows)
            pid = None
        if action == "stop":
            return "stopped" if self.previous else "already-stopped"
        if not pid and action in ("pet-stop", "pet-start"):
            set_pet_enabled(SETTINGS, action == "pet-start")
            self.last = stopped()
            if action == "pet-stop":
                if self.last["pet"] != "stopped":
                    raise Refused("unverified_pet_listener")
                return "disabled"
        cold = not pid
        if cold:
            remaining(self.deadline)
            check_cold_ports()
            remaining(self.deadline)
            child = spawn()
            pid = child.pid
            self.last.update(pid=pid, state="starting")
            while not available():
                if child.poll() is not None:
                    raise Refused("launcher_exited")
                self.pause()
            current = self.call(pid, "status")
        if action == "start" and current["state"] == "ready":
            return "already-ready" if not cold else "ready"
        if action in ("start", "restart") or (action == "pet-start" and current["phase"] != "ready"):
            self.call(pid, "start")
        if action in ("pet-start", "pet-stop") and not cold:
            self.call(pid, action)
        self.target = pid, current["boot"]
        return None

    def verify(self):
        pid, boot = self.target
        while True:
            status = self.call(pid, "status")
            if status.get("reason") == "owner_stopping":
                raise Refused("superseded_by_stop")
            if status["boot"] != boot:
                raise Refused("generation_changed")
            if self.action in ("pet-start", "pet-stop"):
                enabled = self.action == "pet-start"
                if (status["desired"]["pet"] == enabled and
                        status.get("pet") == ("ready" if enabled else "stopped")):
                    return "enabled" if enabled else "disabled"
            elif status["state"] == "ready":
                return "restarted" if self.previous else "ready"
            if status["state"] == "failed":
                raise Refused("profile_failed")
            self.pause()

    def run(self):
        code = 0
        try:
            check_desktop()
            if self.action == "status":
                result = self.prepare()
            else:
                with exclusive(self.deadline):
                    result = self.prepare()
                if result is None:
                    result = self.verify()
            if self.last["state"] == "unknown" and self.action == "status":
                code = 3
        except TimeoutError:
            result, code = "timeout", 3
        except Refused as exc:
            result, code = str(exc), 1
        except Exception as exc:
            result, code = "unconfirmed_" + type(exc).__name__, 3
        if code and self.action != "status" and self.last["state"] in ("ready", "stopped"):
            self.last = dict(state="unknown", session=SESSION, lastObserved=self.last)
        return code, dict(self.last, operation=self.id, action=self.action, result=result,
                          previous=self.previous, unownedOrUnknown=self.unowned, exit=code)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps(dict(state="unknown", result="invalid_arguments", exit=2)))
        self.exit(2)


def main():
    parser = Parser(prog="kuro.cmd")
    parser.add_argument("command", choices=["start", "stop", "restart", "status", "show", "hide", "pet"])
    parser.add_argument("verb", nargs="?", choices=["start", "stop", "status"])
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--timeout", type=float, default=240)
    parser.add_argument("--expected-boot", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if ((args.command == "pet") != bool(args.verb) or not math.isfinite(args.timeout)
            or args.timeout <= 0 or (args.expected_boot and args.command != "restart")):
        parser.error("invalid arguments")
    action = args.command if not args.verb else ("status" if args.verb == "status" else "pet-" + args.verb)
    code, data = Command(action, args.timeout, args.expected_boot).run()
    print(json.dumps(data, indent=None if args.json else 2))
    return code


if __name__ == "__main__":
    sys.exit(main())
