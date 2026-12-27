"""Uploads are read by the system ffmpeg in its own process, never by OpenCV."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import wave
from pathlib import Path

import cv2
import numpy as np
import pytest

from utils import audio_pipeline, forensic_metrics, video_decode

ROOT = Path(__file__).resolve().parents[1]
# Every module that is handed the path of an uploaded or downloaded video.
UPLOAD_MODULES = (
    "ai_model/deepfake_classifier.py",
    "ai_model/enhanced_detector.py",
    "ai_model/ensemble_detector.py",
    "ai_model/detect.py",
    "ai_model/jetson_inference.py",
    "ai_model/morpheus_security.py",
    "app/tasks/detection_tasks.py",
    "utils/audio_pipeline.py",
    "utils/forensic_metrics.py",
    "utils/video_decode.py",
    "api.py",
)
FRAMES = 40


@pytest.fixture(autouse=True)
def fresh_tool_lookup():
    video_decode.find_tool.cache_clear()
    yield
    video_decode.find_tool.cache_clear()


@pytest.fixture()
def any_ffmpeg(monkeypatch):
    """The CI runner has an older ffmpeg. That is fine for the clips made here."""
    monkeypatch.setattr(video_decode, "version_is_accepted", lambda banner: True)


@pytest.fixture()
def clip(tmp_path):
    path = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
    for index in range(FRAMES):
        frame = np.full((48, 64, 3), (index * 5, 40, 200 - index * 3), dtype=np.uint8)
        cv2.rectangle(frame, (index, 8), (index + 12, 24), (255, 255, 255), -1)
        writer.write(frame)
    writer.release()
    return str(path)


@pytest.fixture()
def no_opencv_reader(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("OpenCV must not open an upload")

    monkeypatch.setattr(cv2, "VideoCapture", refuse)


def opencv_frames(path):
    capture = cv2.VideoCapture(path)
    frames = []
    while True:
        ok, frame = capture.read()
        if not ok:
            return frames
        frames.append(frame)


def fake_tools(folder, banner, monkeypatch, record=None):
    """Put stand-ins for ffmpeg and ffprobe first on PATH."""
    for name in ("ffmpeg", "ffprobe"):
        tool = folder / name
        lines = ["#!/bin/sh"]
        if record is not None:
            lines.append(f'env >> "{record}"')
        lines.append(f'echo "{name} version {banner}"')
        tool.write_text("\n".join(lines) + "\n")
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


@pytest.mark.parametrize(
    "version, accepted",
    [
        ("7.1.6-0+deb13u1", True),
        ("n7.1.6", True),
        ("7.1.7", True),
        ("7.1.5-0+deb13u1", False),
        ("7.1", False),
        ("5.1.11-0+deb12u1", True),
        ("5.1.9-0+deb12u1", False),
        ("6.1.1-3ubuntu5", False),
        ("8.1.4", True),
        ("8.1.3", False),
        ("n9.0.2-17-g2a571b6068-20260930", False),
        ("9.0.3", True),
        ("9.1", True),
        ("9.1-full_build-www.gyan.dev", True),
        ("10.0", True),
        ("4.4.9", False),
        ("7.0.9", False),
        ("N-118000-gabcdef", False),
        ("", False),
    ],
)
def test_accepted_versions(version, accepted):
    assert video_decode.version_is_accepted(f"ffmpeg version {version} Copyright (c)") is accepted


def test_an_old_ffmpeg_never_sees_the_upload(tmp_path, clip, monkeypatch):
    fake_tools(tmp_path, "7.1.5", monkeypatch)
    with pytest.raises(video_decode.FfmpegVersionError):
        video_decode.probe_video(clip)
    with pytest.raises(video_decode.FfmpegVersionError):
        list(video_decode.read_frames(clip))
    assert audio_pipeline.extract_audio(clip) == (None, 0.0, "ffmpeg not available")
    assert video_decode.main() == 1


def test_a_missing_ffmpeg_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(video_decode.FfmpegVersionError):
        video_decode.find_tool("ffmpeg")


def test_ffmpeg_gets_no_app_settings(tmp_path, clip, monkeypatch):
    record = tmp_path / "environment.txt"
    fake_tools(tmp_path, "9.1", monkeypatch, record)
    monkeypatch.setenv("SECRET_KEY", "do-not-pass-on")
    monkeypatch.setenv("DATABASE_URL", "do-not-pass-on")
    with pytest.raises(video_decode.VideoDecodeError):
        video_decode.probe_video(clip)
    list(video_decode.read_frames(clip))
    audio_pipeline.extract_audio(clip)
    seen = record.read_text()
    assert "PATH=" in seen
    assert "do-not-pass-on" not in seen


def test_frames_match_opencv(any_ffmpeg, clip):
    expected = opencv_frames(clip)
    info = video_decode.probe_video(clip)
    assert (info.frame_count, info.fps) == (FRAMES, 10.0)

    every_frame = list(video_decode.read_frames(clip))
    assert [index for index, _ in every_frame] == list(range(FRAMES))
    sampled = list(video_decode.read_frames(clip, every=7, first=6, limit=4))
    assert [index for index, _ in sampled] == [6, 13, 20, 27]
    picked = list(video_decode.read_frames_at(clip, [0, 5, 39]))
    assert [index for index, _ in picked] == [0, 5, 39]
    for index, frame in every_frame + sampled + picked:
        assert np.abs(frame.astype(int) - expected[index]).max() <= 2


def test_uneven_frame_rate_matches_opencv(any_ffmpeg, tmp_path):
    # Eight frames at 120 a second, then every fourth one: 120 nominal, about 31 on average.
    movie = str(tmp_path / "uneven.mp4")
    pick = "select='lt(n,8)+not(mod(n,4))'"
    command = [video_decode.find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=64x48:r=120:d=6"]
    subprocess.run([*command, "-vf", pick, "-fps_mode", "vfr", "-c:v", "mpeg4", movie], check=True)
    info = video_decode.probe_video(movie)
    capture = cv2.VideoCapture(movie)
    assert info.frame_count == int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    assert info.fps == pytest.approx(capture.get(cv2.CAP_PROP_FPS))
    assert info.fps < 40


def test_stopping_early_ends_ffmpeg(any_ffmpeg, clip, monkeypatch):
    started = []
    start_tool = video_decode.start_tool

    def remember(args):
        started.append(start_tool(args))
        return started[-1]

    video_decode.find_tool("ffmpeg")
    monkeypatch.setattr(video_decode, "start_tool", remember)
    frames = video_decode.read_frames(clip)
    next(frames)
    frames.close()
    assert len(started) == 1
    assert started[0].returncode is not None


def test_a_tool_that_hangs_is_stopped():
    with pytest.raises(TimeoutError):
        video_decode.run_tool([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.5)


def test_files_that_are_not_video_are_refused(any_ffmpeg, tmp_path, clip):
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video" * 100)
    # Playlists can point at other files and at the network.
    concat = tmp_path / "concat.mp4"
    concat.write_text(f"ffconcat version 1.0\nfile '{clip}'\n")
    hls = tmp_path / "hls.mp4"
    hls.write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\n{clip}\n#EXT-X-ENDLIST\n")
    for path in (junk, concat, hls, tmp_path / "missing.mp4"):
        with pytest.raises(video_decode.VideoDecodeError):
            video_decode.probe_video(str(path))
        assert list(video_decode.read_frames(str(path))) == []


def test_odd_file_names_are_only_names(any_ffmpeg, clip, tmp_path, monkeypatch):
    for name in ("-y.avi", "http:x.avi", "a 'b' %d.avi"):
        (tmp_path / name).write_bytes(Path(clip).read_bytes())
        monkeypatch.chdir(tmp_path)
        assert video_decode.probe_video(name).frame_count == FRAMES
        assert len(list(video_decode.read_frames(name))) == FRAMES


def test_audio_is_extracted(any_ffmpeg, tmp_path):
    # RIFF/WAVE is not one of the accepted containers, so wrap the tone in AVI.
    tone = tmp_path / "tone.wav"
    samples = (np.sin(np.arange(16000) * 0.17) * 9000).astype("<i2")
    with wave.open(str(tone), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(samples.tobytes())
    movie = tmp_path / "tone.avi"
    subprocess.run([video_decode.find_tool("ffmpeg"), "-v", "error", "-i", str(tone), "-c", "copy", str(movie)], check=True)
    result = audio_pipeline.run_audio_pipeline(str(movie), 1.0)
    assert result["audio_analyzed"] is True
    assert result["details"]["duration_ok"] is True


def test_forensic_metrics_do_not_use_the_opencv_reader(any_ffmpeg, clip, no_opencv_reader):
    result = forensic_metrics.calculate_forensic_metrics(clip, {"is_fake": False, "confidence": 0.8})
    assert len(result["spatial_entropy_heatmap"]) == 64


def test_enhanced_detector_frames(any_ffmpeg, clip, no_opencv_reader):
    enhanced_detector = pytest.importorskip("ai_model.enhanced_detector")
    detector = object.__new__(enhanced_detector.EnhancedDetector)
    frames = detector.extract_frames(clip, num_frames=16)
    assert len(frames) == 16
    assert frames[0].size == (64, 48)


def test_resnet_classifier_reads_a_clip(any_ffmpeg, clip, no_opencv_reader, monkeypatch):
    pytest.importorskip("torch")
    from ai_model import deepfake_classifier

    # The checkpoint in the repo replaces these weights, so skip their download.
    build = deepfake_classifier.models.resnet50
    monkeypatch.setattr(deepfake_classifier.models, "resnet50", lambda weights=None, **options: build(weights=None, **options))
    monkeypatch.chdir(ROOT)
    result = deepfake_classifier.ResNetDeepfakeClassifier().predict_video(clip)
    assert result["frames_analyzed"] == 30


def test_jetson_detector_reads_a_clip(any_ffmpeg, clip, no_opencv_reader):
    pytest.importorskip("torch")
    from ai_model import jetson_inference

    seen = []

    class Engine:
        def detect(self, frame):
            seen.append(frame.shape)
            return {"is_fake": False, "confidence": 0.9}

    detector = next(
        object.__new__(item)
        for item in vars(jetson_inference).values()
        if isinstance(item, type) and hasattr(item, "detect_video")
    )
    detector.engine = Engine()
    result = detector.detect_video(clip, sample_rate=10)
    assert result["success"] is True
    assert [frame["frame_number"] for frame in result["frame_results"]] == [0, 10, 20, 30]
    assert seen == [(48, 64, 3)] * 4


@pytest.mark.parametrize("name", UPLOAD_MODULES)
def test_no_upload_module_opens_video_another_way(name):
    source = (ROOT / name).read_text(encoding="utf-8")
    assert "VideoCapture(" not in source
    assert "imageio_ffmpeg" not in source


@pytest.mark.skipif(sys.platform == "win32", reason="gevent workers run on Linux only")
def test_reads_work_on_a_gevent_worker_thread(clip):
    """The production server patches the standard library and scans on a pool thread."""
    pytest.importorskip("gevent")
    code = """
from gevent import monkey; monkey.patch_all()
import subprocess, sys
import gevent
from utils import audio_pipeline, video_decode
video_decode.version_is_accepted = lambda banner: True

def scan(path):
    gevent.sleep(0)  # Gives the thread a hub of its own, as other code there may.
    audio_pipeline.extract_audio(path)
    return video_decode.probe_video(path).frame_count, len(list(video_decode.read_frames(path, every=4)))

# gevent's own children, so that its child handling is active as well.
others = gevent.spawn(lambda: [subprocess.run(["true"]).returncode for _ in range(20)])
pool = gevent.get_hub().threadpool
pool.maxsize = 2
jobs = [pool.spawn(scan, sys.argv[1]) for _ in range(6)]
print([job.get(timeout=60) for job in jobs], others.get(timeout=60) == [0] * 20)
"""
    result = subprocess.run([sys.executable, "-c", code, clip], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert result.stdout.strip() == f"{[(FRAMES, 10)] * 6} True", result.stderr[-2000:]
