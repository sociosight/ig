"""Start the isolated video worker with the parent's installed package roots."""
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from time import monotonic

_STAGES = {
    "worker_import", "resource_limits", "arguments", "codec_import", "open_media", "inspect_stream",
    "seek_decode", "encode_preview", "encode_playback", "write_result",
    "inspect_soundtrack", "mix_soundtrack", "mux_soundtrack", "verify_soundtrack",
}
_BOOTSTRAP = """
import json
import sys
sys.path[:0] = json.loads(sys.argv.pop(1))
try:
    from ig_core.artifacts.preview_worker import main
except Exception as exc:
    print(json.dumps({"stage": "worker_import", "exception_class": type(exc).__name__}))
    raise SystemExit(1) from None
main()
"""


class DecoderFailure(Exception):
    def __init__(self, stage, exception_class, returncode=None):
        super().__init__(stage)
        self.stage = stage
        self.exception_class = exception_class
        self.returncode = returncode


def _package_roots():
    roots = [str(Path(__file__).resolve().parents[2])]
    for name in ("av", "PIL", "pydantic", "pydantic_core", "annotated_types", "typing_extensions", "typing_inspection"):
        spec = importlib.util.find_spec(name)
        if spec is not None and spec.origin is not None:
            origin = Path(spec.origin).resolve()
            root = str(origin.parent if spec.submodule_search_locations is None else origin.parents[1])
            if root not in roots:
                roots.append(root)
    return roots


def run_video_decoder(kind: str, source: Path, destination: Path, *, timeout: int, arguments=(), check=None) -> dict:
    try:
        process = subprocess.Popen(
            [sys.executable, "-I", "-S", "-B", "-c", _BOOTSTRAP, json.dumps(_package_roots()),
             kind, str(source), str(destination), *arguments],
            cwd=source.parent,
            env={"PATH": os.defpath, "LANG": "C.UTF-8", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"},
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
        )
    except Exception as exc:
        raise DecoderFailure("launch", type(exc).__name__) from None
    try:
        if check is None:
            stdout, _ = process.communicate(timeout=timeout)
        else:
            deadline = monotonic() + timeout
            while True:
                check()
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(kind, timeout)
                try:
                    stdout, _ = process.communicate(timeout=min(2, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
    except BaseException as exc:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate()
        if isinstance(exc, subprocess.TimeoutExpired):
            raise DecoderFailure("timeout", "TimeoutExpired", process.returncode) from None
        raise

    try:
        result = json.loads(stdout) if 0 < len(stdout) <= 4096 else None
    except (ValueError, UnicodeError):
        result = None
    if not isinstance(result, dict):
        raise DecoderFailure("worker_result", "DecoderProcessError", process.returncode)
    if process.returncode:
        stage, exc = result.get("stage"), result.get("exception_class")
        if not isinstance(stage, str) or stage not in _STAGES:
            stage = "worker_result"
        if not isinstance(exc, str) or not exc.isascii() or not exc.isidentifier() or len(exc) > 80:
            exc = "DecoderProcessError"
        raise DecoderFailure(stage, exc, process.returncode)
    return result
