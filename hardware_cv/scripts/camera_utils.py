"""Camera stability utilities and Arduino COM port auto-detection."""
from __future__ import annotations

from dataclasses import dataclass
import subprocess
from pathlib import Path
from typing import Any

from cv_config import CameraConfig

# Known USB-to-serial VIDs for Arduino Uno / Mega / CH340 / CP210x / FTDI clones
ARDUINO_USB_VIDS: set[int] = {
    0x2341,  # Arduino SA
    0x2A03,  # Arduino.org
    0x1A86,  # QinHeng CH340/CH341
    0x10C4,  # Silicon Labs CP210x
    0x0403,  # FTDI FT232
}

ARDUINO_DESC_KEYWORDS: tuple[str, ...] = (
    "arduino",
    "ch340",
    "ch341",
    "usb-serial",
    "cp210",
    "ft232",
    "usb serial",
)


@dataclass
class CameraLockReport:
    backend_name: str
    width: int
    height: int
    fps: float
    warmup_discarded: int
    exposure_lock_supported: bool
    wb_lock_supported: bool
    gain_lock_supported: bool
    actual_auto_exposure: float
    actual_exposure: float
    actual_auto_wb: float
    actual_wb_temp: float
    actual_gain: float
    camera_index: int = 0
    selection_reason: str = ""

    def summary(self) -> str:
        idx_info = f"cam={self.camera_index}"
        if self.selection_reason:
            idx_info += f" ({self.selection_reason})"
        return (
            f"{idx_info} | backend={self.backend_name} {self.width}x{self.height}@{self.fps:.1f}fps | "
            f"warmup={self.warmup_discarded} | "
            f"exp_lock={'OK' if self.exposure_lock_supported else 'UNSUPPORTED'} "
            f"(ae={self.actual_auto_exposure}, exp={self.actual_exposure}) | "
            f"wb_lock={'OK' if self.wb_lock_supported else 'UNSUPPORTED'} "
            f"(awb={self.actual_auto_wb}, wb={self.actual_wb_temp}) | "
            f"gain={self.actual_gain}"
        )


def list_windows_camera_names() -> list[str]:
    """Enumerate Windows PnP camera friendly names (best-effort, zero extra deps)."""
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-PnpDevice -Class Camera,Image -Status OK -ErrorAction SilentlyContinue "
                "| Select-Object -ExpandProperty FriendlyName",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    except Exception:
        pass
    return []


def probe_cameras_with_snapshots(
    out_dir: Path,
    *,
    max_index: int = 5,
    backend_name: str = "dshow",
) -> list[dict[str, Any]]:
    """Probe camera indices 0..max_index, match Windows names, and save a 1-frame snapshot per camera."""
    import cv2

    names = list_windows_camera_names()
    be = {"dshow": cv2.CAP_DSHOW, "msmf": cv2.CAP_MSMF, "any": cv2.CAP_ANY}.get(
        backend_name.lower(), cv2.CAP_DSHOW
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    found: list[dict[str, Any]] = []
    for idx in range(max_index):
        cap = cv2.VideoCapture(idx, be)
        if not cap.isOpened():
            cap.release()
            continue
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        frame = None
        for _ in range(5):
            ok, f = cap.read()
            if ok and f is not None:
                frame = f
        cap.release()
        if frame is None:
            continue
        friendly = names[idx] if idx < len(names) else f"Camera #{idx} (name unavailable)"
        snap_path = out_dir / f"camera_{idx}.jpg"
        cv2.imwrite(str(snap_path), frame)
        found.append(
            {
                "index": idx,
                "device_name": friendly,
                "resolution": f"{frame.shape[1]}x{frame.shape[0]}",
                "snapshot": str(snap_path),
            }
        )
    return found


def _score_red_plate_camera(frame_bgr: Any) -> float:
    """Measure red-plate dominance so auto-detect picks the external sorter camera over a laptop webcam."""
    import numpy as np

    h, w = frame_bgr.shape[:2]
    # Focus on the lower-center sorting plate area (avoid top lid/room background)
    y1, y2 = int(h * 0.18), int(h * 0.96)
    x1, x2 = int(w * 0.10), int(w * 0.90)
    roi = frame_bgr[y1:y2, x1:x2].astype(np.float32)
    b, g, r = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
    red_excess = np.maximum(0.0, r - np.maximum(g, b))
    red_mask = (r > 100.0) & ((r - g) > 25.0) & ((r - b) > 25.0)
    return float(red_excess.mean()) + 40.0 * float(red_mask.mean())


def resolve_camera_index(cfg: CameraConfig, max_probe: int = 4) -> tuple[int, str]:
    """Resolve camera index.

    - Explicit index (>= 0): uses that exact camera index.
    - Auto mode (index < 0): probes available cameras and automatically picks the
      external red-plate camera (never accidentally opening the built-in laptop webcam).
    """
    if int(cfg.index) >= 0:
        return int(cfg.index), f"explicit index={cfg.index}"

    import cv2

    be = {"dshow": cv2.CAP_DSHOW, "msmf": cv2.CAP_MSMF, "any": cv2.CAP_ANY}.get(
        cfg.backend.lower(), cv2.CAP_DSHOW
    )
    probed: list[tuple[int, float]] = []
    for idx in range(max_probe):
        cap = cv2.VideoCapture(idx, be)
        if not cap.isOpened():
            cap.release()
            continue
        frame = None
        for _ in range(6):
            ok, f = cap.read()
            if ok and f is not None:
                frame = f
        cap.release()
        if frame is not None:
            probed.append((idx, _score_red_plate_camera(frame)))

    if not probed:
        return 0, "auto fallback index=0 (no cameras responded during probe)"
    if len(probed) == 1:
        idx, score = probed[0]
        return idx, f"only available camera idx={idx} (red_score={score:.1f})"

    # Pick the camera that clearly sees the red sorting plate
    best_idx, best_score = max(probed, key=lambda item: item[1])
    scores_str = ", ".join(f"cam{i}:{s:.1f}" for i, s in probed)
    if best_score >= 18.0:
        return best_idx, f"auto red-plate camera idx={best_idx} ({scores_str})"

    # Otherwise match Windows device_name substring if configured
    target = (cfg.device_name or "").strip().lower()
    if target:
        names = list_windows_camera_names()
        for idx, name in enumerate(names):
            if target in name.lower() and any(p[0] == idx for p in probed):
                return idx, f"auto device_name={cfg.device_name!r} -> idx={idx} ({name})"

    # Final fallback: prefer external USB camera (highest index > 0) over built-in laptop webcam (0)
    ext_idx = max(i for i, _ in probed)
    return ext_idx, f"auto external camera idx={ext_idx} ({scores_str})"


def open_camera_stable(cfg: CameraConfig) -> tuple[Any, CameraLockReport]:
    """Open webcam on Windows, attempt AE/AWB/gain locks, and discard warmup frames."""
    import cv2
    import numpy as np

    cam_index, reason = resolve_camera_index(cfg)
    backends_map = {
        "dshow": [cv2.CAP_DSHOW],
        "msmf": [cv2.CAP_MSMF],
        "any": [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY],
    }
    candidates = backends_map.get(cfg.backend.lower(), [cv2.CAP_DSHOW, cv2.CAP_MSMF])

    cap: cv2.VideoCapture | None = None
    for backend in candidates:
        c = cv2.VideoCapture(cam_index, backend)
        if c.isOpened():
            c.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.width)
            c.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.height)
            c.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            ok, frame = c.read()
            if ok and frame is not None:
                cap = c
                break
        c.release()

    if cap is None:
        raise RuntimeError(
            f"Could not open camera index {cfg.index} with backend={cfg.backend}. "
            "Check camera connection or try --camera 1 / --backend msmf."
        )

    backend_name = cap.getBackendName()
    exp_locked = False
    wb_locked = False
    gain_locked = False

    if cfg.lock_exposure:
        # DirectShow uses 0.25 for manual exposure; MSMF uses 0.0. Try both cleanly.
        ae_manual_val = 0.25 if "DSHOW" in backend_name.upper() else 0.0
        ok_ae = cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, ae_manual_val)
        ok_exp = cap.set(cv2.CAP_PROP_EXPOSURE, float(cfg.exposure))
        actual_exp = float(cap.get(cv2.CAP_PROP_EXPOSURE))
        exp_locked = bool(ok_exp and abs(actual_exp - float(cfg.exposure)) <= 1.5)
        if not exp_locked and not ok_ae:
            # Fallback attempt with 0.0
            cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.0)
            ok_exp = cap.set(cv2.CAP_PROP_EXPOSURE, float(cfg.exposure))
            actual_exp = float(cap.get(cv2.CAP_PROP_EXPOSURE))
            exp_locked = bool(ok_exp and abs(actual_exp - float(cfg.exposure)) <= 1.5)

    if cfg.lock_wb:
        ok_awb = cap.set(cv2.CAP_PROP_AUTO_WB, 0.0)
        ok_wb = cap.set(cv2.CAP_PROP_WB_TEMPERATURE, float(cfg.wb_temperature))
        actual_awb = float(cap.get(cv2.CAP_PROP_AUTO_WB))
        wb_locked = bool(ok_awb and actual_awb == 0.0) or bool(
            ok_wb and abs(float(cap.get(cv2.CAP_PROP_WB_TEMPERATURE)) - float(cfg.wb_temperature)) <= 300
        )

    if cfg.lock_gain:
        ok_gain = cap.set(cv2.CAP_PROP_GAIN, float(cfg.gain))
        gain_locked = bool(ok_gain)

    # Discard initial warmup frames so AE/AWB ramp-up never pollutes baseline or presence.
    discarded = 0
    last_frame: np.ndarray | None = None
    for _ in range(max(0, int(cfg.warmup_frames))):
        ok, f = cap.read()
        if ok and f is not None:
            last_frame = f
            discarded += 1

    if last_frame is None:
        ok, last_frame = cap.read()
        if not ok or last_frame is None:
            cap.release()
            raise RuntimeError(f"Camera {cfg.index} opened but failed to return a valid frame.")

    h, w = last_frame.shape[:2]
    report = CameraLockReport(
        backend_name=backend_name,
        width=w,
        height=h,
        fps=float(cap.get(cv2.CAP_PROP_FPS)),
        warmup_discarded=discarded,
        exposure_lock_supported=exp_locked,
        wb_lock_supported=wb_locked,
        gain_lock_supported=gain_locked,
        actual_auto_exposure=float(cap.get(cv2.CAP_PROP_AUTO_EXPOSURE)),
        actual_exposure=float(cap.get(cv2.CAP_PROP_EXPOSURE)),
        actual_auto_wb=float(cap.get(cv2.CAP_PROP_AUTO_WB)),
        actual_wb_temp=float(cap.get(cv2.CAP_PROP_WB_TEMPERATURE)),
        actual_gain=float(cap.get(cv2.CAP_PROP_GAIN)),
        camera_index=cam_index,
        selection_reason=reason,
    )
    return cap, report


def apply_software_normalization(frame_bgr: Any, target_luma: float = 128.0) -> Any:
    """Gentle global exposure normalization fallback when camera locks are unsupported."""
    import cv2
    import numpy as np

    lab = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    median_l = float(np.median(lab[:, :, 0]))
    if median_l > 1.0:
        shift = np.clip(target_luma - median_l, -35.0, 35.0)
        lab[:, :, 0] = np.clip(lab[:, :, 0] + shift, 0.0, 255.0)
    return cv2.cvtColor(lab.astype(np.uint8), cv2.COLOR_LAB2BGR)


def detect_arduino_port(preferred_port: str = "auto") -> tuple[str | None, str]:
    """Auto-detect an Arduino COM port by USB VID/PID or description.

    Returns (port_name_or_None, reason_message).
    """
    if preferred_port and preferred_port.lower() != "auto":
        return preferred_port, f"explicitly configured ({preferred_port})"

    try:
        from serial.tools import list_ports
    except ImportError:
        return None, "pyserial list_ports unavailable"

    ports = list(list_ports.comports())
    if not ports:
        return None, "no serial ports detected"

    # Pass 1: match known Arduino / USB-serial VIDs
    for p in ports:
        if p.vid in ARDUINO_USB_VIDS:
            return p.device, f"auto-detected by VID=0x{p.vid:04X} ({p.description})"

    # Pass 2: match description keywords
    for p in ports:
        desc = (p.description or "").lower()
        hwid = (p.hwid or "").lower()
        if any(k in desc or k in hwid for k in ARDUINO_DESC_KEYWORDS):
            return p.device, f"auto-detected by description ({p.description})"

    # Pass 3: if only one non-Bluetooth COM port exists, pick it with note
    non_bt = [p for p in ports if "bluetooth" not in (p.description or "").lower()]
    if len(non_bt) == 1:
        p = non_bt[0]
        return p.device, f"single non-Bluetooth COM port ({p.description})"

    avail = ", ".join(f"{p.device}({p.description})" for p in ports)
    return None, f"ambiguous ports ({avail}); set ECOFLOW_SERIAL_PORT"


def list_serial_ports_info() -> list[dict[str, Any]]:
    """Return human-readable metadata for all currently attached COM ports."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    return [
        {
            "device": p.device,
            "description": p.description,
            "vid": f"0x{p.vid:04X}" if p.vid is not None else None,
            "pid": f"0x{p.pid:04X}" if p.pid is not None else None,
            "hwid": p.hwid,
        }
        for p in list_ports.comports()
    ]
