from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np
import torch
from PIL import Image
from torchvision import transforms

from train_compare import MODEL_DIR, build_model

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EMPTY_REF = ROOT / "data" / "empty_reference.jpg"


def open_camera(index: int, backend_name: str) -> cv2.VideoCapture:
    backends = {
        "dshow": [cv2.CAP_DSHOW],
        "msmf": [cv2.CAP_MSMF],
        "any": [cv2.CAP_ANY, cv2.CAP_DSHOW, cv2.CAP_MSMF],
    }
    for backend in backends[backend_name]:
        cap = cv2.VideoCapture(index, backend)
        if cap.isOpened():
            ok, frame = cap.read()
            if ok and frame is not None:
                print(f"Camera opened: index={index}, backend={cap.getBackendName()}")
                return cap
        cap.release()
    raise RuntimeError(
        f"Could not open camera index {index} with backend={backend_name}. "
        "Try --camera 1 or --backend msmf."
    )


def crop_roi(frame: np.ndarray, roi: tuple[float, float, float, float] | None) -> tuple[np.ndarray, tuple[int, int, int, int] | None]:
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
    if reference_bgr.shape[:2] != current_bgr.shape[:2]:
        reference_bgr = cv2.resize(reference_bgr, (current_bgr.shape[1], current_bgr.shape[0]))
    current = cv2.cvtColor(current_bgr, cv2.COLOR_BGR2GRAY)
    reference = cv2.cvtColor(reference_bgr, cv2.COLOR_BGR2GRAY)
    current = cv2.GaussianBlur(current, (5, 5), 0)
    reference = cv2.GaussianBlur(reference, (5, 5), 0)
    diff = cv2.absdiff(current, reference)
    _, mask = cv2.threshold(diff, 24, 255, cv2.THRESH_BINARY)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), dtype=np.uint8))
    return float(np.count_nonzero(mask) / mask.size)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the chosen 4-class classifier on a webcam.")
    parser.add_argument("--model", default=str(MODEL_DIR / "best_model.pt"))
    parser.add_argument("--camera", type=int, default=0, help="Camera index; set this to the external webcam's working index")
    parser.add_argument("--backend", choices=["dshow", "msmf", "any"], default="dshow")
    parser.add_argument("--threshold", type=float, default=0.65, help="Below this max softmax probability, show UNCERTAIN")
    parser.add_argument("--empty-diff", type=float, default=0.018, help="Max changed-pixel ratio to treat frame as matching empty background")
    parser.add_argument("--empty-ref", default=str(DEFAULT_EMPTY_REF))
    parser.add_argument("--roi", nargs=4, type=float, default=None, metavar=("X", "Y", "W", "H"), help="Optional normalized ROI, e.g. --roi 0.15 0.10 0.70 0.80")
    args = parser.parse_args()

    model_path = Path(args.model).expanduser().resolve()
    if not model_path.is_file():
        raise FileNotFoundError(f"Trained model not found: {model_path}. Run scripts/train_compare.py first.")
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available. Run scripts/check_gpu.py.")

    device = torch.device("cuda:0")
    checkpoint = torch.load(model_path, map_location="cpu", weights_only=True)
    model_name = checkpoint["model_name"]
    class_names = checkpoint["class_names"]
    img_size = int(checkpoint["img_size"])
    mean = checkpoint.get("mean", [0.485, 0.456, 0.406])
    std = checkpoint.get("std", [0.229, 0.224, 0.225])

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
    if reference is None:
        print("No empty-basket reference found. Press B while the basket is empty to save one during this session.")
    else:
        print(f"Empty reference loaded: {empty_ref_path}")

    print(f"Model: {model_name}")
    print(f"Model path: {model_path}")
    print(f"Classes: {class_names}")
    print(f"GPU: {torch.cuda.get_device_name(0)}")
    print("Keys: Q = quit, B = save current frame as empty-basket reference")
    cap = open_camera(args.camera, args.backend)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
    roi = tuple(args.roi) if args.roi is not None else None

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                print("Could not read camera frame.")
                break
            crop, roi_xyxy = crop_roi(frame, roi)
            status_text = ""
            label_text = ""
            confidence = 0.0

            if reference is not None:
                ref_crop, _ = crop_roi(reference, roi)
                diff = changed_ratio(crop, ref_crop)
                if diff < args.empty_diff:
                    status_text = f"EMPTY / NO ITEM  (diff={diff:.3f})"
                else:
                    status_text = f"ITEM CHANGED (diff={diff:.3f})"

            is_empty = status_text.startswith("EMPTY")
            if not is_empty:
                rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
                pil = Image.fromarray(rgb)
                tensor = preprocess(pil).unsqueeze(0).to(device)
                with torch.inference_mode(), torch.autocast(device_type="cuda", dtype=torch.float16):
                    logits = model(tensor)
                    probs = torch.softmax(logits.float(), dim=1)[0]
                confidence_tensor, class_idx_tensor = probs.max(dim=0)
                confidence = float(confidence_tensor.item())
                class_idx = int(class_idx_tensor.item())
                class_name = class_names[class_idx]
                if confidence >= args.threshold:
                    label_text = f"{class_name.upper()}  {confidence * 100:.1f}%"
                else:
                    label_text = f"UNCERTAIN  {class_name.upper()} {confidence * 100:.1f}%"
            else:
                label_text = "EMPTY / NO ITEM"

            display = frame.copy()
            if roi_xyxy is not None:
                x1, y1, x2, y2 = roi_xyxy
                cv2.rectangle(display, (x1, y1), (x2, y2), (0, 255, 255), 2)
            color = (0, 220, 0) if confidence >= args.threshold and not is_empty else (0, 180, 255)
            cv2.rectangle(display, (10, 10), (min(display.shape[1] - 10, 550), 62), (20, 20, 20), -1)
            cv2.putText(display, label_text, (22, 45), cv2.FONT_HERSHEY_SIMPLEX, 0.9, color, 2, cv2.LINE_AA)
            cv2.imshow("Public4 Waste Classification", display)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                break
            if key in (ord("b"), ord("B")):
                empty_ref_path.parent.mkdir(parents=True, exist_ok=True)
                if not cv2.imwrite(str(empty_ref_path), frame):
                    raise RuntimeError(f"Could not save empty reference to {empty_ref_path}")
                reference = frame.copy()
                print(f"Saved empty reference: {empty_ref_path}. Keep camera position and lighting fixed.")
    finally:
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
