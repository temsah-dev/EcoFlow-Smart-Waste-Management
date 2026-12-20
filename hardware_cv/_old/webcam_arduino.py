from __future__ import annotations

import argparse
import time
from collections import deque
from pathlib import Path

import cv2
import numpy as np
import serial
import torch
from PIL import Image
from torchvision import transforms

from train_compare import MODEL_DIR, build_model

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EMPTY_REF = ROOT / "data" / "empty_reference.jpg"

# Required Arduino commands: paper=a, plastic=b, metal=c, other=d
ARDUINO_COMMANDS = {
    "paper": "a",
    "plastic": "b",
    "metal": "c",
    "other": "d",
}


def open_camera(index: int, backend_name: str) -> cv2.VideoCapture:
    """Open the requested camera with the selected Windows capture backend."""
    backends = {
        "dshow": [cv2.CAP_DSHOW],
        "msmf": [cv2.CAP_MSMF],
        "any": [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY],
    }
    for backend in backends[backend_name]:
        cap = cv2.VideoCapture(index, backend)
        if cap.isOpened():
            ok, frame = cap.read()
            if ok and frame is not None:
                # Keep the newest frame where the backend supports this option.
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                print(f"Camera opened: index={index}, backend={cap.getBackendName()}")
                return cap
        cap.release()
    raise RuntimeError(
        f"Could not open camera index {index} with backend={backend_name}. "
        "Try another --camera value or --backend msmf."
    )


def crop_roi(
    frame: np.ndarray,
    roi: tuple[float, float, float, float] | None,
) -> tuple[np.ndarray, tuple[int, int, int, int] | None]:
    if roi is None:
        return frame, None
    h, w = frame.shape[:2]
    x, y, rw, rh = roi
    x1 = max(0, min(w - 1, int(x * w)))
    y1 = max(0, min(h - 1, int(y * h)))
    x2 = max(x1 + 1, min(w, int((x + rw) * w)))
    y2 = max(y1 + 1, min(h, int((y + rh) * h)))
    return frame[y1:y2, x1:x2], (x1, y1, x2, y2)


def changed_ratio(current_bgr: np.ndarray, reference_bgr: np.ndarray) -> float:
    """Robust foreground ratio relative to the saved empty scene.

    Downsampling and blur reduce webcam sensor/compression noise. Subtracting
    the median brightness shift makes a global auto-exposure change less likely
    to be mistaken for a new item. The result is the fraction of changed pixels.
    """
    if reference_bgr.shape[:2] != current_bgr.shape[:2]:
        reference_bgr = cv2.resize(
            reference_bgr, (current_bgr.shape[1], current_bgr.shape[0])
        )

    current = cv2.cvtColor(current_bgr, cv2.COLOR_BGR2GRAY)
    reference = cv2.cvtColor(reference_bgr, cv2.COLOR_BGR2GRAY)

    # Reduce small pixel noise while retaining objects large enough to sort.
    target_width = min(320, current.shape[1])
    target_height = max(1, int(current.shape[0] * target_width / current.shape[1]))
    current = cv2.resize(current, (target_width, target_height), interpolation=cv2.INTER_AREA)
    reference = cv2.resize(reference, (target_width, target_height), interpolation=cv2.INTER_AREA)
    current = cv2.GaussianBlur(current, (7, 7), 0)
    reference = cv2.GaussianBlur(reference, (7, 7), 0)

    delta = current.astype(np.int16) - reference.astype(np.int16)
    # Compensate for a mostly uniform brightness/auto-exposure shift.
    global_brightness_shift = int(np.median(delta))
    corrected = np.abs(delta - global_brightness_shift).clip(0, 255).astype(np.uint8)

    _, mask = cv2.threshold(corrected, 28, 255, cv2.THRESH_BINARY)
    kernel = np.ones((3, 3), dtype=np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    return float(np.count_nonzero(mask) / mask.size)


def poll_arduino(board: serial.Serial, camera_enabled: bool) -> bool:
    """Read Arduino output and update camera state from CAMERA_START/STOP lines."""
    while board.in_waiting > 0:
        raw = board.readline()
        if not raw:
            break
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        print(f"[Arduino] {line}")
        if line == "CAMERA_START":
            camera_enabled = True
        elif line == "CAMERA_STOP":
            camera_enabled = False
    return camera_enabled


def classify_burst(
    cap: cv2.VideoCapture,
    model: torch.nn.Module,
    preprocess: transforms.Compose,
    class_names: list[str],
    device: torch.device,
    frame_count: int,
    sample_interval_ms: int,
    reference: np.ndarray,
    roi: tuple[float, float, float, float] | None,
    empty_diff: float,
) -> tuple[str | None, float, np.ndarray | None, int]:
    """Classify several consecutive frames and choose the class with highest mean probability."""
    probability_rows: list[np.ndarray] = []
    last_frame: np.ndarray | None = None

    for sample_idx in range(frame_count):
        ok, frame = cap.read()
        if not ok or frame is None:
            return None, 0.0, last_frame, len(probability_rows)

        last_frame = frame
        crop, _ = crop_roi(frame, roi)
        ref_crop, _ = crop_roi(reference, roi)

        # If the item is removed mid-burst, don't send a stale decision.
        if changed_ratio(crop, ref_crop) < empty_diff:
            return None, 0.0, last_frame, len(probability_rows)

        rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        pil = Image.fromarray(rgb)
        tensor = preprocess(pil).unsqueeze(0).to(device)

        with torch.inference_mode(), torch.autocast(device_type="cuda", dtype=torch.float16):
            logits = model(tensor)
            probs = torch.softmax(logits.float(), dim=1)[0]

        probability_rows.append(probs.detach().cpu().numpy())

        if sample_interval_ms > 0 and sample_idx < frame_count - 1:
            time.sleep(sample_interval_ms / 1000.0)

    if not probability_rows:
        return None, 0.0, last_frame, 0

    # Average all sampled probability vectors: less jumpy than trusting one frame.
    mean_probabilities = np.mean(np.stack(probability_rows, axis=0), axis=0)
    best_idx = int(np.argmax(mean_probabilities))
    return class_names[best_idx], float(mean_probabilities[best_idx]), last_frame, len(probability_rows)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Classify one settled waste item from several consecutive frames and send one Arduino byte. "
            "paper=a, plastic=b, metal=c, other=d."
        )
    )
    parser.add_argument("--model", default=str(MODEL_DIR / "best_model.pt"))
    parser.add_argument("--camera", type=int, default=0, help="External camera index")
    parser.add_argument("--backend", choices=["dshow", "msmf", "any"], default="dshow")
    parser.add_argument("--port", required=True, help="Arduino COM port, e.g. COM5")
    parser.add_argument("--baud", type=int, default=9600)
    parser.add_argument("--burst-frames", type=int, default=5,
                        help="Consecutive frames to classify after the object settles")
    parser.add_argument("--settle-frames", type=int, default=4,
                        help="Number of low-motion frames needed before classifying")
    parser.add_argument("--sample-interval-ms", type=int, default=25,
                        help="Delay between burst samples; 0 means no deliberate delay")
    parser.add_argument("--motion-diff", type=float, default=0.012,
                        help="Max changed-pixel fraction to consider the object settled")
    parser.add_argument("--empty-diff", type=float, default=0.018,
                        help="Max changed-pixel fraction versus empty reference")
    parser.add_argument("--empty-frames", type=int, default=5,
                        help="Consecutive empty frames needed to re-arm automatically")
    parser.add_argument("--empty-ref", default=str(DEFAULT_EMPTY_REF))
    parser.add_argument("--roi", nargs=4, type=float, default=None,
                        metavar=("X", "Y", "W", "H"),
                        help="Optional normalized camera ROI, e.g. --roi 0.15 0.10 0.70 0.80")
    args = parser.parse_args()

    if args.burst_frames < 1 or args.settle_frames < 1 or args.empty_frames < 1:
        raise ValueError("burst-frames, settle-frames, and empty-frames must be >= 1")
    if args.sample_interval_ms < 0:
        raise ValueError("sample-interval-ms must be >= 0")

    model_path = Path(args.model).expanduser().resolve()
    if not model_path.is_file():
        raise FileNotFoundError(
            f"Trained classifier not found: {model_path}. "
            "Train the public4 model first or pass --model with the correct path."
        )
    if not torch.cuda.is_available():
        raise RuntimeError(
            "CUDA is not available in this Python environment. Activate the venv where GPU inference works."
        )

    device = torch.device("cuda:0")
    checkpoint = torch.load(model_path, map_location="cpu", weights_only=True)
    model_name = checkpoint["model_name"]
    class_names = [str(name).lower() for name in checkpoint["class_names"]]
    img_size = int(checkpoint["img_size"])
    mean = checkpoint.get("mean", [0.485, 0.456, 0.406])
    std = checkpoint.get("std", [0.229, 0.224, 0.225])

    if set(class_names) != set(ARDUINO_COMMANDS):
        raise ValueError(
            f"Model classes {class_names} do not match required names: "
            "metal, paper, plastic, other."
        )

    model = build_model(model_name, len(class_names), pretrained=False)
    model.load_state_dict(checkpoint["state_dict"])
    model.to(device).eval()
    preprocess = transforms.Compose([
        transforms.Resize(int(img_size * 1.14)),
        transforms.CenterCrop(img_size),
        transforms.ToTensor(),
        transforms.Normalize(mean, std),
    ])

    empty_ref_path = Path(args.empty_ref).expanduser().resolve()
    reference = cv2.imread(str(empty_ref_path)) if empty_ref_path.is_file() else None
    roi = tuple(args.roi) if args.roi is not None else None

    print("=" * 64)
    print("PUBLIC4 CLASSIFIER -> ARDUINO (SESSION-AWARE)")
    print(f"Model: {model_name}")
    print(f"Model path: {model_path}")
    print(f"Classes: {class_names}")
    print(f"GPU: {torch.cuda.get_device_name(0)}")
    print(f"Arduino port: {args.port} @ {args.baud}")
    print("Commands: paper=a, plastic=b, metal=c, other=d")
    print(f"Burst: {args.burst_frames} frames after {args.settle_frames} settled frames")
    print("Arduino controls camera with CAMERA_START / CAMERA_STOP messages.")
    print("Keyboard: B=save empty reference, Q=quit the Python system.")

    try:
        board = serial.Serial(args.port, args.baud, timeout=0.03, write_timeout=1)
    except serial.SerialException as exc:
        raise RuntimeError(
            f"Could not open Arduino port {args.port}. Check Device Manager and close Arduino Serial Monitor."
        ) from exc

    # Opening an Uno serial port normally resets it. Do not clear the input buffer;
    # BOOT_OK and CAMERA_START emitted by setup() must remain available to Python.
    time.sleep(2.0)

    cap: cv2.VideoCapture | None = None
    camera_enabled = False  # set True only after receiving CAMERA_START from the Arduino
    candidate_settle = 0
    empty_streak = 0
    sent_for_current_item = False
    previous_crop: np.ndarray | None = None
    status = "WAITING FOR ARDUINO CAMERA_START"
    last_predicted: str | None = None
    last_confidence = 0.0

    try:
        while True:
            camera_enabled = poll_arduino(board, camera_enabled)

            # A star (*) at the Arduino keypad sends CAMERA_STOP. Close the camera
            # and make sure no more inference or command sends happen in this state.
            if not camera_enabled:
                if cap is not None:
                    cap.release()
                    cap = None
                    cv2.destroyAllWindows()
                    print("Camera stopped by Arduino. Waiting for CAMERA_START...")
                candidate_settle = 0
                empty_streak = 0
                previous_crop = None
                time.sleep(0.02)
                continue

            # Camera is enabled by Arduino at boot, before ID entry. On the next
            # session, it is reopened as soon as the user starts entering an ID.
            if cap is None:
                cap = open_camera(args.camera, args.backend)
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                candidate_settle = 0
                empty_streak = 0
                previous_crop = None
                print("Camera active. It will classify before ID entry until Arduino sends CAMERA_STOP.")
                if reference is None:
                    status = "KEEP BASKET EMPTY, PRESS B TO CALIBRATE"
                else:
                    status = "EMPTY REFERENCE LOADED"

            ok, frame = cap.read()
            if not ok or frame is None:
                status = "CAMERA READ FAILED"
                time.sleep(0.02)
                continue

            display = frame.copy()
            crop, roi_xyxy = crop_roi(frame, roi)
            last_predicted = None
            last_confidence = 0.0

            if reference is None:
                status = "KEEP BASKET EMPTY, PRESS B TO CALIBRATE"
            else:
                ref_crop, _ = crop_roi(reference, roi)
                is_empty = changed_ratio(crop, ref_crop) < args.empty_diff

                if is_empty:
                    empty_streak += 1
                    candidate_settle = 0
                    previous_crop = crop.copy()
                    if empty_streak >= args.empty_frames:
                        sent_for_current_item = False
                        status = "EMPTY SCENE - READY FOR NEXT ITEM"
                    else:
                        status = f"WAITING FOR EMPTY SCENE {empty_streak}/{args.empty_frames}"

                else:
                    empty_streak = 0

                    if sent_for_current_item:
                        status = "WAITING FOR ITEM TO FALL / SCENE TO CLEAR"
                        candidate_settle = 0
                    else:
                        if previous_crop is None:
                            motion = 1.0
                        else:
                            motion = changed_ratio(crop, previous_crop)

                        if motion <= args.motion_diff:
                            candidate_settle += 1
                        else:
                            candidate_settle = 0

                        status = f"OBJECT SETTLING {candidate_settle}/{args.settle_frames}"
                        previous_crop = crop.copy()

                        if candidate_settle >= args.settle_frames:
                            # Classify a burst, then choose the highest mean probability.
                            status = f"ANALYZING {args.burst_frames} FRAMES..."
                            cv2.putText(
                                display, status, (20, 42), cv2.FONT_HERSHEY_SIMPLEX,
                                0.85, (0, 220, 255), 2, cv2.LINE_AA,
                            )
                            cv2.imshow("Waste Classifier - Arduino", display)
                            cv2.waitKey(1)

                            predicted, confidence, burst_last_frame, sampled = classify_burst(
                                cap=cap,
                                model=model,
                                preprocess=preprocess,
                                class_names=class_names,
                                device=device,
                                frame_count=args.burst_frames,
                                sample_interval_ms=args.sample_interval_ms,
                                reference=reference,
                                roi=roi,
                                empty_diff=args.empty_diff,
                            )

                            # A session can end while burst inference is running.
                            camera_enabled = poll_arduino(board, camera_enabled)
                            if not camera_enabled:
                                status = "SESSION ENDED - CAMERA STOPPED"
                                continue

                            if burst_last_frame is not None:
                                frame = burst_last_frame
                                display = frame.copy()
                                crop, roi_xyxy = crop_roi(frame, roi)
                                previous_crop = crop.copy()

                            if predicted is None:
                                candidate_settle = 0
                                status = "ITEM MOVED OR LEFT - WAITING"
                            else:
                                command = ARDUINO_COMMANDS[predicted]
                                board.write(command.encode("ascii"))  # exactly one byte, no newline
                                board.flush()
                                sent_for_current_item = True
                                last_predicted = predicted
                                last_confidence = confidence
                                status = (
                                    f"SENT '{command}' {predicted.upper()} "
                                    f"{confidence * 100:.1f}% ({sampled} frames)"
                                )
                                print(
                                    f"Sent {command!r} for {predicted.upper()}; "
                                    f"mean probability={confidence:.3f}; sampled={sampled}. "
                                    "Waiting for the saved empty scene to return; "
                                    "the next item will be handled automatically."
                                )
                            candidate_settle = 0

            if roi_xyxy is not None:
                x1, y1, x2, y2 = roi_xyxy
                cv2.rectangle(display, (x1, y1), (x2, y2), (0, 255, 255), 2)

            if last_predicted is not None:
                cv2.putText(
                    display,
                    f"{last_predicted.upper()} {last_confidence * 100:.1f}%",
                    (20, 42), cv2.FONT_HERSHEY_SIMPLEX, 0.9,
                    (0, 230, 0), 2, cv2.LINE_AA,
                )

            cv2.rectangle(
                display, (10, 53), (min(display.shape[1] - 10, 1150), 96),
                (25, 25, 25), -1,
            )
            cv2.putText(
                display, status[:108], (20, 82), cv2.FONT_HERSHEY_SIMPLEX,
                0.70, (0, 220, 255), 2, cv2.LINE_AA,
            )
            cv2.imshow("Waste Classifier - Arduino", display)

            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), ord("Q")):
                print("Q pressed. Shutting down Python camera/serial system.")
                break
            if key in (ord("b"), ord("B")):
                empty_ref_path.parent.mkdir(parents=True, exist_ok=True)
                if not cv2.imwrite(str(empty_ref_path), frame):
                    raise RuntimeError(f"Could not save empty reference to {empty_ref_path}")
                reference = frame.copy()
                sent_for_current_item = False
                empty_streak = args.empty_frames
                candidate_settle = 0
                previous_crop = None
                print(f"Saved empty reference: {empty_ref_path}")
                print("Only press B when the basket/surface is completely empty and lighting is fixed.")

    finally:
        if cap is not None:
            cap.release()
        board.close()
        cv2.destroyAllWindows()
        print("Python camera and serial connection closed.")


if __name__ == "__main__":
    main()
