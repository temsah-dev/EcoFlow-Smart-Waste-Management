from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image, ImageFile

from data_common import (
    TARGET_CLASSES,
    direct_class_dirs,
    direct_split_dirs,
    find_dataset_layout,
    image_files,
    map_to_target_class,
    read_yolo_names,
)

ImageFile.LOAD_TRUNCATED_IMAGES = True
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "public4"
DEFAULT_OUTPUT = ROOT / "data" / "prepared"
SPLITS = ("train", "val", "test")
SEED = 42


def safe_verify(path: Path) -> bool:
    try:
        with Image.open(path) as im:
            im.verify()
        return True
    except Exception:
        print(f"WARNING: skipping unreadable image: {path}")
        return False


def destination_name(source_root: Path, path: Path) -> str:
    try:
        relative = str(path.relative_to(source_root)).replace("\\", "/")
    except ValueError:
        relative = str(path)
    digest = hashlib.sha1(relative.encode("utf-8", errors="ignore")).hexdigest()[:12]
    return f"{path.stem[:60]}_{digest}{path.suffix.lower()}"


def create_output(output: Path) -> None:
    if output.exists():
        print(f"Removing previously generated output only: {output}")
        shutil.rmtree(output)
    for split in SPLITS:
        for cls in TARGET_CLASSES:
            (output / split / cls).mkdir(parents=True, exist_ok=True)


def split_list(items: list, ratios=(0.70, 0.15, 0.15), rng: random.Random | None = None):
    rng = rng or random.Random(SEED)
    items = list(items)
    rng.shuffle(items)
    n = len(items)
    if n == 0:
        return [], [], []
    if n == 1:
        return items, [], []
    if n == 2:
        return items[:1], [], items[1:]
    n_train = max(1, int(n * ratios[0]))
    n_val = max(1, int(n * ratios[1]))
    if n_train + n_val >= n:
        n_train = max(1, n - 2)
        n_val = 1
    return items[:n_train], items[n_train:n_train + n_val], items[n_train + n_val:]


def split_by_group(records: list[tuple[str, Path]], ratios=(0.70, 0.15, 0.15)) -> dict[str, list[tuple[str, Path]]]:
    groups: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    for record in records:
        groups[record[0]].append(record)
    output = {name: [] for name in SPLITS}
    rng = random.Random(SEED)
    for group in sorted(groups):
        a, b, c = split_list(groups[group], ratios, rng)
        output["train"].extend(a)
        output["val"].extend(b)
        output["test"].extend(c)
    return output


def records_for_classification(folder: Path) -> list[tuple[str, Path]]:
    records: list[tuple[str, Path]] = []
    for class_dir in direct_class_dirs(folder):
        imgs = image_files(class_dir)
        records.extend((class_dir.name, p) for p in imgs)
    return records


def prepare_classification(source_root: Path, output: Path, layout: str) -> dict:
    if layout == "split_classification":
        split_paths = direct_split_dirs(source_root)
        collected = {split: records_for_classification(path) for split, path in split_paths.items()}
        train_records = collected.get("train", [])
        val_records = collected.get("val", [])
        test_records = collected.get("test", [])
        if not train_records:
            raise RuntimeError(f"No training images found under {source_root / 'train'}")

        if "val" in split_paths and "test" in split_paths:
            splits = {"train": train_records, "val": val_records, "test": test_records}
        elif "val" in split_paths:
            # A clear per-source-class split of original train data into train and test.
            grouped = defaultdict(list)
            for rec in train_records:
                grouped[rec[0]].append(rec)
            train_new, test_new = [], []
            rng = random.Random(SEED)
            for cls in sorted(grouped):
                kept, _, held = split_list(grouped[cls], (0.85, 0.0, 0.15), rng)
                train_new.extend(kept)
                test_new.extend(held)
            splits = {"train": train_new, "val": val_records, "test": test_new}
        elif "test" in split_paths:
            grouped = defaultdict(list)
            for rec in train_records:
                grouped[rec[0]].append(rec)
            train_new, val_new = [], []
            rng = random.Random(SEED)
            for cls in sorted(grouped):
                kept, _, held = split_list(grouped[cls], (0.85, 0.0, 0.15), rng)
                train_new.extend(kept)
                val_new.extend(held)
            splits = {"train": train_new, "val": val_new, "test": test_records}
        else:
            splits = split_by_group(train_records)
    else:
        all_records = records_for_classification(source_root)
        if not all_records:
            raise RuntimeError(f"No class-folder images found under {source_root}")
        splits = split_by_group(all_records)

    source_to_target: dict[str, str] = {}
    bad_images = 0
    for split in SPLITS:
        for source_class, src in splits.get(split, []):
            target = map_to_target_class(source_class)
            source_to_target[source_class] = target if target is not None else "ignored_empty_background"
            if target is None:
                continue
            if not safe_verify(src):
                bad_images += 1
                continue
            destination = output / split / target / destination_name(source_root, src)
            shutil.copy2(src, destination)

    return {"format": "classification_folders", "source_to_target": source_to_target, "unreadable_skipped": bad_images}


def find_yaml(root: Path) -> Path:
    for candidate in (root / "data.yaml", root / "data.yml", root.parent / "data.yaml", root.parent / "data.yml"):
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"Could not find data.yaml near YOLO dataset root: {root}")


def image_split_paths(root: Path) -> dict[str, Path]:
    return {split: p / "images" for split, p in direct_split_dirs(root).items() if (p / "images").is_dir()}


def prepare_yolo_crops(source_root: Path, output: Path) -> dict:
    yaml_path = find_yaml(source_root)
    names = read_yolo_names(yaml_path)
    split_image_dirs = image_split_paths(source_root)
    collected = {split: image_files(path) for split, path in split_image_dirs.items()}
    train_images = collected.get("train", [])
    val_images = collected.get("val", [])
    test_images = collected.get("test", [])
    if not train_images:
        raise RuntimeError(f"No images found in {source_root / 'train' / 'images'}")

    rng = random.Random(SEED)
    if "val" in collected and "test" in collected:
        splits = {"train": train_images, "val": val_images, "test": test_images}
    elif "val" in collected:
        kept, _, held = split_list(train_images, (0.85, 0.0, 0.15), rng)
        splits = {"train": kept, "val": val_images, "test": held}
    elif "test" in collected:
        kept, _, held = split_list(train_images, (0.85, 0.0, 0.15), rng)
        splits = {"train": kept, "val": held, "test": test_images}
    else:
        splits = dict(zip(SPLITS, split_list(train_images, (0.70, 0.15, 0.15), rng)))

    source_to_target = {name: (map_to_target_class(name) or "ignored_empty_background") for name in names}
    crops_per_split = Counter()
    skipped_boxes = 0

    for split, images in splits.items():
        for img_index, img_path in enumerate(images, start=1):
            # Each source image keeps its matching labels beside its own split/images folder.
            label_dir = img_path.parent.parent / "labels"
            if not safe_verify(img_path):
                continue
            label_path = label_dir / f"{img_path.stem}.txt"
            if not label_path.exists():
                continue
            try:
                with Image.open(img_path) as im:
                    rgb = im.convert("RGB")
                    width, height = rgb.size
                    lines = label_path.read_text(encoding="utf-8-sig").splitlines()
                    box_index = 0
                    for line in lines:
                        parts = line.strip().split()
                        if len(parts) < 5:
                            continue
                        class_id = int(float(parts[0]))
                        if class_id < 0 or class_id >= len(names):
                            skipped_boxes += 1
                            continue
                        xc, yc, bw, bh = map(float, parts[1:5])
                        x1 = max(0, int((xc - bw / 2) * width))
                        y1 = max(0, int((yc - bh / 2) * height))
                        x2 = min(width, int((xc + bw / 2) * width))
                        y2 = min(height, int((yc + bh / 2) * height))
                        if x2 - x1 < 3 or y2 - y1 < 3:
                            skipped_boxes += 1
                            continue
                        target = map_to_target_class(names[class_id])
                        if target is None:
                            continue
                        crop = rgb.crop((x1, y1, x2, y2))
                        digest = hashlib.sha1(f"{split}/{img_path.name}/{box_index}".encode()).hexdigest()[:10]
                        out_path = output / split / target / f"crop_{img_path.stem[:40]}_{digest}.jpg"
                        crop.save(out_path, quality=95)
                        crops_per_split[split] += 1
                        box_index += 1
            except Exception as exc:
                print(f"WARNING: failed to crop labels for {img_path}: {exc}")

            if img_index % 500 == 0 or img_index == len(images):
                print(f"  {split}: processed {img_index}/{len(images)} source images; crops so far={crops_per_split[split]}")

    return {
        "format": "yolo_boxes_cropped_for_classification",
        "source_to_target": source_to_target,
        "source_class_names": names,
        "crops_per_split": dict(crops_per_split),
        "invalid_boxes_skipped": skipped_boxes,
        "source_yaml": str(yaml_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare public4 for four-class image classification.")
    parser.add_argument("--source", default=str(DEFAULT_SOURCE), help="Dataset directory; default is project/public4")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="Prepared dataset output directory")
    args = parser.parse_args()
    source = Path(args.source).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()

    # Never let the cleanup of generated output delete/overwrite the source dataset.
    if output == source or output in source.parents or source in output.parents:
        raise ValueError(
            f"Unsafe paths: output ({output}) and source ({source}) must be separate, non-nested folders. "
            "Keep output at project/data/prepared and leave public4 untouched."
        )

    layout, dataset_root = find_dataset_layout(source)
    print(f"Detected layout: {layout}")
    print(f"Source dataset root: {dataset_root}")
    print(f"Prepared output: {output}")
    create_output(output)

    if layout == "yolo":
        metadata = prepare_yolo_crops(dataset_root, output)
        if metadata.get("source_yaml"):
            print("\nSource YOLO labels converted into individual cropped object images.")
    else:
        metadata = prepare_classification(dataset_root, output, layout)

    counts: dict[str, dict[str, int]] = {}
    for split in SPLITS:
        counts[split] = {}
        for cls in TARGET_CLASSES:
            count = len(image_files(output / split / cls))
            counts[split][cls] = count
            print(f"{split:5} | {cls:7} | {count:6} images")

    missing = [cls for cls in TARGET_CLASSES if counts["train"][cls] == 0]
    if missing:
        report_path = output / "prepare_report.json"
        metadata["counts"] = counts
        report_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        raise RuntimeError(
            f"No training samples were mapped to: {missing}. The dataset must contain examples for all four target classes. "
            f"Review source folder names and mapping in scripts/data_common.py. A report was saved to {report_path}."
        )

    metadata["counts"] = counts
    metadata["target_classes"] = TARGET_CLASSES
    metadata["seed"] = SEED
    (output / "prepare_report.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    print("\nSUCCESS: prepared dataset is ready.")
    print(f"Output: {output}")
    print("Classes: metal, paper, plastic, other")
    print("The source dataset was not modified.")
    print("Next: python scripts/train_compare.py --smoke-test --models convnext_tiny")


if __name__ == "__main__":
    main()
