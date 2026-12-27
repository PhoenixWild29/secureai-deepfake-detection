"""
Read uploaded videos with the system ffmpeg, in a separate process.

OpenCV only ever sees finished pixels. The Docker image installs ffmpeg from
Debian, so its updates arrive with a normal image rebuild.

    python -m utils.video_decode    # check the installed ffmpeg and ffprobe
"""

import importlib
import importlib.util
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from functools import lru_cache
from types import ModuleType
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

import numpy as np

# Oldest release of each branch this app accepts. Anything from 9.1 on is fine.
_MIN_PATCH = {(5, 1): 11, (6, 1): 7, (7, 1): 6, (8, 0): 4, (8, 1): 4, (9, 0): 3}
_MIN_BRANCH = (9, 1)

# Read local files only, and only as these kinds of video.
_INPUT_OPTIONS = [
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "mov,mp4,matroska,webm,avi,mpeg,mpegts,mpegvideo,flv,asf,ogg",
]
_PROBE_TIMEOUT_SEC = 60
# CPU seconds, over all threads. Stops a file that never finishes.
_DECODE_CPU_LIMIT_SEC = 3600


def _without_gevent(name: str) -> ModuleType:
    """A copy of a standard module as it was before gevent patched it."""
    module = importlib.import_module(name)
    plain = ModuleType(name)
    vars(plain).update(vars(module))
    monkey = sys.modules.get("gevent.monkey")
    if monkey is not None:
        for item in dir(module):
            if monkey.is_object_patched(name, item):
                setattr(plain, item, monkey.get_original(name, item))
    return plain


def _plain_subprocess() -> Any:
    """A private copy of the subprocess module that gevent has not patched.

    The server scans on gevent's thread pool. gevent's own subprocess cannot
    start a program there, and its os.close() leaves pipes open there. Read
    output directly: run() and communicate() still go through gevent.
    """
    spec = importlib.util.find_spec("subprocess")
    if spec is None or spec.loader is None:
        raise ImportError("subprocess")
    module: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("os", "threading", "time"):
        setattr(module, name, _without_gevent(name))
    return module


_subprocess = _plain_subprocess()


class VideoDecodeError(ValueError):
    """The video could not be read."""


class FfmpegVersionError(RuntimeError):
    """ffmpeg is missing or older than this app accepts."""


@dataclass(frozen=True)
class VideoInfo:
    frame_count: int
    fps: float


def version_is_accepted(banner: str) -> bool:
    """True when the first line of `ffmpeg -version` names an accepted release."""
    match = re.match(r"ff(?:mpeg|probe) version n?(\d+)\.(\d+)(?:\.(\d+))?", banner)
    if not match:
        return False
    branch = (int(match.group(1)), int(match.group(2)))
    if branch >= _MIN_BRANCH:
        return True
    return branch in _MIN_PATCH and int(match.group(3) or 0) >= _MIN_PATCH[branch]


@lru_cache(maxsize=None)
def find_tool(name: str) -> str:
    """Path of ffmpeg or ffprobe. Refuses a version this app does not accept."""
    path = shutil.which(name)
    if not path:
        raise FfmpegVersionError(f"{name} is not installed")
    try:
        _, output = run_tool([path, "-version"], _PROBE_TIMEOUT_SEC)
    except (OSError, TimeoutError) as exc:
        raise FfmpegVersionError(f"{name} does not run") from exc
    banner = (output.decode("utf-8", "replace").splitlines() or ["no version reported"])[0]
    if not version_is_accepted(banner):
        raise FfmpegVersionError(f"{name} needs an update before it can read uploads ({banner[:80]})")
    return path


def child_env() -> Dict[str, str]:
    """Environment for ffmpeg: no database URL, API key or other app setting."""
    return {name: os.environ[name] for name in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR") if name in os.environ}


def start_tool(args: List[str]) -> Any:
    """Start ffmpeg or ffprobe with its output on a pipe and nothing else shared."""
    quiet = _subprocess.DEVNULL
    return _subprocess.Popen(args, stdin=quiet, stdout=_subprocess.PIPE, stderr=quiet, env=child_env())  # nosec B603


def run_tool(args: List[str], timeout: float) -> Tuple[int, bytes]:
    """Exit code and output, for a tool that prints less than a pipe holds (64 KB)."""
    process = start_tool(args)
    try:
        code = process.wait(timeout=timeout)
        return code, process.stdout.read()
    except _subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"no result after {timeout:.0f} seconds") from exc
    finally:
        process.kill()
        process.stdout.close()
        process.wait()


def input_args(video_path: str) -> List[str]:
    """Options that open a local video. The prefix keeps odd file names from being read as options or URLs."""
    return [*_INPUT_OPTIONS, "-i", "file:" + os.path.abspath(video_path)]


def probe_video(video_path: str) -> VideoInfo:
    """Frame count and frame rate, worked out the way cv2.VideoCapture does."""
    entries = "stream=nb_frames,r_frame_rate,avg_frame_rate,duration:format=duration"
    cmd = [find_tool("ffprobe"), "-v", "error", "-select_streams", "V:0", "-show_entries", entries, "-of", "json"]
    try:
        code, output = run_tool(cmd + input_args(video_path), _PROBE_TIMEOUT_SEC)
        data = json.loads(output or b"{}")
    except (TimeoutError, ValueError) as exc:
        raise VideoDecodeError("Could not open video file") from exc
    if code != 0 or not data.get("streams"):
        raise VideoDecodeError("Could not open video file")
    stream = data["streams"][0]
    fps = _frame_rate(stream)
    count = int(_number(stream.get("nb_frames")))
    if count <= 0:
        duration = _number(data.get("format", {}).get("duration")) or _number(stream.get("duration"))
        count = int(duration * fps + 0.5)
    return VideoInfo(frame_count=max(count, 0), fps=fps)


def read_frames(
    video_path: str, every: int = 1, first: int = 0, limit: Optional[int] = None
) -> Iterator[Tuple[int, np.ndarray]]:
    """Yield (index, BGR pixels) for frame `first` and each `every`-th frame after it."""
    every = max(1, int(every))
    first = int(first)
    wanted = f"gte(n\\,{first})*not(mod(n-{first}\\,{every}))"
    for position, frame in enumerate(_decode(video_path, wanted, limit)):
        yield first + position * every, frame


def read_frames_at(video_path: str, indices: Iterable[int]) -> Iterator[Tuple[int, np.ndarray]]:
    """Yield (index, BGR pixels) for the given frames, in order."""
    ordered = sorted({int(index) for index in indices})
    if not ordered:
        return
    wanted = "+".join(f"eq(n\\,{index})" for index in ordered)
    yield from zip(ordered, _decode(video_path, wanted, len(ordered)))


def _decode(video_path: str, wanted: str, limit: Optional[int]) -> Iterator[np.ndarray]:
    cmd = [find_tool("ffmpeg"), "-nostdin", "-v", "error", "-timelimit", str(_DECODE_CPU_LIMIT_SEC)]
    cmd += input_args(video_path)
    cmd += ["-map", "0:V:0", "-an", "-sn", "-dn", "-vf", f"select='{wanted}'", "-fps_mode", "passthrough"]
    if limit is not None:
        cmd += ["-frames:v", str(int(limit))]
    # PPM puts the size in front of each frame, after any phone rotation.
    cmd += ["-c:v", "ppm", "-pix_fmt", "rgb24", "-f", "image2pipe", "pipe:1"]
    process = start_tool(cmd)
    try:
        while True:
            frame = _read_ppm(process.stdout)
            if frame is None:
                return
            yield frame
    finally:
        process.kill()
        process.stdout.close()
        process.wait()


def _read_ppm(stream) -> Optional[np.ndarray]:
    """One frame as BGR pixels, or None at the end or on a frame that was cut short."""
    if stream.readline() != b"P6\n":
        return None
    width, height = (int(part) for part in stream.readline().split())
    stream.readline()  # The highest pixel value, always 255 for rgb24.
    size = width * height * 3
    pixels = _read_exactly(stream, size)
    if len(pixels) < size:
        return None
    rgb = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, 3)
    return np.ascontiguousarray(rgb[:, :, ::-1])


def _read_exactly(stream, size: int) -> bytes:
    parts = []
    while size > 0:
        part = stream.read(size)
        if not part:
            break
        parts.append(part)
        size -= len(part)
    return b"".join(parts)


def _frame_rate(stream: dict) -> float:
    real = _number(stream.get("r_frame_rate"))
    average = _number(stream.get("avg_frame_rate"))
    if real <= 0:
        return average
    # FFmpeg's own rule for clips whose nominal rate is far from the real one.
    if 0 < average and real < 70 and abs(1.0 - average / real) > 0.1:
        return average
    return real


def _number(value: Optional[str]) -> float:
    """A number or a fraction like 30000/1001. 0 when it is missing."""
    try:
        top, _, bottom = str(value).partition("/")
        return float(top) / float(bottom or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def main() -> int:
    for name in ("ffmpeg", "ffprobe"):
        try:
            print(f"{name} OK: {find_tool(name)}")
        except FfmpegVersionError as exc:
            print(exc, file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
