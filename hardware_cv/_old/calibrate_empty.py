from __future__ import annotations

import argparse
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "data" / "empty_reference.jpg"


def main() -> None:
    parser = argparse.ArgumentParser(description="Save a reference image of the empty basket.")
    parser.add_argument("--camera", type=int, default=0, help="OpenCV camera index; default 0")
    parser.add_argument("--backend", choices=["dshow", "msmf", "any"], default="dshow")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args()
    backend = {"dshow": cv2.CAP_DSHOW, "msmf": cv2.CAP_MSMF, "any": cv2.CAP_ANY}[args.backend]
    output = Path(args.output).expanduser().resolve()

    cap = cv2.VideoCapture(args.camera, backend)
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open camera index {args.camera} with backend {args.backend}.")
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
    print("Keep the basket empty and the camera firmly fixed.")
    print("Press S to save the empty-basket reference; Q to quit.")

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                print("Could not read a camera frame.")
                break
            preview = frame.copy()
            cv2.putText(preview, "Empty basket? Press S to save reference", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2, cv2.LINE_AA)
            cv2.imshow("Calibrate Empty Basket", preview)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("s"):
                output.parent.mkdir(parents=True, exist_ok=True)
                if not cv2.imwrite(str(output), frame):
                    raise RuntimeError(f"Could not write reference image: {output}")
                print(f"Saved empty reference: {output}")
                print("You can close this window with Q.")
            elif key == ord("q"):
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
