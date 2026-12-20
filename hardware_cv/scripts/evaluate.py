from __future__ import annotations

import argparse
from pathlib import Path

import torch

from train_compare import DATA_ROOT, MODEL_DIR, evaluate_checkpoint

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate the selected classifier on the held-out test split.")
    parser.add_argument("--model", default=str(MODEL_DIR / "best_model.pt"))
    parser.add_argument("--data", default=str(DATA_ROOT))
    parser.add_argument("--batch-size", type=int, default=16)
    args = parser.parse_args()

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available. Run scripts/check_gpu.py first.")
    model_path = Path(args.model).expanduser().resolve()
    data_root = Path(args.data).expanduser().resolve()
    if not model_path.is_file():
        raise FileNotFoundError(f"Model checkpoint not found: {model_path}. Run train_compare.py first.")
    evaluate_checkpoint(model_path, data_root, torch.device("cuda:0"), max(1, args.batch_size))


if __name__ == "__main__":
    main()
