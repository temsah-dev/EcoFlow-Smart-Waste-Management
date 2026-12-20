"""Offline model evaluation + empty-plate false-trigger benchmark (Phase 1E, C7).

Strict honesty rules (C7):
- `reports/test_metrics.json` (95.56% acc) is ALWAYS labeled:
    "Dataset Test Accuracy (held-out public-dataset split)"
- Frames under `data/live_eval/<class>/` are ALWAYS labeled:
    "Live Webcam Accuracy (captured plate frames)"
- Never merge the two numbers.

Also benchmarks BEFORE (legacy Lab diff: no ROI, no AWB median sub, 1.6x chroma,
empty_diff=0.010, settle=4, no confidence threshold) vs AFTER (new PresenceDetector +
SorterStateMachine) on saved empty frames, a timed live webcam soak, or synthetic
drift/glare/jitter stress perturbations of empty_reference.jpg.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from cv_config import CVConfig, CV_ROOT, load_cv_config
from cv_mapping import MODEL_CLASS_ORDER, validate_model_classes
from presence import PresenceDetector, crop_detected_object
from state_machine import CVState, SorterStateMachine

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def legacy_analyze_foreground(
    current_bgr: np.ndarray,
    reference_bgr: np.ndarray,
    color_threshold: int = 26,
) -> float:
    """Exact copy of the Phase 0 baseline algorithm (no ROI, no AWB median sub, 1.6x chroma)."""
    h_orig, w_orig = current_bgr.shape[:2]
    if reference_bgr.shape[:2] != (h_orig, w_orig):
        reference_bgr = cv2.resize(reference_bgr, (w_orig, h_orig))
    target_w = min(320, w_orig)
    target_h = max(1, int(h_orig * target_w / w_orig))
    cur_small = cv2.GaussianBlur(
        cv2.resize(current_bgr, (target_w, target_h), interpolation=cv2.INTER_AREA), (5, 5), 0
    )
    ref_small = cv2.GaussianBlur(
        cv2.resize(reference_bgr, (target_w, target_h), interpolation=cv2.INTER_AREA), (5, 5), 0
    )
    cur_lab = cv2.cvtColor(cur_small, cv2.COLOR_BGR2LAB).astype(np.int16)
    ref_lab = cv2.cvtColor(ref_small, cv2.COLOR_BGR2LAB).astype(np.int16)
    dl = cur_lab[:, :, 0] - ref_lab[:, :, 0]
    dl = np.abs(dl - int(np.median(dl)))
    da = np.abs(cur_lab[:, :, 1] - ref_lab[:, :, 1])
    db = np.abs(cur_lab[:, :, 2] - ref_lab[:, :, 2])
    color_boost = np.maximum(da, db) * 1.6
    score = np.maximum(dl.astype(np.float32), color_boost.astype(np.float32))
    mask = (score >= color_threshold).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), dtype=np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((11, 11), dtype=np.uint8))
    return float(np.count_nonzero(mask) / mask.size)


def run_empty_benchmark_on_frames(
    baseline_bgr: np.ndarray,
    frames: list[np.ndarray],
    cfg: CVConfig,
    fps_assumed: float = 10.0,
) -> dict[str, Any]:
    """Compare BEFORE (legacy) vs AFTER (hardened PresenceDetector + SorterStateMachine)."""
    # BEFORE state
    legacy_settle = 0
    legacy_false_triggers = 0
    legacy_max_diff = 0.0

    # AFTER state
    detector = PresenceDetector(cfg.presence)
    detector.set_baseline(baseline_bgr)
    sm = SorterStateMachine(cfg.state_machine, motion_max_ratio=cfg.presence.motion_max_ratio)
    after_max_diff = 0.0
    after_max_blob = 0.0

    t = 0.0
    dt = 1.0 / max(1.0, fps_assumed)

    for frame in frames:
        # BEFORE (legacy empty_diff=0.010, settle_frames=4, no ROI, no confidence check)
        ldiff = legacy_analyze_foreground(frame, baseline_bgr, color_threshold=26)
        legacy_max_diff = max(legacy_max_diff, ldiff)
        if ldiff >= 0.010:
            legacy_settle += 1
            if legacy_settle >= 4:
                legacy_false_triggers += 1
                legacy_settle = 0
        else:
            legacy_settle = 0

        # AFTER (new PresenceDetector + SorterStateMachine)
        pres = detector.analyze(frame, include_debug=False)
        after_max_diff = max(after_max_diff, pres.diff_ratio)
        after_max_blob = max(after_max_blob, pres.max_contour_ratio)
        directive = sm.step(pres, user_ready=True, now=t)
        if directive.kind == "run_classify":
            # Count any unintended transition into CLASSIFY as a false trigger
            sm.request_home_reset(now=t)
        detector.maybe_adapt_baseline(frame, pres, state_is_idle=sm.is_idle, now=t)
        t += dt

    return {
        "frames_evaluated": len(frames),
        "before_legacy": {
            "false_triggers": legacy_false_triggers,
            "max_diff_ratio": round(legacy_max_diff, 4),
            "threshold_used": 0.010,
        },
        "after_hardened": {
            "model_invocations": sm.model_invocations,
            "serial_commands_sent": sm.serial_commands_sent,
            "max_diff_ratio": round(after_max_diff, 4),
            "max_contour_ratio": round(after_max_blob, 4),
            "drift_updates": detector.drift_updates_count,
            "enter_threshold_used": cfg.presence.enter_ratio,
        },
    }


def generate_synthetic_empty_stress_frames(
    reference_bgr: np.ndarray,
    count: int = 120,
    seed: int = 42,
) -> list[np.ndarray]:
    """Generate realistic empty-plate perturbation frames from empty_reference.jpg:
    - Slow AWB shifts (a*, b* drifting up to +/-18 Lab units)
    - Global exposure/LED brightness flicker (+/-14 L* units)
    - Camera sensor noise (sigma=3)
    - Outside-ROI wire/servo jitter at top of frame (y < 60 px)
    """
    rng = np.random.default_rng(seed)
    ref_lab = cv2.cvtColor(reference_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    h, w = reference_bgr.shape[:2]
    frames: list[np.ndarray] = []

    for i in range(count):
        lab = ref_lab.copy()
        # Simulate slow AWB + exposure drift
        phase = 2.0 * np.pi * i / max(1, count)
        lab[:, :, 0] += 10.0 * np.sin(phase) + rng.normal(0, 1.5)
        lab[:, :, 1] += 16.0 * np.sin(phase * 0.7 + 0.5)  # AWB red-green drift!
        lab[:, :, 2] += 12.0 * np.cos(phase * 0.5)         # AWB yellow-blue drift!
        lab = np.clip(lab, 0, 255).astype(np.uint8)
        bgr = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR).astype(np.int16)

        # Sensor noise
        noise = rng.normal(0, 3.0, size=bgr.shape).astype(np.int16)
        bgr = np.clip(bgr + noise, 0, 255).astype(np.uint8)

        # Simulate background wire/servo vibration OUTSIDE the circular plate ROI (top strip)
        shift_x = int(rng.integers(-6, 7))
        bgr[:60, :] = np.roll(bgr[:60, :], shift_x, axis=1)
        frames.append(bgr)

    return frames


def run_live_camera_soak(cfg: CVConfig, seconds: float) -> dict[str, Any]:
    """Run a timed empty-plate soak test on the currently connected webcam."""
    from camera_utils import open_camera_stable

    cap, report = open_camera_stable(cfg.camera)
    print(f"Live soak camera: {report.summary()}")

    # Capture multi-frame baseline
    base_frames = []
    for _ in range(cfg.presence.baseline_capture_frames):
        ok, f = cap.read()
        if ok and f is not None:
            base_frames.append(f)
    if not base_frames:
        cap.release()
        raise RuntimeError("Could not read baseline frames from camera.")
    baseline = np.median(np.stack(base_frames, axis=0), axis=0).astype(np.uint8)

    detector = PresenceDetector(cfg.presence)
    detector.set_baseline(baseline)
    sm = SorterStateMachine(cfg.state_machine, motion_max_ratio=cfg.presence.motion_max_ratio)

    legacy_settle = 0
    legacy_false_triggers = 0
    legacy_max_diff = 0.0
    after_max_diff = 0.0
    frames_read = 0

    start = time.monotonic()
    try:
        while (time.monotonic() - start) < seconds:
            ok, frame = cap.read()
            if not ok or frame is None:
                time.sleep(0.02)
                continue
            frames_read += 1
            now = time.monotonic()

            ldiff = legacy_analyze_foreground(frame, baseline, color_threshold=26)
            legacy_max_diff = max(legacy_max_diff, ldiff)
            if ldiff >= 0.010:
                legacy_settle += 1
                if legacy_settle >= 4:
                    legacy_false_triggers += 1
                    legacy_settle = 0
            else:
                legacy_settle = 0

            pres = detector.analyze(frame, include_debug=False)
            after_max_diff = max(after_max_diff, pres.diff_ratio)
            directive = sm.step(pres, user_ready=True, now=now)
            if directive.kind == "run_classify":
                sm.request_home_reset(now=now)
            detector.maybe_adapt_baseline(frame, pres, state_is_idle=sm.is_idle, now=now)
    finally:
        elapsed = time.monotonic() - start
        cap.release()

    return {
        "mode": "live_camera_soak",
        "camera_report": report.summary(),
        "elapsed_seconds": round(elapsed, 2),
        "frames_evaluated": frames_read,
        "before_legacy": {
            "false_triggers": legacy_false_triggers,
            "max_diff_ratio": round(legacy_max_diff, 4),
        },
        "after_hardened": {
            "model_invocations": sm.model_invocations,
            "serial_commands_sent": sm.serial_commands_sent,
            "max_diff_ratio": round(after_max_diff, 4),
            "drift_updates": detector.drift_updates_count,
        },
    }


def run_synthetic_sensitivity_check(
    reference_bgr: np.ndarray,
    cfg: CVConfig,
) -> dict[str, Any]:
    """Measure presence detector sensitivity & minimum detectable object area (Part A #1).

    Tests synthetic objects placed inside the circular red-plate ROI on empty_reference.jpg:
      - white_paper_off_glare    (saturated white 250,250,250 on red area)
      - white_paper_over_glare   (large white paper overlapping central LED glare)
      - silver_can_disc          (metallic gray-silver disc)
      - transparent_bottle_cap   (small subtle low-contrast translucent blob)
      - small_dark_object        (small dark cap/object)
    Plus a diameter sweep to find the exact minimum detectable object area.
    """
    h, w = reference_bgr.shape[:2]
    det = PresenceDetector(cfg.presence)
    det.set_baseline(reference_bgr)
    base_res = det.analyze(reference_bgr)
    cx, cy = base_res.roi_center_xy
    r_px = base_res.roi_radius_px
    roi_area_px = float(np.pi * (r_px ** 2))

    scenarios: list[tuple[str, Any]] = []

    # 1. White saturated paper on red area (proves white paper is NOT masked as glare!)
    f_white = reference_bgr.copy()
    cv2.rectangle(f_white, (cx - 115, cy - 110), (cx - 25, cy - 20), (252, 252, 252), -1)
    scenarios.append(("white_paper_off_glare", f_white))

    # 2. White paper overlapping central LED glare
    f_white_glare = reference_bgr.copy()
    cv2.rectangle(f_white_glare, (cx - 80, cy - 55), (cx + 80, cy + 75), (250, 250, 250), -1)
    scenarios.append(("white_paper_over_glare", f_white_glare))

    # 3. Silver can-like disc
    f_can = reference_bgr.copy()
    cv2.circle(f_can, (cx + 55, cy - 50), 42, (198, 200, 204), -1)
    cv2.circle(f_can, (cx + 55, cy - 50), 34, (170, 175, 180), 3)
    scenarios.append(("silver_can_disc", f_can))

    # 4. Small transparent bottle-cap-like blob (subtle translucent blend + rim highlight)
    f_cap = reference_bgr.copy()
    overlay = f_cap.copy()
    cv2.circle(overlay, (cx - 55, cy - 60), 28, (220, 215, 225), -1)
    cv2.addWeighted(overlay, 0.55, f_cap, 0.45, 0, f_cap)
    cv2.circle(f_cap, (cx - 55, cy - 60), 28, (245, 245, 245), 2)
    scenarios.append(("small_transparent_bottle_cap", f_cap))

    # 5. Small dark object
    f_dark = reference_bgr.copy()
    cv2.circle(f_dark, (cx + 60, cy - 55), 26, (35, 35, 42), -1)
    scenarios.append(("small_dark_object", f_dark))

    results: dict[str, Any] = {}
    misses = 0
    for name, frame in scenarios:
        res = det.analyze(frame)
        if not res.is_present:
            misses += 1
        results[name] = {
            "detected": bool(res.is_present),
            "diff_ratio": round(res.diff_ratio, 4),
            "max_contour_ratio": round(res.max_contour_ratio, 4),
            "bbox": res.bbox_xyxy,
        }

    # Sweep circular object diameter (dark/gray disc on red plate) to measure minimum detectable area
    min_detected_diameter_px: int | None = None
    min_detected_area_px: float | None = None
    for diam in range(16, 120, 4):
        rad = diam // 2
        f_test = reference_bgr.copy()
        cv2.circle(f_test, (cx - 60, cy - 65), rad, (185, 185, 190), -1)
        res = det.analyze(f_test)
        if res.is_present:
            min_detected_diameter_px = diam
            min_detected_area_px = round(float(np.pi * (rad ** 2)), 1)
            break

    return {
        "roi_area_px": round(roi_area_px, 1),
        "scenarios": results,
        "total_scenarios": len(scenarios),
        "misses": misses,
        "min_detectable_object": {
            "diameter_px": min_detected_diameter_px,
            "area_px": min_detected_area_px,
            "area_pct_of_roi": (
                round(100.0 * min_detected_area_px / roi_area_px, 2)
                if min_detected_area_px is not None
                else None
            ),
        },
        "glare_mask_behavior": (
            "Only pixels saturated in BOTH the empty baseline AND live frame (persistent_glare) "
            "are masked; a saturated white paper on non-glare red plate pixels is NOT masked."
        ),
    }


def evaluate_labeled_folder(
    data_dir: Path,
    model_path: Path,
    cfg: CVConfig,
    baseline_path: Path | None = None,
) -> dict[str, Any]:
    """Evaluate best_model.pt on captured labeled plate images (paper/metal/plastic/other)."""
    import torch
    from PIL import Image
    from sklearn.metrics import classification_report, confusion_matrix
    from torchvision import transforms
    from train_compare import build_model

    ckpt = torch.load(model_path, map_location="cpu", weights_only=True)
    model_name = str(ckpt["model_name"])
    class_names = validate_model_classes(ckpt["class_names"])
    img_size = int(ckpt["img_size"])
    device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")

    model = build_model(model_name, len(class_names), pretrained=False)
    model.load_state_dict(ckpt["state_dict"])
    model.to(device).eval()

    preprocess = transforms.Compose([
        transforms.Resize(int(img_size * 1.14)),
        transforms.CenterCrop(img_size),
        transforms.ToTensor(),
        transforms.Normalize(
            ckpt.get("mean", [0.485, 0.456, 0.406]),
            ckpt.get("std", [0.229, 0.224, 0.225]),
        ),
    ])

    detector: PresenceDetector | None = None
    if baseline_path and baseline_path.is_file():
        ref = cv2.imread(str(baseline_path))
        if ref is not None:
            detector = PresenceDetector(cfg.presence)
            detector.set_baseline(ref)

    y_true: list[int] = []
    y_pred: list[int] = []
    confidences: list[float] = []
    uncertain_flags: list[bool] = []
    presence_misses_by_class: dict[str, int] = {c: 0 for c in class_names}
    presence_total_by_class: dict[str, int] = {c: 0 for c in class_names}

    for idx, cls_name in enumerate(class_names):
        cls_dir = data_dir / cls_name
        if not cls_dir.is_dir():
            continue
        for img_path in sorted(cls_dir.iterdir()):
            if img_path.suffix.lower() not in IMAGE_EXTS:
                continue
            bgr = cv2.imread(str(img_path))
            if bgr is None:
                continue
            crop = bgr
            if detector is not None:
                pres = detector.analyze(bgr, include_debug=False)
                presence_total_by_class[cls_name] += 1
                if not pres.is_present:
                    presence_misses_by_class[cls_name] += 1
                crop = crop_detected_object(
                    bgr, pres.bbox_xyxy, pres.roi_center_xy, pres.roi_radius_px
                )

            rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
            pil_orig = Image.fromarray(rgb)
            pil_flip = pil_orig.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            batch = torch.stack([preprocess(pil_orig), preprocess(pil_flip)], dim=0).to(device)
            with torch.inference_mode():
                probs = torch.softmax(model(batch).float(), dim=1).mean(dim=0).cpu().numpy()
            pred_idx = int(np.argmax(probs))
            conf = float(probs[pred_idx])
            y_true.append(idx)
            y_pred.append(pred_idx)
            confidences.append(conf)
            uncertain_flags.append(conf < cfg.state_machine.confidence_threshold)

    if not y_true:
        return {
            "label": "Live Webcam Accuracy (captured plate frames)",
            "status": "NO_CAPTURED_IMAGES",
            "data_dir": str(data_dir),
            "samples": 0,
        }

    cm = confusion_matrix(y_true, y_pred, labels=list(range(len(class_names)))).tolist()
    report = classification_report(
        y_true,
        y_pred,
        labels=list(range(len(class_names))),
        target_names=class_names,
        output_dict=True,
        zero_division=0,
    )
    overall_acc = float(np.mean(np.array(y_true) == np.array(y_pred)))
    accepted_mask = [not u for u in uncertain_flags]
    accepted_acc = (
        float(np.mean([y_true[i] == y_pred[i] for i, ok in enumerate(accepted_mask) if ok]))
        if any(accepted_mask)
        else None
    )

    return {
        "label": "Live Webcam Accuracy (captured plate frames)",
        "data_dir": str(data_dir),
        "samples": len(y_true),
        "class_names": class_names,
        "overall_accuracy": round(overall_acc, 4),
        "confidence_threshold": cfg.state_machine.confidence_threshold,
        "uncertain_count": sum(uncertain_flags),
        "accepted_accuracy": round(accepted_acc, 4) if accepted_acc is not None else None,
        "mean_confidence": round(float(np.mean(confidences)), 4),
        "confusion_matrix": cm,
        "per_class": {
            c: {
                "precision": round(report[c]["precision"], 4),
                "recall": round(report[c]["recall"], 4),
                "f1": round(report[c]["f1-score"], 4),
                "support": int(report[c]["support"]),
                "presence_misses": presence_misses_by_class[c],
                "presence_total": presence_total_by_class[c],
            }
            for c in class_names
        },
        "total_presence_misses": sum(presence_misses_by_class.values()),
    }


def load_dataset_test_metrics() -> dict[str, Any] | None:
    path = CV_ROOT / "reports" / "test_metrics.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "label": "Dataset Test Accuracy (held-out public-dataset split — NOT live webcam accuracy)",
        "accuracy": round(float(data.get("accuracy", 0.0)), 4),
        "macro_f1": round(float(data.get("macro_f1", 0.0)), 4),
        "samples": int(data.get("samples", 0)),
        "model_name": data.get("model_name"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="EcoFlow offline evaluation & empty-plate false-trigger benchmark (C7, Phase 1E)."
    )
    parser.add_argument("--config", default=str(CV_ROOT / "config" / "cv_config.yaml"))
    parser.add_argument("--model", default=str(CV_ROOT / "models" / "best_model.pt"))
    parser.add_argument("--data-dir", default=str(CV_ROOT / "data" / "live_eval"))
    parser.add_argument("--empty-dir", default=None, help="Folder of saved empty-plate frames")
    parser.add_argument("--baseline", default=str(CV_ROOT / "data" / "empty_reference.jpg"))
    parser.add_argument("--live-soak-seconds", type=float, default=0.0, help="Run live webcam soak for N seconds")
    parser.add_argument("--synthetic-stress", action="store_true", help="Benchmark BEFORE vs AFTER on perturbed empty_reference.jpg")
    parser.add_argument("--sensitivity-check", action="store_true", help="Measure misses and min object area on synthetic objects")
    parser.add_argument("--out-json", default=None, help="Optional path to save full JSON report")
    args = parser.parse_args()

    cfg = load_cv_config(args.config)
    results: dict[str, Any] = {
        "tuned_status": cfg.tuned_status,
        "dataset_test_metrics": load_dataset_test_metrics(),
    }

    # 1. Labeled live-plate evaluation (if captured)
    data_dir = Path(args.data_dir).expanduser().resolve()
    baseline_path = Path(args.baseline).expanduser().resolve()
    if (data_dir / "empty_baseline.jpg").is_file():
        baseline_path = data_dir / "empty_baseline.jpg"
    results["live_webcam_eval"] = evaluate_labeled_folder(
        data_dir, Path(args.model).expanduser().resolve(), cfg, baseline_path=baseline_path
    )

    # 2. Empty-plate saved-frames benchmark
    empty_dir = Path(args.empty_dir).expanduser().resolve() if args.empty_dir else (data_dir / "empty")
    if empty_dir.is_dir():
        empty_imgs = [
            cv2.imread(str(p))
            for p in sorted(empty_dir.iterdir())
            if p.suffix.lower() in IMAGE_EXTS
        ]
        empty_imgs = [im for im in empty_imgs if im is not None]
        if empty_imgs:
            ref = cv2.imread(str(baseline_path)) if baseline_path.is_file() else empty_imgs[0]
            results["saved_empty_frames_benchmark"] = run_empty_benchmark_on_frames(ref, empty_imgs, cfg)

    # 3. Synthetic stress test & sensitivity check on empty_reference.jpg
    if args.synthetic_stress and baseline_path.is_file():
        ref = cv2.imread(str(baseline_path))
        if ref is not None:
            stress_frames = generate_synthetic_empty_stress_frames(ref, count=120)
            results["synthetic_empty_stress_benchmark"] = run_empty_benchmark_on_frames(ref, stress_frames, cfg)

    if args.sensitivity_check and baseline_path.is_file():
        ref = cv2.imread(str(baseline_path))
        if ref is not None:
            results["synthetic_sensitivity_check"] = run_synthetic_sensitivity_check(ref, cfg)

    # 4. Timed live webcam soak
    if args.live_soak_seconds > 0:
        results["live_camera_soak"] = run_live_camera_soak(cfg, args.live_soak_seconds)

    print(json.dumps(results, indent=2))
    if args.out_json:
        out_p = Path(args.out_json).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
