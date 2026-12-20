from __future__ import annotations

import argparse
import csv
import json
import random
import shutil
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
from PIL import ImageFile
from torch import nn
from torch.utils.data import DataLoader
from torchvision import datasets, models, transforms

ImageFile.LOAD_TRUNCATED_IMAGES = True
ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = ROOT / "data" / "prepared"
MODEL_DIR = ROOT / "models"
REPORT_DIR = ROOT / "reports"
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)

# These three pretrained candidates are practical for an RTX 4060 8 GB.
MODEL_NAMES = ("convnext_tiny", "efficientnet_v2_s", "convnext_small")
DEFAULT_BATCH = {"convnext_tiny": 16, "efficientnet_v2_s": 12, "convnext_small": 8}


def set_seed(seed: int = 42) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def make_transforms(img_size: int) -> tuple[transforms.Compose, transforms.Compose]:
    train_tf = transforms.Compose([
        transforms.RandomResizedCrop(img_size, scale=(0.72, 1.0), ratio=(0.82, 1.22)),
        transforms.RandomHorizontalFlip(p=0.5),
        transforms.RandomRotation(degrees=8),
        transforms.ColorJitter(brightness=0.16, contrast=0.16, saturation=0.12, hue=0.025),
        transforms.ToTensor(),
        transforms.Normalize(MEAN, STD),
    ])
    eval_tf = transforms.Compose([
        transforms.Resize(int(img_size * 1.14)),
        transforms.CenterCrop(img_size),
        transforms.ToTensor(),
        transforms.Normalize(MEAN, STD),
    ])
    return train_tf, eval_tf


def build_model(name: str, num_classes: int, pretrained: bool = True) -> nn.Module:
    """Build a torchvision classifier; pretrained weights are used only for training."""
    if name == "convnext_tiny":
        weights = models.ConvNeXt_Tiny_Weights.DEFAULT if pretrained else None
        model = models.convnext_tiny(weights=weights)
        in_features = model.classifier[-1].in_features
        model.classifier[-1] = nn.Linear(in_features, num_classes)
    elif name == "convnext_small":
        weights = models.ConvNeXt_Small_Weights.DEFAULT if pretrained else None
        model = models.convnext_small(weights=weights)
        in_features = model.classifier[-1].in_features
        model.classifier[-1] = nn.Linear(in_features, num_classes)
    elif name == "efficientnet_v2_s":
        weights = models.EfficientNet_V2_S_Weights.DEFAULT if pretrained else None
        model = models.efficientnet_v2_s(weights=weights)
        in_features = model.classifier[-1].in_features
        model.classifier[-1] = nn.Linear(in_features, num_classes)
    else:
        raise ValueError(f"Unsupported model: {name}. Choose from {MODEL_NAMES}.")
    return model


def get_classifier_module(model: nn.Module) -> nn.Module:
    if hasattr(model, "classifier"):
        return model.classifier
    if hasattr(model, "fc"):
        return model.fc
    raise RuntimeError("Cannot find model classifier head.")


def make_loaders(data_root: Path, img_size: int, batch_size: int):
    train_tf, eval_tf = make_transforms(img_size)
    train_dir, val_dir, test_dir = data_root / "train", data_root / "val", data_root / "test"
    for folder in (train_dir, val_dir, test_dir):
        if not folder.is_dir():
            raise FileNotFoundError(f"Prepared split is missing: {folder}\nRun python scripts/prepare_dataset.py first.")

    train_ds = datasets.ImageFolder(str(train_dir), transform=train_tf)
    val_ds = datasets.ImageFolder(str(val_dir), transform=eval_tf)
    test_ds = datasets.ImageFolder(str(test_dir), transform=eval_tf)

    expected = train_ds.class_to_idx
    if val_ds.class_to_idx != expected or test_ds.class_to_idx != expected:
        raise RuntimeError(
            "Class-to-index mappings differ between train/val/test. Re-run prepare_dataset.py so every split has the same class folders."
        )
    if len(train_ds) == 0 or len(val_ds) == 0 or len(test_ds) == 0:
        raise RuntimeError(
            f"Empty split detected: train={len(train_ds)}, val={len(val_ds)}, test={len(test_ds)}. "
            "The dataset needs train, validation, and test images."
        )

    missing = [c for c in ("metal", "other", "paper", "plastic") if c not in train_ds.class_to_idx or not any(label == train_ds.class_to_idx[c] for _, label in train_ds.samples)]
    if missing:
        raise RuntimeError(f"Training split has no samples for these required classes: {missing}.")

    # Windows-safe default after the prior shared-memory issue; no child workers.
    common = {"batch_size": batch_size, "num_workers": 0, "pin_memory": torch.cuda.is_available()}
    train_loader = DataLoader(train_ds, shuffle=True, drop_last=False, **common)
    val_loader = DataLoader(val_ds, shuffle=False, **common)
    test_loader = DataLoader(test_ds, shuffle=False, **common)
    return train_ds, val_ds, test_ds, train_loader, val_loader, test_loader


def metrics_from_predictions(y_true: list[int], y_pred: list[int], num_classes: int) -> dict[str, Any]:
    confusion = np.zeros((num_classes, num_classes), dtype=np.int64)
    for actual, pred in zip(y_true, y_pred):
        confusion[actual, pred] += 1
    total = int(confusion.sum())
    accuracy = float(np.trace(confusion) / total) if total else 0.0
    per_class = []
    f1s = []
    for i in range(num_classes):
        tp = int(confusion[i, i])
        fp = int(confusion[:, i].sum() - tp)
        fn = int(confusion[i, :].sum() - tp)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        f1s.append(f1)
        per_class.append({"precision": precision, "recall": recall, "f1": f1, "support": int(confusion[i, :].sum())})
    return {
        "accuracy": accuracy,
        "macro_f1": float(np.mean(f1s)) if f1s else 0.0,
        "per_class": per_class,
        "confusion_matrix": confusion.tolist(),
        "samples": total,
    }


def run_eval(model: nn.Module, loader: DataLoader, device: torch.device, num_classes: int) -> tuple[float, dict[str, Any]]:
    model.eval()
    loss_sum = 0.0
    count = 0
    y_true: list[int] = []
    y_pred: list[int] = []
    criterion = nn.CrossEntropyLoss()
    use_amp = device.type == "cuda"
    with torch.inference_mode():
        for images, labels in loader:
            images = images.to(device, non_blocking=use_amp)
            labels = labels.to(device, non_blocking=use_amp)
            with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=use_amp):
                logits = model(images)
                loss = criterion(logits, labels)
            batch_n = int(labels.size(0))
            loss_sum += float(loss.item()) * batch_n
            count += batch_n
            preds = logits.argmax(dim=1)
            y_true.extend(labels.detach().cpu().tolist())
            y_pred.extend(preds.detach().cpu().tolist())
    stats = metrics_from_predictions(y_true, y_pred, num_classes)
    stats["loss"] = loss_sum / max(count, 1)
    return stats["loss"], stats


def save_checkpoint(path: Path, model: nn.Module, model_name: str, class_names: list[str], img_size: int, stats: dict[str, Any], epoch: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(".tmp")
    torch.save({
        "model_name": model_name,
        "state_dict": model.state_dict(),
        "class_names": list(class_names),
        "img_size": int(img_size),
        "mean": list(MEAN),
        "std": list(STD),
        "best_epoch": int(epoch),
        "best_val_accuracy": float(stats["accuracy"]),
        "best_val_macro_f1": float(stats["macro_f1"]),
    }, temp_path)
    temp_path.replace(path)


def train_one_model(
    model_name: str,
    data_root: Path,
    device: torch.device,
    epochs: int,
    img_size: int,
    patience: int,
    custom_batch: int | None,
    smoke_test: bool,
) -> dict[str, Any]:
    batch_size = custom_batch or DEFAULT_BATCH[model_name]
    train_ds, val_ds, test_ds, train_loader, val_loader, test_loader = make_loaders(data_root, img_size, batch_size)
    classes = list(train_ds.classes)
    if smoke_test:
        model = build_model(model_name, len(classes), pretrained=True).to(device)
        model.train()
        images, labels = next(iter(train_loader))
        images, labels = images.to(device), labels.to(device)
        model.zero_grad(set_to_none=True)
        with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=device.type == "cuda"):
            out = model(images)
            loss = nn.CrossEntropyLoss()(out, labels)
        loss.backward()
        if device.type == "cuda":
            torch.cuda.synchronize()
        print(f"SMOKE TEST OK: {model_name}, batch={batch_size}, image={tuple(images.shape)}, loss={loss.item():.4f}")
        del model, images, labels, out, loss
        if device.type == "cuda":
            torch.cuda.empty_cache()
        return {"model": model_name, "smoke_test": True, "train_samples": len(train_ds), "val_samples": len(val_ds), "test_samples": len(test_ds)}

    model = build_model(model_name, len(classes), pretrained=True).to(device)
    classifier = get_classifier_module(model)
    head_ids = {id(p) for p in classifier.parameters()}
    head_params = [p for p in model.parameters() if id(p) in head_ids]
    backbone_params = [p for p in model.parameters() if id(p) not in head_ids]
    optimizer = torch.optim.AdamW(
        [
            {"params": backbone_params, "lr": 1.0e-4},
            {"params": head_params, "lr": 5.0e-4},
        ],
        weight_decay=1.0e-4,
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(epochs, 1))
    counts = np.bincount(np.array(train_ds.targets), minlength=len(classes)).astype(np.float64)
    if np.any(counts == 0):
        raise RuntimeError(f"A class has zero images in train: {dict(zip(classes, counts.astype(int).tolist()))}")
    class_weights = len(train_ds) / (len(classes) * counts)
    class_weights = class_weights / class_weights.mean()
    criterion = nn.CrossEntropyLoss(weight=torch.tensor(class_weights, dtype=torch.float32, device=device), label_smoothing=0.03)
    use_amp = device.type == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    model_path = MODEL_DIR / f"{model_name}_best.pt"
    best_macro_f1 = -1.0
    best_acc = -1.0
    best_epoch = 0
    bad_epochs = 0
    history = []
    start_time = time.time()
    print(f"\n{'=' * 68}\nTraining {model_name}: train={len(train_ds)}, val={len(val_ds)}, test={len(test_ds)}, batch={batch_size}, size={img_size}\n{'=' * 68}")

    for epoch in range(1, epochs + 1):
        model.train()
        loss_sum = 0.0
        seen = 0
        epoch_start = time.time()
        for step, (images, labels) in enumerate(train_loader, start=1):
            images = images.to(device, non_blocking=use_amp)
            labels = labels.to(device, non_blocking=use_amp)
            optimizer.zero_grad(set_to_none=True)
            with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=use_amp):
                logits = model(images)
                loss = criterion(logits, labels)
            scaler.scale(loss).backward()
            scaler.step(optimizer)
            scaler.update()
            batch_n = int(labels.size(0))
            loss_sum += float(loss.detach().item()) * batch_n
            seen += batch_n
            if step % 50 == 0 or step == len(train_loader):
                print(f"  epoch {epoch:02d}/{epochs} step {step:04d}/{len(train_loader)}", end="\r", flush=True)

        scheduler.step()
        train_loss = loss_sum / max(seen, 1)
        val_loss, val_stats = run_eval(model, val_loader, device, len(classes))
        record = {
            "epoch": epoch,
            "train_loss": train_loss,
            "val_loss": val_loss,
            "val_accuracy": val_stats["accuracy"],
            "val_macro_f1": val_stats["macro_f1"],
            "seconds": time.time() - epoch_start,
        }
        history.append(record)
        print(
            f"\n{model_name} epoch {epoch:02d}/{epochs} | train_loss={train_loss:.4f} | "
            f"val_acc={val_stats['accuracy']:.4f} | val_macro_f1={val_stats['macro_f1']:.4f} | "
            f"val_loss={val_loss:.4f} | {record['seconds']:.1f}s"
        )

        improved = (val_stats["macro_f1"] > best_macro_f1 + 1e-5) or (
            abs(val_stats["macro_f1"] - best_macro_f1) <= 1e-5 and val_stats["accuracy"] > best_acc
        )
        if improved:
            best_macro_f1 = val_stats["macro_f1"]
            best_acc = val_stats["accuracy"]
            best_epoch = epoch
            bad_epochs = 0
            save_checkpoint(model_path, model, model_name, classes, img_size, val_stats, epoch)
        else:
            bad_epochs += 1
        if bad_epochs >= patience:
            print(f"Early stopping {model_name}: no validation macro-F1 improvement for {patience} epochs.")
            break

    history_path = REPORT_DIR / f"history_{model_name}.json"
    history_path.write_text(json.dumps(history, indent=2), encoding="utf-8")
    summary = {
        "model": model_name,
        "checkpoint": str(model_path),
        "best_epoch": best_epoch,
        "best_val_accuracy": best_acc,
        "best_val_macro_f1": best_macro_f1,
        "epochs_completed": len(history),
        "seconds": time.time() - start_time,
        "history": str(history_path),
    }
    print(f"Saved best {model_name} to {model_path}")
    del model, optimizer, scheduler, scaler, train_loader, val_loader, test_loader
    if device.type == "cuda":
        torch.cuda.empty_cache()
    return summary


def load_checkpoint(path: Path, device: torch.device) -> tuple[nn.Module, dict[str, Any]]:
    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    model = build_model(checkpoint["model_name"], len(checkpoint["class_names"]), pretrained=False)
    model.load_state_dict(checkpoint["state_dict"])
    model.to(device).eval()
    return model, checkpoint


def save_confusion_csv(path: Path, matrix: list[list[int]], class_names: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["actual\\predicted", *class_names])
        for cls, row in zip(class_names, matrix):
            writer.writerow([cls, *row])


def save_confusion_png(path: Path, matrix: list[list[int]], class_names: list[str]) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(7, 6))
        ax.imshow(np.asarray(matrix), cmap="Blues")
        ax.set_xticks(range(len(class_names)), class_names, rotation=30, ha="right")
        ax.set_yticks(range(len(class_names)), class_names)
        ax.set_xlabel("Predicted")
        ax.set_ylabel("Actual")
        ax.set_title("Test confusion matrix")
        for i, row in enumerate(matrix):
            for j, val in enumerate(row):
                ax.text(j, i, str(val), ha="center", va="center")
        fig.tight_layout()
        path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(path, dpi=160)
        plt.close(fig)
    except Exception as exc:
        print(f"WARNING: could not write confusion matrix PNG: {exc}")


def evaluate_checkpoint(checkpoint_path: Path, data_root: Path, device: torch.device, batch_size: int = 16) -> dict[str, Any]:
    model, checkpoint = load_checkpoint(checkpoint_path, device)
    _, _, test_ds, _, _, test_loader = make_loaders(data_root, int(checkpoint["img_size"]), batch_size)
    _, stats = run_eval(model, test_loader, device, len(checkpoint["class_names"]))
    stats["class_names"] = checkpoint["class_names"]
    stats["model_name"] = checkpoint["model_name"]
    stats["checkpoint"] = str(checkpoint_path)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORT_DIR / "test_metrics.json"
    report_path.write_text(json.dumps(stats, indent=2), encoding="utf-8")
    save_confusion_csv(REPORT_DIR / "confusion_matrix.csv", stats["confusion_matrix"], stats["class_names"])
    save_confusion_png(REPORT_DIR / "confusion_matrix.png", stats["confusion_matrix"], stats["class_names"])
    print("\nFINAL HELD-OUT TEST RESULTS")
    print(f"Model: {stats['model_name']}")
    print(f"Accuracy: {stats['accuracy']:.4f}")
    print(f"Macro-F1: {stats['macro_f1']:.4f}")
    for name, per_class in zip(stats["class_names"], stats["per_class"]):
        print(f"  {name:8} precision={per_class['precision']:.3f} recall={per_class['recall']:.3f} f1={per_class['f1']:.3f} n={per_class['support']}")
    print(f"Confusion matrix: {REPORT_DIR / 'confusion_matrix.png'}")
    print(f"Metrics JSON: {report_path}")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare pretrained classifiers on public4 and choose by validation macro-F1.")
    parser.add_argument("--data", default=str(DATA_ROOT), help="Prepared dataset root")
    parser.add_argument("--models", nargs="+", default=["all"], choices=["all", *MODEL_NAMES], help="Candidate models or 'all'")
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--patience", type=int, default=7)
    parser.add_argument("--img-size", type=int, default=256)
    parser.add_argument("--batch-size", type=int, default=0, help="Override batch for all models; 0 uses per-model defaults")
    parser.add_argument("--smoke-test", action="store_true", help="Run one forward/backward batch only; do not train/save checkpoints")
    args = parser.parse_args()

    data_root = Path(args.data).expanduser().resolve()
    if not data_root.is_dir():
        raise FileNotFoundError(f"Prepared data folder not found: {data_root}\nRun python scripts/prepare_dataset.py first.")
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available. Run python scripts/check_gpu.py and fix the GPU environment first.")
    device = torch.device("cuda:0")
    set_seed(42)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    names = list(MODEL_NAMES) if "all" in args.models else list(dict.fromkeys(args.models))
    print(f"GPU: {torch.cuda.get_device_name(0)}")
    print(f"Data: {data_root}")
    print(f"Models: {names}")
    print("ImageFolder classes are loaded in alphabetical order: metal, other, paper, plastic.")

    results = []
    for name in names:
        try:
            result = train_one_model(
                name, data_root, device, max(1, args.epochs), args.img_size,
                max(1, args.patience), args.batch_size or None, args.smoke_test,
            )
            results.append(result)
        except torch.cuda.OutOfMemoryError as exc:
            torch.cuda.empty_cache()
            raise RuntimeError(
                f"CUDA ran out of memory while training {name}. Rerun with --batch-size 4, "
                "or try only --models convnext_tiny. The dataset is unchanged."
            ) from exc

    if args.smoke_test:
        print("\nSmoke test complete. If this succeeded, start full training with --models all --epochs 30.")
        return

    summary_path = REPORT_DIR / "model_comparison.json"
    summary_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    if not results:
        raise RuntimeError("No candidate models were trained.")
    winner = max(results, key=lambda r: (r["best_val_macro_f1"], r["best_val_accuracy"]))
    winner_path = Path(winner["checkpoint"])
    best_path = MODEL_DIR / "best_model.pt"
    shutil.copy2(winner_path, best_path)
    winner_info = {
        "chosen_by": "validation macro-F1, accuracy as tie-breaker; test set evaluated only after selection",
        "winner": winner,
        "all_candidates": results,
        "best_model_path": str(best_path),
    }
    (REPORT_DIR / "model_comparison.json").write_text(json.dumps(winner_info, indent=2), encoding="utf-8")
    print(f"\nSelected model from validation: {winner['model']} (macro-F1={winner['best_val_macro_f1']:.4f}, accuracy={winner['best_val_accuracy']:.4f})")
    print(f"Copied selected checkpoint to: {best_path}")
    # The test split is used only after the best candidate has been selected by validation.
    evaluate_checkpoint(best_path, data_root, device, batch_size=args.batch_size or 16)


if __name__ == "__main__":
    main()
