"""Run detection in a child process so a hung call can be stopped."""

from __future__ import annotations

import ctypes
import json
import logging
import os
import subprocess
import sys
import threading

logger = logging.getLogger("secureai.worker")

_PR_SET_DUMPABLE = 4
# Everything the detector process inherits. Never add a credential or URL.
_CHILD_ENV = (
    "PATH",
    "PYTHONPATH",
    "PYTHONDONTWRITEBYTECODE",
    "LD_LIBRARY_PATH",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "DETECTOR_MODE",
)


class DetectionTimeout(Exception):
    """The detector did not finish inside the allowed time."""


def call_detect(detect, path: str, timeout: float, *, isolate: bool) -> dict[str, object]:
    if isolate:
        return _run_process(path, timeout)
    return _run_thread(detect, path, timeout)


def _run_thread(detect, path: str, timeout: float) -> dict[str, object]:
    box: dict[str, object] = {}

    def target() -> None:
        try:
            box["result"] = detect(path)
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise DetectionTimeout()
    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    result = box.get("result")
    if not isinstance(result, dict):
        raise RuntimeError("detector returned nothing")
    return result


def _run_process(path: str, timeout: float) -> dict[str, object]:
    """Score `path` in a process that holds no credentials.

    The reply is JSON, so nothing that process sends is executed here.
    """

    env = {name: os.environ[name] for name in _CHILD_ENV if name in os.environ}
    try:
        done = subprocess.run(
            [sys.executable, "-P", "-m", "detector", path],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise DetectionTimeout() from None
    if done.returncode != 0:
        raise RuntimeError("detector process failed")
    payload = json.loads(done.stdout)
    if not isinstance(payload, dict):
        raise RuntimeError("detector process failed")
    return payload


def hide_from_children() -> None:
    """Keep this process's environment and memory private from its children.

    They run under the same uid. Linux only.
    """

    if sys.platform != "linux":
        return
    if ctypes.CDLL(None, use_errno=True).prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        logger.warning("could not hide worker memory from the detector process")
