from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np
import pytest

from detector import detect_video
from detector.cpu import _read_samples, score_frames


def _write(path: Path, kind: str) -> None:
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 8, (64, 64))
    assert writer.isOpened()
    rng = np.random.default_rng(1)
    for _ in range(8):
        if kind == "flat":
            frame = np.full((64, 64, 3), 128, dtype=np.uint8)
        else:
            frame = rng.integers(0, 256, (64, 64, 3), dtype=np.uint8)
        writer.write(frame)
    writer.release()


def test_cpu_scores_flat_and_noisy_clips_differently(tmp_path: Path) -> None:
    flat = tmp_path / "flat.avi"
    noisy = tmp_path / "noisy.avi"
    _write(flat, "flat")
    _write(noisy, "noisy")

    flat_result = detect_video(str(flat), mode="cpu")
    noisy_result = detect_video(str(noisy), mode="cpu")

    assert flat_result["prediction"] in {"real", "fake"}
    assert noisy_result["prediction"] in {"real", "fake"}
    assert 0.0 <= float(flat_result["confidence"]) <= 1.0
    assert 0.0 <= float(noisy_result["confidence"]) <= 1.0
    assert flat_result != noisy_result
    assert flat_result["prediction"] == "real"
    assert noisy_result["prediction"] == "fake"


def test_cpu_missing_file_raises(tmp_path: Path) -> None:
    missing = tmp_path / "missing.avi"
    try:
        detect_video(str(missing), mode="cpu")
    except FileNotFoundError:
        return
    raise AssertionError("expected FileNotFoundError")


def test_cpu_reports_bounded_signals(tmp_path: Path) -> None:
    flat = tmp_path / "flat.avi"
    noisy = tmp_path / "noisy.avi"
    _write(flat, "flat")
    _write(noisy, "noisy")
    flat_result = detect_video(str(flat), mode="cpu")
    noisy_result = detect_video(str(noisy), mode="cpu")

    assert flat_result["model"] == "cpu-multisignal-v1"
    assert set(flat_result["signals"]) == {"texture", "motion", "temporal", "region"}
    for result in (flat_result, noisy_result):
        for value in result["signals"].values():
            assert 0.0 <= float(value) <= 1.0
    assert float(noisy_result["signals"]["texture"]) > float(flat_result["signals"]["texture"])
    assert float(noisy_result["signals"]["temporal"]) > float(flat_result["signals"]["temporal"])
    assert float(flat_result["signals"]["region"]) == 0.0


def _write_mp4(path: Path, count: int, *, uneven: bool = False) -> None:
    """Lossless H.264 clip. Frame n is gray level 2n, with a white corner."""

    with av.open(str(path), "w") as container:
        stream = container.add_stream("libx264", rate=30, options={"qp": "0"})
        codec = stream.codec_context
        codec.width, codec.height, codec.pix_fmt, codec.gop_size = 96, 64, "yuv420p", 25
        for index in range(count):
            pixels = np.full((64, 96, 3), 2 * index, dtype=np.uint8)
            pixels[:16, :16] = 255
            frame = av.VideoFrame.from_ndarray(pixels, format="bgr24")
            if uneven:  # A phone slows down in the dark: half the clip at a third of the rate.
                frame.pts = index if index < count // 2 else 3 * index - 2 * (count // 2)
                frame.time_base = Fraction(1, 30)
            container.mux(stream.encode(frame))
        container.mux(stream.encode(None))


def test_opencv_never_opens_the_upload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clip = tmp_path / "clip.mp4"
    _write_mp4(clip, 20)

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("OpenCV was asked to open an upload")

    monkeypatch.setattr(cv2, "VideoCapture", refuse)
    assert detect_video(str(clip), mode="cpu")["prediction"] in {"real", "fake"}


def test_pyav_ffmpeg_is_at_least_9_1() -> None:
    version = tuple(int(part) for part in av.ffmpeg_version_info.lstrip("n").split(".")[:2])
    assert version >= (9, 1)


@pytest.mark.parametrize("uneven", [False, True])
def test_samples_are_spread_over_the_whole_clip(tmp_path: Path, uneven: bool) -> None:
    clip = tmp_path / "clip.mp4"
    _write_mp4(clip, 120, uneven=uneven)
    with av.open(str(clip)) as container:
        every = [frame.to_ndarray(format="bgr24") for frame in container.decode(video=0)]
    assert len(every) == 120
    picked = [
        next(index for index, frame in enumerate(every) if np.array_equal(frame, sample))
        for sample in _read_samples(str(clip))
    ]
    assert picked == [0, 17, 34, 51, 68, 85, 102, 119]


@pytest.mark.parametrize("content", [b"clip-bytes", b""])
def test_unreadable_upload_raises(tmp_path: Path, content: bytes) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(content)
    with pytest.raises(av.FFmpegError):
        detect_video(str(clip), mode="cpu")


def test_cut_off_mp4_raises(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    _write_mp4(clip, 60)
    data = clip.read_bytes()
    clip.write_bytes(data[: len(data) // 2])
    with pytest.raises(av.FFmpegError):
        detect_video(str(clip), mode="cpu")


def test_playlist_posing_as_a_video_is_refused(tmp_path: Path) -> None:
    _write_mp4(tmp_path / "other.mp4", 10)
    for text in ("ffconcat version 1.0\nfile other.mp4\n", "#EXTM3U\n#EXTINF:1,\nother.mp4\n#EXT-X-ENDLIST\n"):
        fake = tmp_path / "fake.mp4"
        fake.write_text(text)
        with pytest.raises(av.FFmpegError):
            detect_video(str(fake), mode="cpu")


def test_region_cue_rises_when_a_border_is_sharper_than_the_interior() -> None:
    calm = [_skin_disc(noise_ring=False) for _ in range(4)]
    cutout = [_skin_disc(noise_ring=True) for _ in range(4)]
    calm_score = score_frames(calm)
    cutout_score = score_frames(cutout)
    assert float(cutout_score["signals"]["region"]) > float(calm_score["signals"]["region"])
    assert float(cutout_score["signals"]["region"]) > 0.5


def _skin_disc(*, noise_ring: bool) -> np.ndarray:
    """A soft skin-colored disc. The ring variant adds a noisy halo on the seam."""

    frame = np.full((96, 96, 3), (40, 90, 30), dtype=np.uint8)
    yy, xx = np.ogrid[:96, :96]
    distance = np.sqrt((yy - 48) ** 2 + (xx - 48) ** 2)
    skin = np.array([120, 160, 210], dtype=np.float32)
    alpha = np.clip((34.0 - distance) / 10.0, 0.0, 1.0)[..., None]
    mixed = frame.astype(np.float32) * (1.0 - alpha) + skin * alpha
    frame = mixed.astype(np.uint8)
    if noise_ring:
        ring = (distance > 26) & (distance <= 36)
        rng = np.random.default_rng(2)
        frame[ring] = rng.integers(0, 256, (int(ring.sum()), 3), dtype=np.uint8)
    return frame
