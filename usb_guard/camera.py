"""Cross-platform silent webcam photo capture (ffmpeg / OpenCV / fswebcam)."""

from __future__ import annotations

import platform
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

from .config import CAPTURES_DIR, ensure_dirs


def _build_output_path(prefix: str = "intruder") -> Path:
    ensure_dirs()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    return CAPTURES_DIR / f"{prefix}_{stamp}.jpg"


def _capture_with_opencv(output_path: Path, camera_index: int = 0) -> bool:
    try:
        import cv2  # type: ignore
    except ImportError:
        return False

    backend = cv2.CAP_DSHOW if platform.system().lower() == "windows" else cv2.CAP_ANY
    cap = cv2.VideoCapture(camera_index, backend)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(camera_index)
    if not cap.isOpened():
        cap.release()
        return False

    try:
        # Grab a few warmup frames so auto-exposure adjusts and image is not black
        frame = None
        for _ in range(6):
            ok, img = cap.read()
            if ok and img is not None:
                frame = img
            time.sleep(0.05)
        if frame is None:
            return False
        return bool(cv2.imwrite(str(output_path), frame))
    finally:
        cap.release()


def _capture_with_ffmpeg_linux(output_path: Path, device: str = "/dev/video0") -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not Path(device).exists():
        return False

    # Warm up camera for ~0.6s so auto-exposure and white balance stabilize
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "video4linux2",
        "-i",
        device,
        "-ss",
        "00:00:00.6",
        "-frames:v",
        "1",
        "-q:v",
        "2",
        str(output_path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=8)
        if proc.returncode == 0 and output_path.exists() and output_path.stat().st_size > 1000:
            return True
    except Exception:
        pass

    # Fallback: simpler single-frame grab without select filter
    simple_cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "video4linux2",
        "-i",
        device,
        "-frames:v",
        "1",
        str(output_path),
    ]
    try:
        proc = subprocess.run(simple_cmd, capture_output=True, timeout=8)
        return proc.returncode == 0 and output_path.exists() and output_path.stat().st_size > 1000
    except Exception:
        return False


def _capture_with_fswebcam(output_path: Path, device: str = "/dev/video0") -> bool:
    fswebcam = shutil.which("fswebcam")
    if not fswebcam or not Path(device).exists():
        return False
    cmd = [fswebcam, "-d", device, "--no-banner", "-S", "4", "-r", "1280x720", str(output_path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=8)
        return proc.returncode == 0 and output_path.exists() and output_path.stat().st_size > 1000
    except Exception:
        return False


def capture_photo(
    prefix: str = "intruder",
    camera_index: int = 0,
    linux_device: str = "/dev/video0",
) -> Path | None:
    """Silently capture a JPEG photo from the webcam and return its Path, or None on failure."""
    output_path = _build_output_path(prefix=prefix)
    system = platform.system().lower()

    if system == "linux":
        if _capture_with_ffmpeg_linux(output_path, device=linux_device):
            return output_path
        if _capture_with_opencv(output_path, camera_index=camera_index):
            return output_path
        if _capture_with_fswebcam(output_path, device=linux_device):
            return output_path
    else:
        if _capture_with_opencv(output_path, camera_index=camera_index):
            return output_path

    if output_path.exists() and output_path.stat().st_size == 0:
        try:
            output_path.unlink()
        except OSError:
            pass
    return None
