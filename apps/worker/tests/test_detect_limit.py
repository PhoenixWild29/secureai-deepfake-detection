"""The process that parses an upload: no credentials, bounded time, safe reply."""

import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from detector import detect_video
from secureai_shared.models import JobStatus
from secureai_shared.storage import FileSystemStorage, new_object_key
from secureai_shared.store import PUBLIC_FAILURE_DETAIL, MemoryJobStore
from worker import detect_limit
from worker.consumer import process_job
from worker.detect_limit import DetectionTimeout, call_detect


def _fake_detector(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    """Stand in for `python -m detector` with a few lines of our own."""

    package = tmp_path / "fake" / "detector"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "__main__.py").write_text(textwrap.dedent(body))
    monkeypatch.setenv("PYTHONPATH", str(package.parent))


def test_detector_process_gets_no_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DATABASE_URL", "REDIS_URL", "S3_SECRET_ACCESS_KEY", "SENTRY_DSN", "ANYTHING_NEW"):
        monkeypatch.setenv(name, "credential-value")
    monkeypatch.setenv("DETECTOR_MODE", "cpu")
    _fake_detector(
        tmp_path,
        monkeypatch,
        """
        import json, os
        raw = open("/proc/self/environ").read() if os.path.exists("/proc/self/environ") else ""
        print(json.dumps({"names": sorted(os.environ), "raw": raw}))
        """,
    )
    seen = call_detect(detect_video, "clip.mp4", 30, isolate=True)
    assert "credential-value" not in str(seen)
    assert "DETECTOR_MODE" in seen["names"]
    assert set(seen["names"]) <= {*detect_limit._CHILD_ENV, "LC_CTYPE"}  # noqa: SLF001


@pytest.mark.skipif(
    sys.platform != "linux" or os.geteuid() == 0,
    reason="needs Linux and a non-root user, like the worker image",
)
def test_detector_process_cannot_read_the_worker_environment() -> None:
    script = textwrap.dedent(
        """
        import subprocess, sys
        from worker.detect_limit import hide_from_children
        read = [sys.executable, "-c", "import os; open(f'/proc/{os.getppid()}/environ').read()"]
        before = subprocess.run(read, stderr=subprocess.DEVNULL).returncode
        hide_from_children()
        after = subprocess.run(read, stderr=subprocess.DEVNULL).returncode
        print(before, after)
        """
    )
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    assert done.stdout.split() == ["0", "1"]


def test_slow_detector_process_is_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pid_file = tmp_path / "pid"
    _fake_detector(
        tmp_path,
        monkeypatch,
        f"""
        import os, time
        open({str(pid_file)!r}, "w").write(str(os.getpid()))
        time.sleep(60)
        """,
    )
    started = time.monotonic()
    with pytest.raises(DetectionTimeout):
        call_detect(detect_video, "clip.mp4", 2, isolate=True)
    assert time.monotonic() - started < 10
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


@pytest.mark.parametrize(
    "body",
    [
        f"import os; os.kill(os.getpid(), {int(signal.SIGSEGV)})",
        "print('not json')",
        "print('[1, 2]')",
        "",
    ],
)
def test_broken_detector_process_fails_the_job_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    _fake_detector(tmp_path, monkeypatch, body)
    finished = _process(tmp_path, b"clip-bytes")
    assert finished.status is JobStatus.failed
    assert finished.detail == PUBLIC_FAILURE_DETAIL


def test_real_clip_completes_and_garbage_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import cv2
    import numpy as np

    monkeypatch.setenv("DETECTOR_MODE", "cpu")
    clip = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(str(clip), cv2.VideoWriter_fourcc(*"MJPG"), 8, (64, 64))
    for _ in range(6):
        writer.write(np.full((64, 64, 3), 32, dtype=np.uint8))
    writer.release()

    scored = _process(tmp_path, clip.read_bytes())
    assert scored.status is JobStatus.completed
    assert scored.prediction == "real"
    assert _process(tmp_path, b"clip-bytes").status is JobStatus.failed


def _process(tmp_path: Path, payload: bytes):
    store = MemoryJobStore()
    storage = FileSystemStorage(tmp_path / "media")
    key = new_object_key("user_dev", "clip.mp4")
    storage.put(key, payload, "video/mp4")
    job = store.create(
        user_id="user_dev",
        filename="clip.mp4",
        content_type="video/mp4",
        byte_size=len(payload),
        object_key=key,
    )
    finished = process_job(store, storage, job.id)
    assert finished is not None
    return finished
