"""Sent as source to the disposable Linux guest. All returned bytes are untrusted."""
import base64
import json
from pathlib import Path
import signal
import subprocess
import sys


def main():
    signal.signal(signal.SIGALRM, lambda *_: sys.exit(124))
    signal.alarm(38)
    request = json.load(sys.stdin)
    root = Path("/tmp/project")
    root.mkdir()
    for relative, data in request["files"].items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(data))
    output = root / "out"
    output.mkdir()
    with open("/tmp/console", "w+b") as log:
        try:
            process = subprocess.run(["/bin/sh", "-c", request["command"]], cwd=root,
                                     stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                     timeout=30)
        except subprocess.TimeoutExpired:
            print(json.dumps(dict(exit=124, log="Command timed out after 30 seconds.")))
            return
        log.seek(max(0, log.tell() - 6000))
        message = log.read(6000).decode("utf8", "replace")
    code = process.returncode
    files = {}
    if code == 0:
        remaining = 16 * 1024 * 1024
        for path in output.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            remaining -= path.stat().st_size
            if remaining < 0 or len(files) >= 512:
                message += "\nOutput exceeds 16 MiB or 512 files."
                code = 125
                break
            files[str(path.relative_to(output))] = base64.b64encode(path.read_bytes()).decode("ascii")
    print(json.dumps(dict(exit=code, log=message, files=files)))


if __name__ == "__main__":
    main()

