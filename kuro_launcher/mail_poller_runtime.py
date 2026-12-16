"""Launcher lifecycle owner for one exact Mail poller child; no provider imports."""
import os
import re
import subprocess
import threading

from . import split_services
from .mail_environment import clear_mail_handoffs, mail_enabled, mail_handoff_environment
from .services import _env_python
from .utils import taskkill_tree, windows_hidden_subprocess_kwargs


class MailPollerRuntime:
    def __init__(self, cfg, log):
        self.cfg, self.log = cfg, log
        self.proc = None
        self.lock = threading.RLock()
        self._venv_child = False
        self._boot = None

    def _read_boot(self, child):
        # The exact child's private stdout sends one receipt only after taking
        # the owner lock. Do not infer adoption from a live PID or another MCP.
        try:
            line = child.stdout.readline(96)
            if not isinstance(line, bytes):
                return
            match = re.fullmatch(rb"kuro-mail-v1 ([0-9]+) ([0-9a-f]{16})\r?\n", line)
            if match and int(match[1]) == child.pid:
                with self.lock:
                    if self.proc is child:
                        self._boot = match[2].decode("ascii")
        except (OSError, ValueError):
            pass  # Unknown is explicit in adoption status.
        finally:
            child.stdout.close()

    def boot_revision(self, pid):
        with self.lock:
            if self.proc and self.proc.pid == pid and self.proc.poll() is None:
                return self._boot
        return None

    def child_environment(self):
        # Always suppress the Electron owner, including when Mail is disabled.
        return {"KURO_MAIL_POLLER_OWNER": "launcher", **mail_handoff_environment(self.cfg)}

    def start(self):
        with self.lock:
            if not mail_enabled(self.cfg):
                return False
            if self.proc and self.proc.poll() is None:
                return True
            env = os.environ.copy()
            clear_mail_handoffs(env)
            env.pop("KURO_MAIL_POLLER_OWNER", None)
            env.update(self.child_environment())
            script = self.cfg.open_llm_dir / "local_mcp" / "mail_poller.py"
            self._venv_child = split_services.mode(self.cfg.root) == "split"
            if self._venv_child:
                python, script = split_services.command("kuro-mail", "mail_poller.py")
                # Only the mail owner's settings and Windows process environment cross this boundary.
                windows = {"SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP", "USERPROFILE",
                           "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH", "COMSPEC"}
                env = {k: v for k, v in env.items() if k.upper() in windows or k.startswith(("KURO_MAIL_", "KURO_GMAIL_"))}
                env["KURO_GMAIL_PRIVATE_DIR"] = split_services.mail_private_dir(self.cfg.open_llm_dir)
            else:
                python = _env_python(self.cfg.env_llm)
            env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", LOGURU_LEVEL="ERROR")
            env["KURO_MAIL_BOOT_RECEIPT"] = "1"
            self._boot = None
            self.proc = subprocess.Popen([python, "-B", str(script)],
                cwd=self.cfg.root, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                **windows_hidden_subprocess_kwargs())
            threading.Thread(target=self._read_boot, args=(self.proc,), daemon=True, name="mail-boot").start()
            self.log(f"Mail poller child started: pid={self.proc.pid}")
            return True

    def stop(self):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                if self._venv_child and os.name == "nt":
                    # The venv redirector and its interpreter share the poller lifetime.
                    taskkill_tree(self.proc.pid)
                else:
                    self.proc.terminate()
                try:
                    self.proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=4)
            self.proc = None
