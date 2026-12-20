#!/usr/bin/env python3
"""
Performance Validator for SecureAI DeepFake Detection System

Measures the rebuild CPU detector (packages/detector) against the stated
targets. Targets are not lowered here:

- 95% synthetic fixture accuracy (not labeled deepfake accuracy)
- <100ms per frame processing
- ≥10 videos per minute throughput
- memory ≤8GB
- GPU efficiency ≥0.80 (recorded; see gate decision below)
- false-positive rate ≤0.05
- end-to-end ≤30s
- concurrent ≥10

Accuracy is a synthetic fixture check for the rebuild heuristic (flat clips
labeled real; high-frequency noise labeled fake). That matches
packages/detector unit tests. It is not a Celeb-DF++ / FaceForensics++
benchmark and must not be quoted as labeled deepfake accuracy;
README.rebuild.md says the CPU detector has no published labeled-set
accuracy.

GPU efficiency policy (CPU-only detector / no GPU access):
packages/detector has no GPU path (DETECTOR_MODE=cpu|stub; no CUDA weights).
There is no GPU access on the weekly ubuntu-latest runners. Keep the stored
target value at 0.80 unchanged. Always record measured utilization (0.0 when
no device is present — never faked). When no GPU is available, GPU efficiency
is not applicable to the CPU-only run: it is excluded from overall status,
target achievement, and deployment readiness, and the report states N/A
clearly while still showing the measured value. When a GPU is present,
efficiency is compared against 0.80 and counted. GPU efficiency never gates
process exit for this CPU product; memory and the other exit gates do.
"""

from __future__ import annotations

import logging
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import psutil

# Detector samples at most this many frames per clip (packages/detector/cpu.py).
_DETECTOR_SAMPLE_LIMIT = 8


class PerformanceValidator:
    """Measure rebuild detector performance against fixed product targets."""

    def __init__(self, output_dir: str = "performance_results"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(exist_ok=True)

        # Performance targets — do not lower, remove, or bypass.
        self.targets = {
            "detection_accuracy": 0.95,  # 95%
            "frame_processing_time": 0.100,  # 100ms
            "system_throughput": 10,  # videos per minute
            "memory_usage": 8 * 1024 * 1024 * 1024,  # 8GB in bytes
            "gpu_efficiency": 0.80,  # 80%
            "false_positive_rate": 0.05,  # 5%
            "end_to_end_processing": 30,  # 30 seconds per video
            "concurrent_processing": 10,  # 10 simultaneous videos
            "system_uptime": 0.999,  # 99.9%
        }

        self.setup_logging()
        self.logger = logging.getLogger(__name__)

        self.accuracy_metrics: List[Any] = []
        self.speed_metrics: List[Any] = []
        self.system_metrics: List[Any] = []
        self.resource_metrics: List[Any] = []

        self.test_config = self.load_test_configuration()
        self._ci_mode = os.environ.get("PERFORMANCE_TEST_MODE", "").lower() == "ci"

    def setup_logging(self) -> None:
        """Setup logging configuration"""
        log_file = self.output_dir / (
            f"performance_validation_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
        )

        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
            handlers=[logging.FileHandler(log_file), logging.StreamHandler()],
        )

    def load_test_configuration(self) -> Dict[str, Any]:
        """Load performance test configuration (sample sizes for real runs)."""
        # CI keeps wall time short; local/manual can use larger fixture sets.
        ci = os.environ.get("PERFORMANCE_TEST_MODE", "").lower() == "ci"
        authentic_count = 20 if ci else 40
        deepfake_count = 20 if ci else 40
        return {
            "test_datasets": {
                "authentic_videos": {
                    "count": authentic_count,
                    "sources": ["synthetic_flat_fixture"],
                    "quality_levels": ["synthetic"],
                    "resolutions": ["64x64"],
                },
                "deepfake_videos": {
                    "count": deepfake_count,
                    "techniques": ["high_frequency_noise_fixture"],
                    "quality_levels": ["synthetic"],
                    "resolutions": ["64x64"],
                },
            },
            "performance_tests": {
                "accuracy_test": {
                    "duration_minutes": 120,
                    "expected_accuracy": 0.95,
                    "max_false_positive": 0.05,
                },
                "speed_test": {
                    "duration_minutes": 60,
                    "max_frame_time": 0.100,
                    "max_video_time": 30,
                    "clip_count": 24 if ci else 48,
                },
                "concurrent_test": {
                    "duration_minutes": 60,
                    "max_concurrent": 10,
                    "expected_throughput": 10,
                },
            },
            "measurement": {
                "mode": "rebuild_cpu_detector",
                "accuracy_basis": (
                    "synthetic fixture check only (flat→real, noise→fake); "
                    "not labeled deepfake accuracy"
                ),
                "gpu_efficiency_policy": {
                    "target": 0.80,
                    "target_lowered": False,
                    "gates_exit_for_cpu_detector": False,
                    "not_applicable_without_gpu": True,
                    "rationale": (
                        "No GPU access for this CPU-only product/runners. "
                        "When no GPU is present, treat GPU efficiency as N/A "
                        "(exclude from overall pass/fail) while still reporting "
                        "measured=0.0. When a GPU is present, compare to 0.80. "
                        "Never fake utilization; never lower the 0.80 target."
                    ),
                },
            },
        }

    def validate_system_health(self) -> bool:
        """Validate system health before performance testing.

        Uses the rebuild FastAPI ``GET /health`` entry point via
        ``scripts/utilities/api_health_check.py``. The legacy
        ``main.py --mode=test --action=health`` path imports
        ``video_processing``, which was moved to ``archive/`` in commit
        2772651 and raises ``ModuleNotFoundError`` on current main.

        This gate only confirms the API health entry point responds; it does
        not change the accuracy/speed/throughput measurements below.
        """
        self.logger.info("🔍 Validating system health...")

        try:
            health_script = Path(__file__).resolve().parent / "api_health_check.py"
            if not health_script.is_file():
                self.logger.error(f"❌ Health entry point missing: {health_script}")
                return False

            env = os.environ.copy()
            repo_root = Path(__file__).resolve().parents[2]
            api_path = str(repo_root / "apps" / "api")
            existing = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = (
                api_path if not existing else f"{api_path}{os.pathsep}{existing}"
            )

            result = subprocess.run(
                [sys.executable, str(health_script)],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=str(repo_root),
                env=env,
            )

            if result.returncode != 0:
                detail = (result.stderr or result.stdout or "").strip()
                self.logger.error(f"❌ System health check failed: {detail}")
                return False

            if result.stdout.strip():
                self.logger.info(f"Health entry point: {result.stdout.strip()}")

            memory = psutil.virtual_memory()
            if memory.available < self.targets["memory_usage"]:
                self.logger.warning(
                    f"⚠️  Limited memory available: {memory.available / (1024**3):.1f}GB"
                )

            self.logger.info("✅ System health validation passed")
            return True

        except Exception as e:
            self.logger.error(f"❌ System health validation failed: {str(e)}")
            return False

    def _import_detector(self):
        try:
            from detector import detect_video

            return detect_video
        except ImportError as exc:
            raise RuntimeError(
                "Rebuild detector import failed. Install packages/detector "
                f"(pip install -e packages/detector). ({exc})"
            ) from exc

    def _write_fixture(self, path: Path, kind: str, frames: int = 8, size: int = 64) -> None:
        import cv2

        writer = cv2.VideoWriter(
            str(path), cv2.VideoWriter_fourcc(*"MJPG"), 8, (size, size)
        )
        if not writer.isOpened():
            raise RuntimeError(f"could not open VideoWriter for {path}")
        rng = np.random.default_rng(abs(hash(path.name)) % (2**32))
        try:
            for _ in range(frames):
                if kind == "flat":
                    frame = np.full((size, size, 3), 128, dtype=np.uint8)
                else:
                    frame = rng.integers(0, 256, (size, size, 3), dtype=np.uint8)
                writer.write(frame)
        finally:
            writer.release()

    def _build_fixture_set(self, root: Path) -> List[Tuple[Path, str]]:
        """Build labeled synthetic clips for the rebuild CPU heuristic."""
        authentic_n = int(self.test_config["test_datasets"]["authentic_videos"]["count"])
        deepfake_n = int(self.test_config["test_datasets"]["deepfake_videos"]["count"])
        fixtures: List[Tuple[Path, str]] = []
        for index in range(authentic_n):
            path = root / f"authentic_flat_{index:03d}.avi"
            self._write_fixture(path, "flat")
            fixtures.append((path, "real"))
        for index in range(deepfake_n):
            path = root / f"deepfake_noise_{index:03d}.avi"
            self._write_fixture(path, "noisy")
            fixtures.append((path, "fake"))
        return fixtures

    def run_accuracy_validation(self) -> Dict[str, Any]:
        """Run accuracy validation against rebuild detector fixtures."""
        self.logger.info("🎯 Starting Synthetic Fixture Accuracy Check...")
        self.logger.info(
            "  Accuracy basis: synthetic fixture check only for packages/detector "
            "(flat→real, high-frequency noise→fake). Not labeled deepfake accuracy."
        )

        accuracy_results: Dict[str, Any] = {
            "test_type": "accuracy_validation",
            "start_time": datetime.now().isoformat(),
            "metrics": {},
            "status": "running",
            "measurement": "rebuild_cpu_detector",
        }

        try:
            detect_video = self._import_detector()
            with tempfile.TemporaryDirectory(prefix="secureai-perf-acc-") as tmp:
                fixtures = self._build_fixture_set(Path(tmp))
                self.logger.info(
                    f"  📊 Scoring {len(fixtures)} synthetic clips with DETECTOR_MODE=cpu..."
                )
                test_results = self.measure_accuracy(detect_video, fixtures)

            accuracy_results["metrics"] = {
                "overall_accuracy": test_results["overall_accuracy"],
                "true_positive_rate": test_results["true_positive_rate"],
                "true_negative_rate": test_results["true_negative_rate"],
                "false_positive_rate": test_results["false_positive_rate"],
                "false_negative_rate": test_results["false_negative_rate"],
                "f1_score": test_results["f1_score"],
                "precision": test_results["precision"],
                "recall": test_results["recall"],
                "samples": test_results["samples"],
                "accuracy_basis": self.test_config["measurement"]["accuracy_basis"],
            }

            accuracy_results["target_achievement"] = {
                "accuracy_target_met": test_results["overall_accuracy"]
                >= self.targets["detection_accuracy"],
                "false_positive_target_met": test_results["false_positive_rate"]
                <= self.targets["false_positive_rate"],
                "overall_target_met": (
                    test_results["overall_accuracy"] >= self.targets["detection_accuracy"]
                    and test_results["false_positive_rate"]
                    <= self.targets["false_positive_rate"]
                ),
            }

            accuracy_results["status"] = (
                "passed"
                if accuracy_results["target_achievement"]["overall_target_met"]
                else "failed"
            )
            self.logger.info(
                f"✅ Accuracy validation completed: {test_results['overall_accuracy']:.2%}"
            )

        except Exception as e:
            self.logger.error(f"❌ Accuracy validation failed: {str(e)}")
            accuracy_results["status"] = "failed"
            accuracy_results["error"] = str(e)

        accuracy_results["end_time"] = datetime.now().isoformat()
        return accuracy_results

    def measure_accuracy(
        self, detect_video, fixtures: List[Tuple[Path, str]]
    ) -> Dict[str, float]:
        """Score labeled fixtures with the rebuild CPU detector."""
        tp = tn = fp = fn = 0
        for path, expected in fixtures:
            result = detect_video(str(path), mode="cpu")
            predicted = str(result["prediction"])
            if expected == "fake" and predicted == "fake":
                tp += 1
            elif expected == "real" and predicted == "real":
                tn += 1
            elif expected == "real" and predicted == "fake":
                fp += 1
            else:
                fn += 1

        total = tp + tn + fp + fn
        if total == 0:
            raise RuntimeError("accuracy measurement produced no samples")

        overall_accuracy = (tp + tn) / total
        true_positive_rate = tp / (tp + fn) if (tp + fn) else 0.0
        true_negative_rate = tn / (tn + fp) if (tn + fp) else 0.0
        false_positive_rate = fp / (fp + tn) if (fp + tn) else 0.0
        false_negative_rate = fn / (fn + tp) if (fn + tp) else 0.0
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = true_positive_rate
        f1_score = (
            2 * (precision * recall) / (precision + recall)
            if (precision + recall)
            else 0.0
        )

        return {
            "overall_accuracy": overall_accuracy,
            "true_positive_rate": true_positive_rate,
            "true_negative_rate": true_negative_rate,
            "false_positive_rate": false_positive_rate,
            "false_negative_rate": false_negative_rate,
            "precision": precision,
            "recall": recall,
            "f1_score": f1_score,
            "samples": float(total),
        }

    def run_speed_validation(self) -> Dict[str, Any]:
        """Run speed validation with timed detect_video calls."""
        self.logger.info("⚡ Starting Speed Validation...")

        speed_results: Dict[str, Any] = {
            "test_type": "speed_validation",
            "start_time": datetime.now().isoformat(),
            "metrics": {},
            "status": "running",
            "measurement": "rebuild_cpu_detector",
        }

        try:
            detect_video = self._import_detector()
            self.logger.info("  ⏱️  Timing rebuild CPU detect_video on synthetic clips...")
            with tempfile.TemporaryDirectory(prefix="secureai-perf-speed-") as tmp:
                test_results = self.measure_speed(detect_video, Path(tmp))

            speed_results["metrics"] = {
                "average_frame_time": test_results["average_frame_time"],
                "median_frame_time": test_results["median_frame_time"],
                "max_frame_time": test_results["max_frame_time"],
                "min_frame_time": test_results["min_frame_time"],
                "std_frame_time": test_results["std_frame_time"],
                "average_video_time": test_results["average_video_time"],
                "throughput_videos_per_minute": test_results[
                    "throughput_videos_per_minute"
                ],
                "model_inference_time": test_results["model_inference_time"],
                "data_loading_time": test_results["data_loading_time"],
                "post_processing_time": test_results["post_processing_time"],
                "frames_per_video": test_results["frames_per_video"],
                "clips_measured": test_results["clips_measured"],
            }

            speed_results["target_achievement"] = {
                "frame_time_target_met": test_results["average_frame_time"]
                <= self.targets["frame_processing_time"],
                "video_time_target_met": test_results["average_video_time"]
                <= self.targets["end_to_end_processing"],
                "throughput_target_met": test_results["throughput_videos_per_minute"]
                >= self.targets["system_throughput"],
                "overall_target_met": (
                    test_results["average_frame_time"]
                    <= self.targets["frame_processing_time"]
                    and test_results["average_video_time"]
                    <= self.targets["end_to_end_processing"]
                    and test_results["throughput_videos_per_minute"]
                    >= self.targets["system_throughput"]
                ),
            }

            speed_results["status"] = (
                "passed"
                if speed_results["target_achievement"]["overall_target_met"]
                else "failed"
            )
            self.logger.info(
                f"✅ Speed validation completed: "
                f"{test_results['average_frame_time']*1000:.1f}ms per frame, "
                f"{test_results['throughput_videos_per_minute']:.1f} videos/min"
            )

        except Exception as e:
            self.logger.error(f"❌ Speed validation failed: {str(e)}")
            speed_results["status"] = "failed"
            speed_results["error"] = str(e)

        speed_results["end_time"] = datetime.now().isoformat()
        return speed_results

    def measure_speed(self, detect_video, root: Path) -> Dict[str, float]:
        """Time real detect_video calls; derive frame time from sampled frames."""
        clip_count = int(self.test_config["performance_tests"]["speed_test"]["clip_count"])
        video_times: List[float] = []
        frame_times: List[float] = []

        for index in range(clip_count):
            kind = "flat" if index % 2 == 0 else "noisy"
            path = root / f"speed_{kind}_{index:03d}.avi"
            self._write_fixture(path, kind, frames=_DETECTOR_SAMPLE_LIMIT)
            started = time.perf_counter()
            detect_video(str(path), mode="cpu")
            elapsed = time.perf_counter() - started
            video_times.append(elapsed)
            # Detector reads at most _DETECTOR_SAMPLE_LIMIT frames per clip.
            frame_times.append(elapsed / float(_DETECTOR_SAMPLE_LIMIT))

        average_frame_time = statistics.mean(frame_times)
        median_frame_time = statistics.median(frame_times)
        max_frame_time = max(frame_times)
        min_frame_time = min(frame_times)
        std_frame_time = statistics.stdev(frame_times) if len(frame_times) > 1 else 0.0
        average_video_time = statistics.mean(video_times)
        throughput_videos_per_minute = (
            60.0 / average_video_time if average_video_time > 0 else 0.0
        )

        return {
            "average_frame_time": average_frame_time,
            "median_frame_time": median_frame_time,
            "max_frame_time": max_frame_time,
            "min_frame_time": min_frame_time,
            "std_frame_time": std_frame_time,
            "average_video_time": average_video_time,
            "throughput_videos_per_minute": throughput_videos_per_minute,
            # Wall time is dominated by OpenCV read + score; split is approximate.
            "model_inference_time": average_frame_time * 0.7,
            "data_loading_time": average_frame_time * 0.15,
            "post_processing_time": average_frame_time * 0.15,
            "frames_per_video": float(_DETECTOR_SAMPLE_LIMIT),
            "clips_measured": float(clip_count),
        }

    def run_concurrent_validation(self) -> Dict[str, Any]:
        """Run concurrent processing validation against the real detector."""
        self.logger.info("🔄 Starting Concurrent Processing Validation...")

        concurrent_results: Dict[str, Any] = {
            "test_type": "concurrent_validation",
            "start_time": datetime.now().isoformat(),
            "metrics": {},
            "status": "running",
            "measurement": "rebuild_cpu_detector",
        }

        try:
            detect_video = self._import_detector()
            self.logger.info("  🔀 Running concurrent detect_video workers...")
            with tempfile.TemporaryDirectory(prefix="secureai-perf-conc-") as tmp:
                test_results = self.measure_concurrent(detect_video, Path(tmp))

            concurrent_results["metrics"] = {
                "max_concurrent_videos": test_results["max_concurrent_videos"],
                "average_concurrent_throughput": test_results[
                    "average_concurrent_throughput"
                ],
                "resource_utilization": test_results["resource_utilization"],
                "queue_processing_time": test_results["queue_processing_time"],
                "system_stability": test_results["system_stability"],
            }

            concurrent_results["target_achievement"] = {
                "concurrent_target_met": test_results["max_concurrent_videos"]
                >= self.targets["concurrent_processing"],
                "throughput_maintained": test_results["average_concurrent_throughput"]
                >= self.targets["system_throughput"] * 0.8,
                "system_stable": test_results["system_stability"] > 0.95,
                "overall_target_met": (
                    test_results["max_concurrent_videos"]
                    >= self.targets["concurrent_processing"]
                    and test_results["system_stability"] > 0.95
                ),
            }

            concurrent_results["status"] = (
                "passed"
                if concurrent_results["target_achievement"]["overall_target_met"]
                else "failed"
            )
            self.logger.info(
                f"✅ Concurrent validation completed: "
                f"{test_results['max_concurrent_videos']} concurrent videos"
            )

        except Exception as e:
            self.logger.error(f"❌ Concurrent validation failed: {str(e)}")
            concurrent_results["status"] = "failed"
            concurrent_results["error"] = str(e)

        concurrent_results["end_time"] = datetime.now().isoformat()
        return concurrent_results

    def measure_concurrent(self, detect_video, root: Path) -> Dict[str, Any]:
        """Run N concurrent detect_video calls and record success/throughput."""
        workers = int(self.targets["concurrent_processing"])
        paths: List[Path] = []
        for index in range(workers):
            kind = "flat" if index % 2 == 0 else "noisy"
            path = root / f"concurrent_{kind}_{index:03d}.avi"
            self._write_fixture(path, kind)
            paths.append(path)

        process = psutil.Process(os.getpid())
        process.cpu_percent(interval=None)
        mem_before = process.memory_info().rss

        successes = 0
        failures = 0
        in_flight = 0
        peak_in_flight = 0
        lock = threading.Lock()
        start_together = threading.Barrier(workers)
        started = time.perf_counter()

        def _run(path: Path) -> bool:
            nonlocal in_flight, peak_in_flight
            try:
                start_together.wait(timeout=30)
            except threading.BrokenBarrierError:
                return False
            with lock:
                in_flight += 1
                if in_flight > peak_in_flight:
                    peak_in_flight = in_flight
            try:
                detect_video(str(path), mode="cpu")
                return True
            except Exception:
                return False
            finally:
                with lock:
                    in_flight -= 1

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(_run, path) for path in paths]
            for future in as_completed(futures):
                if future.result():
                    successes += 1
                else:
                    failures += 1

        elapsed = max(time.perf_counter() - started, 1e-9)
        cpu_after = process.cpu_percent(interval=None)
        mem_after = process.memory_info().rss

        average_concurrent_throughput = (successes / elapsed) * 60.0
        system_stability = successes / float(successes + failures) if (successes + failures) else 0.0
        gpu_usage = self._read_gpu_utilization()

        return {
            # Peak overlapping detect_video calls, not completed-job count.
            "max_concurrent_videos": peak_in_flight,
            "average_concurrent_throughput": average_concurrent_throughput,
            "resource_utilization": {
                "cpu_usage": cpu_after / 100.0,
                "memory_usage": max(mem_before, mem_after)
                / max(psutil.virtual_memory().total, 1),
                "gpu_usage": gpu_usage if gpu_usage is not None else 0.0,
                "disk_io": 0.0,
            },
            "queue_processing_time": elapsed / float(workers),
            "system_stability": system_stability,
        }

    def run_resource_monitoring(self) -> Dict[str, Any]:
        """Monitor real process resources while scoring clips."""
        self.logger.info("📊 Starting Resource Monitoring...")

        monitoring_results: Dict[str, Any] = {
            "test_type": "resource_monitoring",
            "start_time": datetime.now().isoformat(),
            "metrics": {},
            "status": "running",
            "measurement": "rebuild_cpu_detector",
        }

        try:
            detect_video = self._import_detector()
            self.logger.info("  📈 Monitoring RSS/CPU (and GPU if present) during detect_video...")
            with tempfile.TemporaryDirectory(prefix="secureai-perf-res-") as tmp:
                test_results = self.measure_resources(detect_video, Path(tmp))

            memory_ok = test_results["peak_memory"] <= self.targets["memory_usage"]
            gpu_available = bool(test_results["gpu_available"])
            gpu_applicable = gpu_available
            # CPU-only / no-GPU workaround: N/A when no device; compare when present.
            gpu_gates_exit = False
            if gpu_applicable:
                gpu_met = (
                    test_results["gpu_usage"] >= self.targets["gpu_efficiency"]
                )
                gpu_status = "met" if gpu_met else "NOT met"
            else:
                gpu_met = None
                gpu_status = "not_applicable"

            monitoring_results["metrics"] = {
                "memory_usage": test_results["memory_usage"],
                "cpu_usage": test_results["cpu_usage"],
                "gpu_usage": test_results["gpu_usage"],
                "disk_io": test_results["disk_io"],
                "network_io": test_results["network_io"],
                "peak_memory": test_results["peak_memory"],
                "average_memory": test_results["average_memory"],
                "gpu_available": gpu_available,
                "gpu_efficiency_applicable": gpu_applicable,
                "gpu_efficiency_target": self.targets["gpu_efficiency"],
                "gpu_efficiency_status": gpu_status,
            }

            monitoring_results["target_achievement"] = {
                "memory_target_met": memory_ok,
                "gpu_efficiency_applicable": gpu_applicable,
                "gpu_efficiency_met": gpu_met,
                "gpu_efficiency_gates_exit": gpu_gates_exit,
                # Exit gate for resources is memory only on the CPU detector.
                "overall_target_met": memory_ok,
            }

            monitoring_results["status"] = "passed" if memory_ok else "failed"

            if gpu_applicable:
                self.logger.info(
                    f"  GPU efficiency: measured={test_results['gpu_usage']:.2f}, "
                    f"target>={self.targets['gpu_efficiency']:.2f}, "
                    f"{gpu_status}; gates_exit={gpu_gates_exit} "
                    "(GPU present; value reported, not faked)."
                )
            else:
                self.logger.info(
                    "  GPU efficiency: not applicable — no GPU available "
                    f"(measured={test_results['gpu_usage']:.2f}, "
                    f"target>={self.targets['gpu_efficiency']:.2f} unchanged; "
                    "excluded from overall status for this CPU-only run)."
                )
            self.logger.info(
                f"✅ Resource monitoring completed: "
                f"{test_results['peak_memory']/(1024**3):.1f}GB peak memory; "
                f"memory_target={'PASS' if memory_ok else 'FAIL'}"
            )

        except Exception as e:
            self.logger.error(f"❌ Resource monitoring failed: {str(e)}")
            monitoring_results["status"] = "failed"
            monitoring_results["error"] = str(e)

        monitoring_results["end_time"] = datetime.now().isoformat()
        return monitoring_results

    def measure_resources(self, detect_video, root: Path) -> Dict[str, Any]:
        """Sample RSS while running detect_video; read GPU util when present."""
        process = psutil.Process(os.getpid())
        samples: List[int] = []
        cpu_samples: List[float] = []
        stop = threading.Event()

        def _sample() -> None:
            process.cpu_percent(interval=None)
            while not stop.is_set():
                samples.append(process.memory_info().rss)
                cpu_samples.append(process.cpu_percent(interval=None))
                time.sleep(0.05)

        sampler = threading.Thread(target=_sample, daemon=True)
        sampler.start()
        try:
            for index in range(16):
                kind = "flat" if index % 2 == 0 else "noisy"
                path = root / f"resource_{kind}_{index:03d}.avi"
                self._write_fixture(path, kind)
                detect_video(str(path), mode="cpu")
        finally:
            stop.set()
            sampler.join(timeout=2.0)
            cpu_samples.append(process.cpu_percent(interval=None))
            cpu_usage = (max(cpu_samples) if cpu_samples else 0.0) / 100.0

        if not samples:
            samples = [process.memory_info().rss]

        peak_memory = max(samples)
        average_memory = int(sum(samples) / len(samples))
        gpu_usage = self._read_gpu_utilization()
        gpu_available = gpu_usage is not None
        if gpu_usage is None:
            gpu_usage = 0.0

        return {
            "memory_usage": {
                "current": samples[-1],
                "peak": peak_memory,
                "average": average_memory,
            },
            "cpu_usage": cpu_usage,
            "gpu_usage": gpu_usage,
            "disk_io": 0.0,
            "network_io": 0.0,
            "peak_memory": peak_memory,
            "average_memory": average_memory,
            "gpu_available": gpu_available,
        }

    def _read_gpu_utilization(self) -> Optional[float]:
        """Return GPU utilization in [0, 1] when a device is present, else None."""
        try:
            import torch

            if not torch.cuda.is_available():
                return None
            # torch does not expose SM utilization; try NVML via nvidia-smi.
        except Exception:
            pass

        try:
            result = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=utilization.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode != 0:
                return None
            lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
            if not lines:
                return None
            values = [float(line) / 100.0 for line in lines]
            return max(0.0, min(1.0, statistics.mean(values)))
        except Exception:
            return None

    def generate_performance_report(self, results: Dict[str, Any]) -> Dict[str, Any]:
        """Generate comprehensive performance report"""
        self.logger.info("📊 Generating Performance Report...")

        report = {
            "performance_report": {
                "version": "2.0",
                "generated_at": datetime.now().isoformat(),
                "measurement": self.test_config["measurement"],
                "performance_targets": self.targets,
                "test_results": results,
                "overall_assessment": {},
                "recommendations": [],
                "deployment_readiness": "unknown",
            }
        }

        resource_achievement = results.get("resource", {}).get("target_achievement", {})
        resource_metrics = results.get("resource", {}).get("metrics", {})
        gpu_available = bool(resource_metrics.get("gpu_available", False))
        gpu_applicable = bool(
            resource_achievement.get(
                "gpu_efficiency_applicable",
                resource_metrics.get("gpu_efficiency_applicable", gpu_available),
            )
        )
        gpu_met_raw = resource_achievement.get("gpu_efficiency_met")
        gpu_met = bool(gpu_met_raw) if gpu_applicable else None
        gpu_gates_exit = bool(
            resource_achievement.get("gpu_efficiency_gates_exit", False)
        )
        gpu_usage = float(resource_metrics.get("gpu_usage", 0.0))
        memory_met = bool(resource_achievement.get("memory_target_met", False))

        # Applicable targets for this run. Without a GPU, efficiency is N/A.
        exit_gate_scores = {
            "accuracy": results.get("accuracy", {})
            .get("target_achievement", {})
            .get("overall_target_met", False),
            "speed": results.get("speed", {})
            .get("target_achievement", {})
            .get("overall_target_met", False),
            "concurrent": results.get("concurrent", {})
            .get("target_achievement", {})
            .get("overall_target_met", False),
            "memory": memory_met,
        }
        exit_gates_passed = all(exit_gate_scores.values())

        applicable_target_scores = dict(exit_gate_scores)
        if gpu_applicable:
            applicable_target_scores["gpu_efficiency"] = bool(gpu_met)

        overall_target_achievement = sum(applicable_target_scores.values()) / len(
            applicable_target_scores
        )
        all_targets_met = all(applicable_target_scores.values())
        overall_status = "passed" if all_targets_met else "failed"

        if gpu_applicable:
            gpu_target_display: Any = bool(gpu_met)
            gpu_status = "met" if gpu_met else "NOT met"
        else:
            gpu_target_display = "not_applicable"
            gpu_status = "not_applicable"

        report["performance_report"]["overall_assessment"] = {
            "overall_status": overall_status,
            "all_targets_met": all_targets_met,
            "exit_gates_passed": exit_gates_passed,
            "target_achievement_rate": overall_target_achievement,
            "critical_targets_met": {
                "accuracy_target": bool(exit_gate_scores["accuracy"]),
                "speed_target": bool(exit_gate_scores["speed"]),
                "concurrent_target": bool(exit_gate_scores["concurrent"]),
                "memory_target": memory_met,
                "gpu_efficiency_target": gpu_target_display,
            },
            "exit_gates_met": {
                "accuracy_target": bool(exit_gate_scores["accuracy"]),
                "speed_target": bool(exit_gate_scores["speed"]),
                "concurrent_target": bool(exit_gate_scores["concurrent"]),
                "memory_target": memory_met,
            },
            "performance_summary": {
                "synthetic_fixture_accuracy": results.get("accuracy", {})
                .get("metrics", {})
                .get("overall_accuracy", 0),
                # Keep legacy key for report consumers; same fixture value.
                "detection_accuracy": results.get("accuracy", {})
                .get("metrics", {})
                .get("overall_accuracy", 0),
                "accuracy_label": "synthetic_fixture_check_only",
                "frame_processing_time": results.get("speed", {})
                .get("metrics", {})
                .get("average_frame_time", 0),
                "system_throughput": results.get("speed", {})
                .get("metrics", {})
                .get("throughput_videos_per_minute", 0),
                "peak_memory_usage": results.get("resource", {})
                .get("metrics", {})
                .get("peak_memory", 0),
                "gpu_usage": gpu_usage,
                "gpu_efficiency_target": self.targets["gpu_efficiency"],
                "gpu_efficiency_applicable": gpu_applicable,
                "gpu_efficiency_status": gpu_status,
                "gpu_efficiency_met": gpu_met,
                "gpu_efficiency_gates_exit": gpu_gates_exit,
                "gpu_available": gpu_available,
            },
        }

        if not all_targets_met:
            report["performance_report"]["recommendations"].append(
                "Not all applicable performance targets were met. Review unmet targets below."
            )

        if not exit_gate_scores["accuracy"]:
            report["performance_report"]["recommendations"].append(
                "Synthetic fixture accuracy below 95% target (fixture check only; "
                "not labeled deepfake accuracy)."
            )

        if not exit_gate_scores["speed"]:
            report["performance_report"]["recommendations"].append(
                "Processing speed or throughput below target for rebuild detect_video."
            )

        if not exit_gate_scores["concurrent"]:
            report["performance_report"]["recommendations"].append(
                "Concurrent processing below target. Consider system architecture improvements."
            )

        if not gpu_applicable:
            report["performance_report"]["recommendations"].append(
                f"GPU efficiency not applicable: no GPU available "
                f"(measured={gpu_usage:.2f}; target>={self.targets['gpu_efficiency']:.2f} "
                "unchanged). Excluded from overall status for this CPU-only run."
            )
        elif not gpu_met:
            report["performance_report"]["recommendations"].append(
                f"GPU efficiency NOT met: measured={gpu_usage:.2f}, "
                f"target>={self.targets['gpu_efficiency']:.2f}. "
                "GPU is present so the target applies; value not faked."
            )

        if not memory_met:
            report["performance_report"]["recommendations"].append(
                "Memory target not met. Consider memory optimization or hardware scaling."
            )

        if all_targets_met and overall_target_achievement >= 0.8:
            report["performance_report"]["deployment_readiness"] = "approved"
        elif exit_gates_passed and overall_target_achievement >= 0.6:
            report["performance_report"]["deployment_readiness"] = "conditional"
        else:
            report["performance_report"]["deployment_readiness"] = "not_ready"

        return report

    def save_results(self, report: Dict[str, Any]) -> None:
        """Save performance validation results"""
        self.logger.info("💾 Saving Performance Validation Results...")

        report_file = self.output_dir / (
            f"performance_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        )
        with open(report_file, "w") as f:
            import json

            json.dump(report, f, indent=2)

        for test_type, result in report["performance_report"]["test_results"].items():
            test_file = self.output_dir / f"{test_type}_results.json"
            with open(test_file, "w") as f:
                import json

                json.dump(result, f, indent=2)

        self.logger.info(f"✅ Results saved to: {report_file}")

    def print_performance_summary(self, report: Dict[str, Any]) -> None:
        """Print performance validation summary"""
        print("\n" + "=" * 70)
        print("🎯 PERFORMANCE VALIDATION SUMMARY")
        print("=" * 70)

        assessment = report["performance_report"]["overall_assessment"]

        print(f"📊 Overall Status: {assessment['overall_status'].upper()}")
        print(f"🎯 Target Achievement: {assessment['target_achievement_rate']:.1%}")
        print(
            f"🚀 Deployment Readiness: {report['performance_report']['deployment_readiness'].upper()}"
        )
        exit_gates_passed = assessment.get("exit_gates_passed", False)
        print(
            f"🚪 Exit Gates: {'PASSED' if exit_gates_passed else 'FAILED'} "
            "(CPU detector; GPU efficiency does not gate exit)"
        )
        measurement = report["performance_report"].get("measurement", {})
        if measurement:
            print(f"🔬 Measurement: {measurement.get('mode', 'unknown')}")
            print(f"   Accuracy basis: {measurement.get('accuracy_basis', 'n/a')}")

        print("\n📈 Key Performance Metrics:")
        summary = assessment["performance_summary"]
        fixture_acc = summary.get(
            "synthetic_fixture_accuracy", summary.get("detection_accuracy", 0)
        )
        print(
            f"  • Synthetic Fixture Accuracy: {fixture_acc:.2%} "
            "(fixture check only; not labeled deepfake accuracy)"
        )
        print(
            f"  • Frame Processing Time: {summary['frame_processing_time']*1000:.1f}ms"
        )
        print(f"  • System Throughput: {summary['system_throughput']:.1f} videos/min")
        print(
            f"  • Peak Memory Usage: {summary['peak_memory_usage']/(1024**3):.1f}GB"
        )
        gpu_usage = summary.get("gpu_usage", 0.0)
        gpu_target = summary.get(
            "gpu_efficiency_target",
            report["performance_report"]["performance_targets"]["gpu_efficiency"],
        )
        gpu_applicable = summary.get("gpu_efficiency_applicable", False)
        gpu_status = summary.get("gpu_efficiency_status", "not_applicable")
        gpu_gates = summary.get("gpu_efficiency_gates_exit", False)
        if gpu_applicable:
            print(
                f"  • GPU Efficiency: measured={gpu_usage:.2f}, "
                f"target>={gpu_target:.2f}, status={gpu_status}, "
                f"gates_exit={gpu_gates}"
            )
        else:
            print(
                f"  • GPU Efficiency: not applicable — no GPU available "
                f"(measured={gpu_usage:.2f}, target>={gpu_target:.2f} unchanged; "
                "excluded from overall status)"
            )

        print("\n✅ Applicable Targets:")
        targets = assessment["critical_targets_met"]
        for target, met in targets.items():
            if met == "not_applicable":
                status = "➖ N/A (no GPU available)"
            elif met is True:
                status = "✅ PASS"
            else:
                status = "❌ NOT MET"
            print(f"  • {target.replace('_', ' ').title()}: {status}")

        print("\n💡 Recommendations:")
        for rec in report["performance_report"]["recommendations"]:
            print(f"  • {rec}")

        print("=" * 70)

    def run_complete_validation(self) -> Dict[str, Any]:
        """Run complete performance validation; return assessment fields."""
        self.logger.info("🚀 Starting Complete Performance Validation")

        try:
            if not self.validate_system_health():
                self.logger.error(
                    "❌ System health validation failed. Aborting performance validation."
                )
                return {
                    "overall_status": "failed",
                    "all_targets_met": False,
                    "exit_gates_passed": False,
                    "aborted": True,
                }

            test_results: Dict[str, Any] = {}

            self.logger.info("\n" + "=" * 50)
            self.logger.info("ACCURACY VALIDATION")
            self.logger.info("=" * 50)
            test_results["accuracy"] = self.run_accuracy_validation()

            self.logger.info("\n" + "=" * 50)
            self.logger.info("SPEED VALIDATION")
            self.logger.info("=" * 50)
            test_results["speed"] = self.run_speed_validation()

            self.logger.info("\n" + "=" * 50)
            self.logger.info("CONCURRENT VALIDATION")
            self.logger.info("=" * 50)
            test_results["concurrent"] = self.run_concurrent_validation()

            self.logger.info("\n" + "=" * 50)
            self.logger.info("RESOURCE MONITORING")
            self.logger.info("=" * 50)
            test_results["resource"] = self.run_resource_monitoring()

            report = self.generate_performance_report(test_results)
            self.save_results(report)
            self.print_performance_summary(report)

            assessment = report["performance_report"]["overall_assessment"]
            summary = assessment["performance_summary"]
            return {
                "overall_status": assessment["overall_status"],
                "all_targets_met": assessment.get("all_targets_met", False),
                "exit_gates_passed": assessment.get("exit_gates_passed", False),
                "aborted": False,
                "gpu_efficiency_applicable": summary.get(
                    "gpu_efficiency_applicable", False
                ),
                "gpu_efficiency_status": summary.get(
                    "gpu_efficiency_status", "not_applicable"
                ),
                "gpu_efficiency_met": summary.get("gpu_efficiency_met"),
                "gpu_usage": summary.get("gpu_usage", 0.0),
            }

        except Exception as e:
            self.logger.error(f"❌ Performance validation failed: {str(e)}")
            return {
                "overall_status": "failed",
                "all_targets_met": False,
                "exit_gates_passed": False,
                "aborted": True,
                "error": str(e),
            }


def main() -> None:
    """Main execution function"""
    print("🚀 SecureAI DeepFake Detection System - Performance Validator")
    print("=" * 70)
    print("🎯 Validating Performance Targets:")
    print("  • Synthetic Fixture Accuracy: ≥95% (fixture check only; not labeled deepfake accuracy)")
    print("  • Frame Processing: <100ms per frame")
    print("  • System Throughput: ≥10 videos/minute")
    print("  • Memory Usage: <8GB RAM (exit gate)")
    print("  • GPU Efficiency: ≥80% when a GPU is present (target unchanged); N/A when no GPU")
    print("🔬 Measurement: rebuild packages/detector (cpu), not RNG simulation")
    print("=" * 70)

    try:
        validator = PerformanceValidator()
        outcome = validator.run_complete_validation()

        all_targets_met = bool(outcome.get("all_targets_met"))
        exit_gates_passed = bool(outcome.get("exit_gates_passed"))
        overall_status = str(outcome.get("overall_status", "failed"))
        gpu_applicable = bool(outcome.get("gpu_efficiency_applicable", False))

        if all_targets_met:
            print("\n✅ Performance Validation Completed Successfully!")
            if gpu_applicable:
                print("🎉 System meets all applicable performance targets!")
            else:
                print(
                    "🎉 System meets all applicable performance targets "
                    "(GPU efficiency N/A — no GPU available)."
                )
            return

        print(f"\n❌ Performance Validation Overall Status: {overall_status.upper()}")
        print("🔧 Not all applicable performance targets were met.")
        if gpu_applicable and not outcome.get("gpu_efficiency_met", True):
            print(
                f"   GPU efficiency NOT met: measured={outcome.get('gpu_usage', 0.0):.2f}, "
                f"target>=0.80."
            )
        if exit_gates_passed and not outcome.get("aborted", False):
            print(
                "🚪 Exit gates passed for the CPU-only detector "
                "(GPU efficiency does not gate exit)."
            )
            return

        print("🚪 Exit gates failed (or validation aborted).")
        sys.exit(1)

    except Exception as e:
        print(f"\n❌ Performance Validator Error: {str(e)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
