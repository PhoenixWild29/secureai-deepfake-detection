"""Tests for batch disk-save-before-spawn and Socket.IO heartbeat greenlets."""

from __future__ import annotations

import io
import os
import sys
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


def test_heartbeat_call_sites_use_socketio_background_task():
    """Source contract: both progress heartbeats use Socket.IO greenlets."""
    source = Path("api.py").read_text(encoding="utf-8")
    assert source.count("socketio.start_background_task(_progress_heartbeat)") == 2
    assert "_spawn_blocking(_progress_heartbeat)" not in source
