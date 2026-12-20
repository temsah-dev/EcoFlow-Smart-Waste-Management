"""Guided live-frame capture tool for tuning EcoFlow under final room/LED lighting (C8).

Modes:
  --mode empty   : Record empty plate frames for N minutes into data/live_eval/empty/
                   (also saves a multi-frame median baseline).
  --mode classes : Interactive hotkey capture into data/live_eval/<class>/
                   Keys: [P/1]=paper, [M/2]=metal, [L/3]=plastic, [O/4]=other,
                         [E]=empty, [B]=save baseline,
                         [I/J/K/L-arrows / +/-]=adjust ROI circle, [Q]=quit.
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from camera_utils import open_camera_stable, probe_cameras_with_snapshots
from cv_config import CV_ROOT, load_cv_config
from presence import build_circle_roi_mask

DEFAULT_OUT_DIR = CV_ROOT / "data" / "live_eval"
CLASS_KEYS = {
    ord("p"): "paper",
    ord("P"): "paper",
    ord("1"): "paper",
    ord("m"): "metal",
    ord("M"): "metal",
    ord("2"): "metal",
    ord("l"): "plastic",
    ord("L"): "plastic",
    ord("3"): "plastic",
    ord("o"): "other",
    ord("O"): "other",
    ord("4"): "other",
    ord("e"): "empty",
    ord("E"): "empty",
}


def _save_frame(out_dir: Path, label: str, frame: np.ndarray) -> Path:
    target_dir = out_dir / label
    target_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    out_path = target_dir / f"{label}_{ts}.jpg"
    if not cv2.imwrite(str(out_path), frame):
        raise RuntimeError(f"Failed to write frame to {out_path}")
    return out_path


def run_empty_capture(
    cap: cv2.VideoCapture,
    out_dir: Path,
    minutes: float,
    fps: float,
    cx_norm: float,
    cy_norm: float,
    radius_norm: float,
) -> None:
    duration_s = max(5.0, minutes * 60.0)
    interval_s = 1.0 / max(0.1, fps)
    out_dir.mkdir(parents=True, exist_ok=True)

    # First capture a 10-frame median baseline
    baseline_frames = []
    for _ in range(10):
        ok, f = cap.read()
        if ok and f is not None:
            baseline_frames.append(f)
    if baseline_frames:
        med = np.median(np.stack(baseline_frames, axis=0), axis=0).astype(np.uint8)
        cv2.imwrite(str(out_dir / "empty_baseline.jpg"), med)
        print(f"Saved median empty baseline -> {out_dir / 'empty_baseline.jpg'}")

    start = time.monotonic()
    last_save = 0.0
    saved = 0
    print(f"Recording empty plate for {minutes:.1f} min ({duration_s:.0f}s) at {fps:.1f} fps...")
    print("Keep the plate COMPLETELY EMPTY under final LED lighting. Press Q to stop early.")

    while True:
        now = time.monotonic()
        elapsed = now - start
        remaining = max(0.0, duration_s - elapsed)
        if elapsed >= duration_s:
            break

        ok, frame = cap.read()
        if not ok or frame is None:
            time.sleep(0.02)
            continue

        if (now - last_save) >= interval_s:
            _save_frame(out_dir, "empty", frame)
            saved += 1
            last_save = now

        h, w = frame.shape[:2]
        _, center, rad = build_circle_roi_mask(h, w, cx_norm, cy_norm, radius_norm)
        disp = frame.copy()
        cv2.circle(disp, center, rad, (0, 255, 255), 2)
        cv2.rectangle(disp, (8, 8), (w - 8, 72), (20, 20, 20), -1)
        cv2.putText(
            disp,
            f"EMPTY RECORDING: {elapsed:.0f}s / {duration_s:.0f}s (left {remaining:.0f}s) | Saved: {saved}",
            (16, 36),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (0, 230, 255),
            2,
            cv2.LINE_AA,
        )
        cv2.putText(
            disp,
            "Keep plate empty under final lighting. Press [Q] to stop early.",
            (16, 60),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.46,
            (220, 220, 220),
            1,
            cv2.LINE_AA,
        )
        cv2.imshow("EcoFlow Collect Empty Frames", disp)
        if (cv2.waitKey(1) & 0xFF) in (ord("q"), ord("Q")):
            break

    print(f"Done. Saved {saved} empty-plate frames under {out_dir / 'empty'}")


def run_class_capture(
    cap: cv2.VideoCapture,
    out_dir: Path,
    cx_norm: float,
    cy_norm: float,
    radius_norm: float,
) -> None:
    counts = {c: 0 for c in ("paper", "metal", "plastic", "other", "empty")}
    for c in counts:
        d = out_dir / c
        if d.is_dir():
            counts[c] = len(list(d.glob("*.jpg")))

    last_msg = "Place item on plate, press hotkey to capture."
    print("Interactive class capture started.")
    print("Keys: [P/1]=paper  [M/2]=metal  [L/3]=plastic  [O/4]=other  [E]=empty  [B]=baseline")
    print("ROI adjust: [W/A/S/D]=move circle  [+/-]=resize radius  [Q]=quit")

    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            time.sleep(0.02)
            continue

        h, w = frame.shape[:2]
        _, center, rad = build_circle_roi_mask(h, w, cx_norm, cy_norm, radius_norm)
        disp = frame.copy()
        cv2.circle(disp, center, rad, (0, 255, 255), 2)
        cv2.rectangle(disp, (6, 6), (w - 6, 98), (18, 22, 28), -1)
        cv2.putText(
            disp,
            f"COUNTS -> paper:{counts['paper']} metal:{counts['metal']} "
            f"plastic:{counts['plastic']} other:{counts['other']} empty:{counts['empty']}",
            (14, 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.47,
            (120, 245, 160),
            1,
            cv2.LINE_AA,
        )
        cv2.putText(
            disp,
            f"ROI: cx={cx_norm:.3f} cy={cy_norm:.3f} r={radius_norm:.3f} | {last_msg}",
            (14, 56),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.46,
            (0, 220, 255),
            1,
            cv2.LINE_AA,
        )
        cv2.putText(
            disp,
            "[1/P]Paper [2/M]Metal [3/L]Plastic [4/O]Other [E]Empty [B]Base [WASD/+/-]ROI [Q]Quit",
            (14, 84),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.41,
            (220, 225, 230),
            1,
            cv2.LINE_AA,
        )
        cv2.imshow("EcoFlow Collect Labeled Plate Frames", disp)

        key = cv2.waitKey(1) & 0xFF
        if key == 255:
            continue
        if key in (ord("q"), ord("Q")):
            break
        elif key in CLASS_KEYS:
            label = CLASS_KEYS[key]
            saved = _save_frame(out_dir, label, frame)
            counts[label] += 1
            last_msg = f"Saved {label} (#{counts[label]})"
            print(f"Captured {label} -> {saved}")
        elif key in (ord("b"), ord("B")):
            frames = [frame]
            for _ in range(9):
                ok2, f2 = cap.read()
                if ok2 and f2 is not None:
                    frames.append(f2)
            med = np.median(np.stack(frames, axis=0), axis=0).astype(np.uint8)
            out_dir.mkdir(parents=True, exist_ok=True)
            bp = out_dir / "empty_baseline.jpg"
            cv2.imwrite(str(bp), med)
            last_msg = f"Saved {len(frames)}-frame baseline"
            print(f"Saved baseline -> {bp}")
        elif key in (ord("w"), ord("W")):
            cy_norm = max(0.10, cy_norm - 0.01)
        elif key in (ord("s"), ord("S")):
            cy_norm = min(0.90, cy_norm + 0.01)
        elif key in (ord("a"), ord("A")):
            cx_norm = max(0.10, cx_norm - 0.01)
        elif key in (ord("d"), ord("D")):
            cx_norm = min(0.90, cx_norm + 0.01)
        elif key in (ord("+"), ord("=")):
            radius_norm = min(0.65, radius_norm + 0.01)
        elif key in (ord("-"), ord("_")):
            radius_norm = max(0.10, radius_norm - 0.01)

    print("\n--- Capture Summary ---")
    print("Counts:", counts)
    print(
        f"Current ROI YAML values:\n"
        f"  roi_cx_norm: {cx_norm:.3f}\n"
        f"  roi_cy_norm: {cy_norm:.3f}\n"
        f"  roi_radius_norm: {radius_norm:.3f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Guided EcoFlow live plate frame collector (C8).")
    parser.add_argument("--mode", choices=["empty", "classes"], default=None)
    parser.add_argument(
        "--list-cameras",
        action="store_true",
        help="List all camera indices, Windows device names, and save a 1-frame snapshot per camera.",
    )
    parser.add_argument("--config", default=str(CV_ROOT / "config" / "cv_config.yaml"))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--camera", type=int, default=None)
    parser.add_argument("--backend", choices=["dshow", "msmf", "any"], default=None)
    parser.add_argument("--minutes", type=float, default=10.0, help="Duration for --mode empty")
    parser.add_argument("--fps", type=float, default=1.0, help="Save rate for --mode empty")
    args = parser.parse_args()

    cfg = load_cv_config(args.config)
    if args.camera is not None:
        cfg.camera.index = args.camera
    if args.backend is not None:
        cfg.camera.backend = args.backend

    if args.list_cameras:
        probe_dir = CV_ROOT / "data" / "camera_probes"
        cams = probe_cameras_with_snapshots(probe_dir, backend_name=cfg.camera.backend)
        if not cams:
            print("No cameras opened.")
            return
        print("=== DETECTED CAMERAS ===")
        for c in cams:
            print(
                f"  index={c['index']} | name={c['device_name']} | "
                f"res={c['resolution']} | snapshot={c['snapshot']}"
            )
        print(
            "\nTip: open the snapshot images above to confirm which index is the AUKEY PC-W10, "
            "then set camera.index or camera.device_name in hardware_cv/config/cv_config.yaml."
        )
        return

    if not args.mode:
        parser.error("--mode is required unless --list-cameras is specified.")

    cap, report = open_camera_stable(cfg.camera)
    print("Camera:", report.summary())
    out_dir = Path(args.out_dir).expanduser().resolve()

    try:
        if args.mode == "empty":
            run_empty_capture(
                cap,
                out_dir,
                minutes=args.minutes,
                fps=args.fps,
                cx_norm=cfg.presence.roi_cx_norm,
                cy_norm=cfg.presence.roi_cy_norm,
                radius_norm=cfg.presence.roi_radius_norm,
            )
        else:
            run_class_capture(
                cap,
                out_dir,
                cx_norm=cfg.presence.roi_cx_norm,
                cy_norm=cfg.presence.roi_cy_norm,
                radius_norm=cfg.presence.roi_radius_norm,
            )
    finally:
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
