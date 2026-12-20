"""Single canonical class <-> Arduino serial byte <-> servo angle <-> backend material mapping.

Requirement C4 & C5:
- Model checkpoint class order is ['metal', 'other', 'paper', 'plastic'].
- Arduino serial commands (waste_sorter_session.ino / v2) are:
    a = paper   -> bottom=0,  top=0
    b = plastic -> bottom=90, top=180
    c = metal   -> bottom=0,  top=180
    d = other   -> bottom=90, top=0
- Backend material uses real 'other' (never collapsed to 'unknown').
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WasteClassSpec:
    cv_class: str
    serial_command: str
    arduino_key: str
    backend_material: str
    manual_hotkey: str
    bottom_servo_deg: int
    top_servo_deg: int


MODEL_CLASS_ORDER: tuple[str, ...] = ("metal", "other", "paper", "plastic")

CLASS_SPECS: dict[str, WasteClassSpec] = {
    "paper": WasteClassSpec(
        cv_class="paper",
        serial_command="a",
        arduino_key="A",
        backend_material="paper",
        manual_hotkey="P",
        bottom_servo_deg=0,
        top_servo_deg=0,
    ),
    "plastic": WasteClassSpec(
        cv_class="plastic",
        serial_command="b",
        arduino_key="B",
        backend_material="plastic",
        manual_hotkey="L",
        bottom_servo_deg=90,
        top_servo_deg=180,
    ),
    "metal": WasteClassSpec(
        cv_class="metal",
        serial_command="c",
        arduino_key="C",
        backend_material="metal",
        manual_hotkey="M",
        bottom_servo_deg=0,
        top_servo_deg=180,
    ),
    "other": WasteClassSpec(
        cv_class="other",
        serial_command="d",
        arduino_key="D",
        backend_material="other",
        manual_hotkey="O",
        bottom_servo_deg=90,
        top_servo_deg=0,
    ),
}

CLASS_TO_COMMAND: dict[str, str] = {
    name: spec.serial_command for name, spec in CLASS_SPECS.items()
}
COMMAND_TO_CLASS: dict[str, str] = {
    spec.serial_command: name for name, spec in CLASS_SPECS.items()
}
ACTION_KEY_TO_CLASS: dict[str, str] = {
    spec.arduino_key: name for name, spec in CLASS_SPECS.items()
}
KEY_TO_BACKEND_MATERIAL: dict[str, str] = {
    spec.arduino_key: spec.backend_material for spec in CLASS_SPECS.values()
}
CV_TO_BACKEND_MATERIAL: dict[str, str] = {
    name: spec.backend_material for name, spec in CLASS_SPECS.items()
}
CLASS_TO_SERVO_ANGLES: dict[str, tuple[int, int]] = {
    name: (spec.bottom_servo_deg, spec.top_servo_deg)
    for name, spec in CLASS_SPECS.items()
}
MANUAL_HOTKEY_TO_CLASS: dict[str, str] = {
    spec.manual_hotkey: name for name, spec in CLASS_SPECS.items()
}
OPERATOR_ACTION_TO_CLASS: dict[str, str] = {
    "manual_paper": "paper",
    "manual_metal": "metal",
    "manual_plastic": "plastic",
    "manual_other": "other",
}


def validate_model_classes(checkpoint_classes: list[str] | tuple[str, ...]) -> list[str]:
    """Ensure loaded checkpoint classes match the canonical 4-class set."""
    normalized = [str(c).strip().lower() for c in checkpoint_classes]
    if set(normalized) != set(MODEL_CLASS_ORDER):
        raise ValueError(
            f"Checkpoint classes {normalized} do not match required classes {list(MODEL_CLASS_ORDER)}"
        )
    return normalized
