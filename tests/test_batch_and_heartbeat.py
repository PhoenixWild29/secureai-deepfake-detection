"""Tests for batch disk-save-before-spawn and Socket.IO heartbeat greenlets."""

from __future__ import annotations

import io
import os
import sys
import threading
import time
from pathlib import Path
from unittest import mock
from unittest.mock import MagicMock

import pytest


def _stub_heavy_imports() -> None:
    """Stub ML / optional packages so api.py imports in lightweight unit runs."""
    stubs = {
        "torch": MagicMock(),
        "torch.nn": MagicMock(),
        "torch.nn.functional": MagicMock(),
        "torchvision": MagicMock(),
        "torchaudio": MagicMock(),
        "cv2": MagicMock(),
        "numpy": MagicMock(),
        "google": MagicMock(),
        "google.generativeai": MagicMock(),
        "ai_model": MagicMock(),
        "ai_model.detect": MagicMock(detect_fake=MagicMock(return_value={"is_fake": False})),
        "ai_model.jetson_inference": MagicMock(),
        "ai_model.morpheus_security": MagicMock(
            analyze_video_security=MagicMock(return_value={}),
            get_security_status=MagicMock(return_value={}),
            start_security_monitoring=MagicMock(),
        ),
        "ai_model.ensemble_detector": MagicMock(),
        "ai_model.aistore_integration": MagicMock(),
        "ai_model.deepfake_classifier": MagicMock(),
        "integration": MagicMock(),
        "integration.integrate": MagicMock(submit_to_solana=MagicMock()),
    }
    for name, module in stubs.items():
        sys.modules.setdefault(name, module)


@pytest.fixture()
def api_mod(tmp_path, monkeypatch):
    monkeypatch.setenv("SOCKETIO_ASYNC_MODE", "threading")
    monkeypatch.setenv("USE_LOCAL_STORAGE", "true")
    _stub_heavy_imports()
    # Fresh import path if a previous stubbed import failed mid-way.
    for key in list(sys.modules):
        if key == "api" or key.startswith("api."):
            del sys.modules[key]
    import api as api_module
    from api import app

    upload = tmp_path / "uploads"
    results = tmp_path / "results"
    upload.mkdir()
    results.mkdir()
    app.config["UPLOAD_FOLDER"] = str(upload)
    app.config["RESULTS_FOLDER"] = str(results)
    app.config["TESTING"] = True
    return api_module, app


def test_save_batch_uploads_writes_paths(api_mod):
    api_module, _app = api_mod

    class FakeStorage:
        def __init__(self, name, data):
            self.filename = name
            self._data = data

        def save(self, path):
            with open(path, "wb") as fh:
                fh.write(self._data)

    files = [
        FakeStorage("clip.mp4", b"abcd"),
        FakeStorage("other.avi", b"efgh"),
        FakeStorage("", b""),
    ]
    saved = api_module._save_batch_uploads(files)
    assert len(saved) == 2
    for item in saved:
        assert os.path.isfile(item["filepath"])
        assert item["id"]
        assert item["filename"] in {"clip.mp4", "other.avi"}


def test_batch_analyze_saves_before_spawn(api_mod, monkeypatch):
    api_module, app = api_mod
    captured = {}

    def fake_spawn(fn, *args):
        captured["fn"] = fn
        captured["args"] = args

    monkeypatch.setattr(api_module, "_spawn_blocking", fake_spawn)
    client = app.test_client()
    data = {
        "videos": [
            (io.BytesIO(b"video-bytes-1"), "one.mp4"),
            (io.BytesIO(b"video-bytes-2"), "two.mp4"),
        ]
    }
    response = client.post(
        "/api/batch",
        data=data,
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "processing"
    assert captured["fn"] is api_module.process_batch
    batch_id, saved_files = captured["args"]
    assert batch_id == body["batch_id"]
    assert len(saved_files) == 2
    for item in saved_files:
        assert os.path.isfile(item["filepath"])
        with open(item["filepath"], "rb") as fh:
            assert fh.read().startswith(b"video-bytes")


def test_process_batch_cleans_up_paths(api_mod, tmp_path):
    api_module, _app = api_mod
    path = tmp_path / "uploads" / "job1.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"payload")
    saved = [
        {
            "id": "job1",
            "filename": "job1.mp4",
            "filepath": str(path),
        }
    ]
    batch_id = "batch-clean"
    api_module.batch_results[batch_id] = {
        "status": "processing",
        "total_files": 1,
        "processed": 0,
        "results": [],
        "start_time": "now",
    }

    with mock.patch.object(api_module, "detect_fake", return_value={"is_fake": False}):
        with mock.patch.object(api_module, "upload_to_s3", return_value=False):
            api_module.process_batch(batch_id, saved)

    assert not path.exists()
    assert api_module.batch_results[batch_id]["status"] == "completed"


def test_save_batch_uploads_cleans_partial_on_failure(api_mod):
    """Earlier files must be deleted if a later upload fails mid-batch."""
    api_module, _app = api_mod
    upload_dir = Path(api_module.app.config["UPLOAD_FOLDER"])

    class FakeStorage:
        def __init__(self, name, data, fail=False, write_then_fail=False):
            self.filename = name
            self._data = data
            self._fail = fail
            self._write_then_fail = write_then_fail

        def save(self, path):
            if self._fail and not self._write_then_fail:
                raise OSError("disk full")
            with open(path, "wb") as fh:
                fh.write(self._data)
            if self._fail or self._write_then_fail:
                raise OSError("disk full after partial write")

    files = [
        FakeStorage("ok.mp4", b"first"),
        FakeStorage("bad.mp4", b"second", fail=True),
    ]
    with pytest.raises(OSError, match="disk full"):
        api_module._save_batch_uploads(files)

    assert list(upload_dir.iterdir()) == []


def test_save_batch_uploads_deletes_partial_file_on_save_error(api_mod):
    """If file.save writes then raises, the partial path must be removed."""
    api_module, _app = api_mod
    upload_dir = Path(api_module.app.config["UPLOAD_FOLDER"])

    class PartialThenFail:
        def __init__(self, name, data):
            self.filename = name
            self._data = data

        def save(self, path):
            with open(path, "wb") as fh:
                fh.write(self._data)
            raise OSError("write interrupted")

    with pytest.raises(OSError, match="write interrupted"):
        api_module._save_batch_uploads([PartialThenFail("clip.mp4", b"partial")])

    assert list(upload_dir.iterdir()) == []


def test_save_batch_uploads_cleans_partial_on_bad_extension(api_mod):
    api_module, app = api_mod

    class FakeStorage:
        def __init__(self, name, data):
            self.filename = name
            self._data = data

        def save(self, path):
            with open(path, "wb") as fh:
                fh.write(self._data)

    files = [FakeStorage("kept.mp4", b"aa"), FakeStorage("noext", b"bb")]
    with pytest.raises(ValueError, match="missing file extension"):
        api_module._save_batch_uploads(files)
    assert list(Path(app.config["UPLOAD_FOLDER"]).iterdir()) == []


def test_batch_analyze_partial_failure_response_omits_exception_text(api_mod, monkeypatch):
    api_module, app = api_mod
    monkeypatch.setattr(api_module, "_spawn_blocking", lambda *a, **k: None)

    def boom_save(files):
        raise ValueError("missing file extension: secret-name")

    monkeypatch.setattr(api_module, "_save_batch_uploads", boom_save)
    client = app.test_client()
    response = client.post(
        "/api/batch",
        data={"videos": [(io.BytesIO(b"x"), "one.mp4")]},
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    body = response.get_json()
    assert body["error"] == "Failed to save uploads"
    assert "secret-name" not in response.get_data(as_text=True)
    assert "missing file extension" not in response.get_data(as_text=True)


def test_progress_heartbeat_emits_during_slow_scan(api_mod, monkeypatch):
    """Heartbeat must stay alive through _run_blocking, not only ensure_ensemble."""
    api_module, app = api_mod
    monkeypatch.setattr(api_module, "_PROGRESS_HEARTBEAT_INTERVAL_SEC", 0.05)
    monkeypatch.setattr(api_module.limiter, "enabled", False)

    heartbeat_emits: list[dict] = []

    def capture_emit(event, data=None, **kwargs):
        if event == "progress" and isinstance(data, dict):
            msg = str(data.get("message", ""))
            if "first scan may take" in msg:
                heartbeat_emits.append(data)

    def run_bg(fn, *args, **kwargs):
        thread = threading.Thread(target=fn, daemon=True)
        thread.start()
        return thread

    monkeypatch.setattr(api_module.socketio, "emit", capture_emit)
    monkeypatch.setattr(api_module.socketio, "start_background_task", run_bg)
    monkeypatch.setattr(api_module, "_ensure_ensemble_loaded", lambda: None)
    monkeypatch.setattr(
        api_module,
        "store_video_distributed",
        lambda *a, **k: {
            "stored_distributed": False,
            "video_hash": None,
            "storage_type": "local",
            "distributed_urls": [],
        },
    )
    monkeypatch.setattr(api_module, "upload_to_s3", lambda *a, **k: False)
    # numpy is stubbed as MagicMock; real serializer would choke on isinstance.
    monkeypatch.setattr(api_module, "_make_json_serializable", lambda x: x)

    def slow_scan(fn, *args, **kwargs):
        # Only the analysis core should block long enough for a heartbeat tick.
        if getattr(fn, "__name__", "") == "_run_analysis_core" or fn is api_module._run_analysis_core:
            time.sleep(0.22)
            return (
                {
                    "is_fake": False,
                    "confidence": 0.95,
                    "fake_probability": 0.05,
                    "authenticity_score": 0.95,
                    "video_hash": None,
                },
                {},
                {},
                0.22,
            )
        return fn(*args, **kwargs)

    monkeypatch.setattr(api_module, "_run_blocking", slow_scan)

    client = app.test_client()
    response = client.post(
        "/api/analyze",
        data={"video": (io.BytesIO(b"fake-video-bytes"), "clip.mp4")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    assert len(heartbeat_emits) >= 1
    assert all(35 <= e.get("progress", 0) <= 44 for e in heartbeat_emits)


def test_progress_heartbeat_emits_during_url_scan(api_mod, monkeypatch, tmp_path):
    """Same heartbeat span for /api/analyze-url after a stubbed download."""
    api_module, app = api_mod
    monkeypatch.setattr(api_module, "_PROGRESS_HEARTBEAT_INTERVAL_SEC", 0.05)
    monkeypatch.setattr(api_module.limiter, "enabled", False)

    clip = tmp_path / "remote.mp4"
    clip.write_bytes(b"fake-remote-bytes")

    import utils.video_downloader as video_downloader

    monkeypatch.setattr(video_downloader, "is_valid_video_url", lambda url: True)
    monkeypatch.setattr(
        video_downloader,
        "download_direct_video",
        lambda url, dest: (str(clip), "remote.mp4"),
    )
    monkeypatch.setattr(
        video_downloader,
        "download_video_from_url",
        lambda *a, **k: (str(clip), "remote.mp4"),
    )

    heartbeat_emits: list[dict] = []

    def capture_emit(event, data=None, **kwargs):
        if event == "progress" and isinstance(data, dict):
            msg = str(data.get("message", ""))
            if "first scan may take" in msg:
                heartbeat_emits.append(data)

    def run_bg(fn, *args, **kwargs):
        thread = threading.Thread(target=fn, daemon=True)
        thread.start()
        return thread

    monkeypatch.setattr(api_module.socketio, "emit", capture_emit)
    monkeypatch.setattr(api_module.socketio, "start_background_task", run_bg)
    monkeypatch.setattr(api_module, "_ensure_ensemble_loaded", lambda: None)
    monkeypatch.setattr(
        api_module,
        "store_video_distributed",
        lambda *a, **k: {
            "stored_distributed": False,
            "video_hash": None,
            "storage_type": "local",
            "distributed_urls": [],
        },
    )
    monkeypatch.setattr(api_module, "upload_to_s3", lambda *a, **k: False)
    monkeypatch.setattr(api_module, "_make_json_serializable", lambda x: x)

    def slow_scan(fn, *args, **kwargs):
        if getattr(fn, "__name__", "") == "_run_analysis_core" or fn is api_module._run_analysis_core:
            time.sleep(0.22)
            return (
                {
                    "is_fake": False,
                    "confidence": 0.95,
                    "fake_probability": 0.05,
                    "authenticity_score": 0.95,
                    "video_hash": None,
                },
                {},
                {},
                0.22,
            )
        return fn(*args, **kwargs)

    monkeypatch.setattr(api_module, "_run_blocking", slow_scan)

    client = app.test_client()
    response = client.post(
        "/api/analyze-url",
        json={"url": "https://cdn.example.com/clips/demo.mp4"},
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    assert len(heartbeat_emits) >= 1
    assert all(35 <= e.get("progress", 0) <= 44 for e in heartbeat_emits)
