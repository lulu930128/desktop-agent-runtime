import sys
from .log_lifecycle import Sink
from .procs import record_capture_failure
from pathlib import Path


def setup_runtime_logging(log_dir: Path) -> Path | None:
    log_path = log_dir / "launcher.combined.log"

    class _Tee:
        def __init__(self, stream_a, stream_b):
            self.stream_a = stream_a
            self.stream_b = stream_b

        def write(self, chunk):
            try:
                self.stream_a.write(chunk)
            except Exception:
                pass
            try:
                self.stream_b.write(chunk)
            except Exception:
                record_capture_failure("write")

        def flush(self):
            try:
                self.stream_a.flush()
            except Exception:
                pass
            try:
                self.stream_b.flush()
            except Exception:
                pass

    file_handle = Sink(log_path, log_dir.parents[2], dated=True)
    sys.stdout = _Tee(sys.stdout, file_handle)  # type: ignore[assignment]
    sys.stderr = _Tee(sys.stderr, file_handle)  # type: ignore[assignment]
    print("[launcher-qt] logging started")
    return file_handle.current_path if file_handle.has_output else None
