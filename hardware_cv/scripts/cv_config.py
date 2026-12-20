"""YAML + .env configuration loader for EcoFlow hardware_cv."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CV_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = CV_ROOT.parent
DEFAULT_CONFIG_PATH = CV_ROOT / "config" / "cv_config.yaml"


def load_dotenv_file(path: Path) -> dict[str, str]:
    """Minimal zero-dependency .env parser (does not overwrite existing OS env)."""
    loaded: dict[str, str] = {}
    if not path.is_file():
        return loaded
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            loaded[key] = value
            os.environ.setdefault(key, value)
    return loaded


def _env_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None or val == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class CameraConfig:
    index: int = 0
    device_name: str = ""
    backend: str = "dshow"
    width: int = 640
    height: int = 480
    warmup_frames: int = 20
    lock_exposure: bool = True
    exposure: float = -6.0
    lock_wb: bool = True
    wb_temperature: float = 4600.0
    lock_gain: bool = True
    gain: float = 0.0
    software_wb_norm: bool = False


@dataclass
class PresenceConfig:
    roi_cx_norm: float = 0.46
    roi_cy_norm: float = 0.62
    roi_radius_norm: float = 0.43
    glare_v_threshold: int = 245
    glare_s_max: int = 40
    glare_dilate_px: int = 5
    blur_kernel: int = 5
    l_threshold: float = 20.0
    ab_threshold: float = 16.0
    ab_weight: float = 1.25
    score_threshold: float = 21.0
    enter_ratio: float = 0.015
    exit_ratio: float = 0.008
    min_contour_area_ratio: float = 0.010
    motion_pixel_threshold: float = 22.0
    motion_max_ratio: float = 0.015
    baseline_capture_frames: int = 10
    drift_enabled: bool = True
    drift_empty_seconds: float = 25.0
    drift_max_diff_ratio: float = 0.012
    drift_max_motion_ratio: float = 0.006
    drift_alpha: float = 0.02
    drift_interval_seconds: float = 5.0


@dataclass
class StateMachineConfig:
    settle_frames: int = 8
    burst_frames: int = 5
    sample_interval_ms: int = 35
    confidence_threshold: float = 0.70
    min_vote_agreement: float = 0.60
    uncertain_policy: str = "route_other"
    wait_clear_frames: int = 8
    post_throw_settle_s: float = 1.0
    object_detected_timeout_s: float = 12.0
    sort_timeout_s: float = 10.0
    stuck_timeout_s: float = 8.0
    require_user_id: bool = True


@dataclass
class OverrideConfig:
    award_points_on_override: bool = True
    operator_host: str = "127.0.0.1"
    operator_port: int = 8765
    operator_token: str = ""


@dataclass
class SerialConfig:
    port: str = "auto"
    baud: int = 9600
    reconnect_interval_s: float = 2.0
    sensor_poll_enabled: bool = False
    firmware_probe_timeout_s: float = 2.0
    sensor_poll_interval_s: float = 15.0


@dataclass
class SensorConfig:
    empty_cm: float = 40.0
    full_cm: float = 5.0
    min_valid_cm: float = 2.0
    max_valid_cm: float = 400.0
    filter_window: int = 5
    sensor_order: list[str] = field(default_factory=lambda: ["paper", "plastic", "metal", "other"])


@dataclass
class BackendConfig:
    api_base: str = "http://127.0.0.1:8000/api"
    device_id: str = "ecoflow-bin-01"
    device_token: str = ""
    auto_start_session: bool = True
    timeout_s: float = 3.0
    queue_max_size: int = 200
    retry_initial_backoff_s: float = 1.0
    retry_max_backoff_s: float = 30.0
    spool_file: str = "logs/upload_spool.jsonl"
    event_log_file: str = "logs/events.jsonl"


@dataclass
class CVConfig:
    tuned_status: str = "UNTUNED_CONSERVATIVE_DEFAULTS"
    camera: CameraConfig = field(default_factory=CameraConfig)
    presence: PresenceConfig = field(default_factory=PresenceConfig)
    state_machine: StateMachineConfig = field(default_factory=StateMachineConfig)
    override: OverrideConfig = field(default_factory=OverrideConfig)
    serial: SerialConfig = field(default_factory=SerialConfig)
    sensors: SensorConfig = field(default_factory=SensorConfig)
    backend: BackendConfig = field(default_factory=BackendConfig)


def _populate_dataclass(cls: type, data: dict[str, Any] | None) -> Any:
    if not data:
        return cls()
    valid_fields = {f for f in cls.__dataclass_fields__}
    filtered = {k: v for k, v in data.items() if k in valid_fields}
    return cls(**filtered)


def load_cv_config(config_path: str | Path | None = None) -> CVConfig:
    """Load YAML config and apply .env / environment variable overrides."""
    # Load root .env, then software/.env (without clobbering real OS env)
    load_dotenv_file(PROJECT_ROOT / ".env")
    load_dotenv_file(PROJECT_ROOT / "software" / ".env")

    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    raw: dict[str, Any] = {}
    if path.is_file():
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            raw = loaded

    cfg = CVConfig(
        tuned_status=str(raw.get("tuned_status", "UNTUNED_CONSERVATIVE_DEFAULTS")),
        camera=_populate_dataclass(CameraConfig, raw.get("camera")),
        presence=_populate_dataclass(PresenceConfig, raw.get("presence")),
        state_machine=_populate_dataclass(StateMachineConfig, raw.get("state_machine")),
        override=_populate_dataclass(OverrideConfig, raw.get("override")),
        serial=_populate_dataclass(SerialConfig, raw.get("serial")),
        sensors=_populate_dataclass(SensorConfig, raw.get("sensors")),
        backend=_populate_dataclass(BackendConfig, raw.get("backend")),
    )

    # Apply environment overrides
    if os.getenv("ECOFLOW_CAMERA_INDEX"):
        raw_cam = os.environ["ECOFLOW_CAMERA_INDEX"].strip().lower()
        cfg.camera.index = -1 if raw_cam == "auto" else int(raw_cam)
    if os.getenv("ECOFLOW_CAMERA_NAME"):
        cfg.camera.device_name = os.environ["ECOFLOW_CAMERA_NAME"].strip()
    if os.getenv("ECOFLOW_CAMERA_BACKEND"):
        cfg.camera.backend = os.environ["ECOFLOW_CAMERA_BACKEND"].strip().lower()

    if os.getenv("ECOFLOW_SERIAL_PORT"):
        cfg.serial.port = os.environ["ECOFLOW_SERIAL_PORT"].strip()
    if os.getenv("ECOFLOW_SERIAL_BAUD"):
        cfg.serial.baud = int(os.environ["ECOFLOW_SERIAL_BAUD"])
    cfg.serial.sensor_poll_enabled = _env_bool(
        "ECOFLOW_SENSOR_POLL_ENABLED", cfg.serial.sensor_poll_enabled
    )

    if os.getenv("ECOFLOW_API_BASE"):
        cfg.backend.api_base = os.environ["ECOFLOW_API_BASE"].strip()
    if os.getenv("ECOFLOW_DEVICE_ID"):
        cfg.backend.device_id = os.environ["ECOFLOW_DEVICE_ID"].strip()
    cfg.backend.device_token = os.getenv("ECOFLOW_DEVICE_TOKEN", cfg.backend.device_token).strip()

    if os.getenv("ECOFLOW_OPERATOR_HOST"):
        cfg.override.operator_host = os.environ["ECOFLOW_OPERATOR_HOST"].strip()
    if os.getenv("ECOFLOW_OPERATOR_PORT"):
        cfg.override.operator_port = int(os.environ["ECOFLOW_OPERATOR_PORT"])
    cfg.override.operator_token = os.getenv("ECOFLOW_OPERATOR_TOKEN", cfg.override.operator_token).strip()
    cfg.override.award_points_on_override = _env_bool(
        "ECOFLOW_AWARD_POINTS_ON_OVERRIDE", cfg.override.award_points_on_override
    )

    # Security rule C9: operator endpoint MUST bind to loopback only
    if cfg.override.operator_host not in ("127.0.0.1", "localhost", "::1"):
        cfg.override.operator_host = "127.0.0.1"

    return cfg
