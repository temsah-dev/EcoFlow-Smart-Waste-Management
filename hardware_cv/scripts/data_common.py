from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
TARGET_CLASSES = ["metal", "other", "paper", "plastic"]  # alphabetical for torchvision ImageFolder
SPLIT_ALIASES = {
    "train": "train",
    "training": "train",
    "val": "val",
    "valid": "val",
    "validation": "val",
    "test": "test",
    "testing": "test",
}
IGNORED_DIRS = {
    ".git", ".idea", ".vscode", "__pycache__", "venv", ".venv",
    "node_modules", "runs", "models", "reports", "data", "images", "labels",
}


def normalize_name(name: str) -> str:
    value = Path(str(name)).stem.lower().strip()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def map_to_target_class(source_name: str) -> str | None:
    """Map common waste labels to the requested four target categories."""
    name = normalize_name(source_name)
    tokens = set(name.split())

    # Empty/background images are not a waste-material class. Ignore them; the camera
    # background-reference option handles an empty basket without inventing labels.
    if tokens & {"empty", "background", "blank", "noobject", "none"} or "no object" in name:
        return None

    # Specific classes first. Cardboard belongs to the paper stream by project design.
    if tokens & {"metal", "aluminum", "aluminium", "steel", "iron", "tin", "metallic"}:
        return "metal"
    if tokens & {"paper", "papers", "cardboard", "carton", "cardboardbox", "paperboard", "newspaper", "magazine", "tissue"}:
        return "paper"
    if tokens & {"plastic", "plastics", "polymer", "polyethylene", "polypropylene", "polystyrene", "pet"}:
        return "plastic"

    # All other source labels are routed into the project's catch-all class.
    # This includes glass, biological/organic waste, clothes, shoes, batteries, etc.
    return "other"


def image_files(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    return sorted(
        p for p in folder.rglob("*")
        if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
    )


def candidate_roots(source: Path, max_depth: int = 3) -> list[Path]:
    """Return source and likely nested dataset roots, shallow folders first."""
    roots = [source]
    if not source.is_dir():
        return roots
    frontier = [(source, 0)]
    seen = {source.resolve()}
    while frontier:
        current, depth = frontier.pop(0)
        if depth >= max_depth:
            continue
        try:
            children = sorted(p for p in current.iterdir() if p.is_dir())
        except OSError:
            continue
        for child in children:
            if child.name.lower() in IGNORED_DIRS or child.name.startswith("."):
                continue
            resolved = child.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            roots.append(child)
            frontier.append((child, depth + 1))
    return roots


def direct_split_dirs(root: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    if not root.is_dir():
        return found
    for child in root.iterdir():
        if child.is_dir():
            canonical = SPLIT_ALIASES.get(child.name.lower())
            if canonical and canonical not in found:
                found[canonical] = child
    return found


def has_yolo_detection_layout(root: Path) -> bool:
    if not root.is_dir():
        return False
    splits = direct_split_dirs(root)
    return any(
        (split_path / "images").is_dir() and (split_path / "labels").is_dir()
        for split_path in splits.values()
    )


def direct_class_dirs(root: Path) -> list[Path]:
    """Direct subfolders containing images, excluding dataset split/util folders."""
    if not root.is_dir():
        return []
    result = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if child.name.lower() in SPLIT_ALIASES or child.name.lower() in IGNORED_DIRS:
            continue
        if image_files(child):
            result.append(child)
    return result


def is_classification_split_root(root: Path) -> bool:
    splits = direct_split_dirs(root)
    if "train" not in splits or not ("val" in splits or "test" in splits):
        return False
    return any(direct_class_dirs(split_path) for split_path in splits.values())


def find_dataset_layout(source: Path) -> tuple[str, Path]:
    """Return ('yolo', root), ('split_classification', root), or ('class_folders', root)."""
    if not source.exists():
        raise FileNotFoundError(f"Dataset path does not exist: {source}")
    if not source.is_dir():
        raise NotADirectoryError(f"Dataset path is not a folder: {source}")

    roots = candidate_roots(source)
    for root in roots:
        if has_yolo_detection_layout(root):
            return "yolo", root
    for root in roots:
        if is_classification_split_root(root):
            return "split_classification", root
    for root in roots:
        if direct_class_dirs(root):
            return "class_folders", root

    raise RuntimeError(
        "Could not recognize the dataset layout. Expected either class folders such as "
        "public4/metal/*.jpg, public4/paper/*.jpg, ... or a split layout such as "
        "public4/train/metal/*.jpg and public4/valid/metal/*.jpg. YOLO detection datasets "
        "with train/images + train/labels are also supported. Run inspect_dataset.py and "
        "review the printed tree."
    )


def read_yolo_names(data_yaml: Path) -> list[str]:
    try:
        import yaml
    except ImportError as exc:
        raise RuntimeError("Install PyYAML first: python -m pip install PyYAML") from exc

    with data_yaml.open("r", encoding="utf-8-sig") as f:
        raw = yaml.safe_load(f) or {}
    names = raw.get("names")
    if isinstance(names, dict):
        try:
            return [str(names[k] if k in names else names[str(k)]) for k in range(len(names))]
        except Exception:
            return [str(v) for _, v in sorted(names.items(), key=lambda item: str(item[0]))]
    if isinstance(names, list):
        return [str(n) for n in names]
    raise ValueError(f"Could not read 'names' from {data_yaml}")


def print_directory_summary(root: Path, max_depth: int = 3) -> None:
    print(f"Dataset root: {root}")
    print("Top-level structure and image counts:")
    def walk(folder: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            dirs = sorted(p for p in folder.iterdir() if p.is_dir() and not p.name.startswith("."))
        except OSError:
            return
        for d in dirs:
            count = sum(1 for p in d.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS)
            print("  " * depth + f"- {d.name}/  [{count} images under folder]")
            walk(d, depth + 1)
    walk(root, 0)
