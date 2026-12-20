from __future__ import annotations

import argparse
from pathlib import Path

from data_common import (
    direct_class_dirs,
    direct_split_dirs,
    find_dataset_layout,
    image_files,
    map_to_target_class,
    print_directory_summary,
    read_yolo_names,
)

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect public4 before preparing it.")
    parser.add_argument("--source", default=str(ROOT / "public4"), help="Dataset folder (default: project/public4)")
    args = parser.parse_args()
    source = Path(args.source).expanduser().resolve()

    print_directory_summary(source, max_depth=3)
    kind, root = find_dataset_layout(source)
    print("\nDetected layout:", kind)
    print("Detected dataset root:", root)

    if kind == "yolo":
        yaml_path = root / "data.yaml"
        if not yaml_path.exists():
            candidates = [root / "data.yml", root.parent / "data.yaml", root.parent / "data.yml"]
            yaml_path = next((p for p in candidates if p.exists()), yaml_path)
        if yaml_path.exists():
            names = read_yolo_names(yaml_path)
            print("\nYOLO source classes -> classifier categories:")
            for idx, name in enumerate(names):
                print(f"  {idx}: {name} -> {map_to_target_class(name)}")
        else:
            print("WARNING: YOLO split structure detected but data.yaml was not found beside it.")
        print("The prepare script will crop each annotated box into an individual classification image.")
    elif kind == "split_classification":
        print("\nSource classes by split:")
        for split, folder in direct_split_dirs(root).items():
            print(f"  {split}: {folder}")
            for class_dir in direct_class_dirs(folder):
                print(f"    {class_dir.name:24} {len(image_files(class_dir)):6} images -> {map_to_target_class(class_dir.name)}")
    else:
        print("\nSource class folders:")
        for class_dir in direct_class_dirs(root):
            print(f"  {class_dir.name:24} {len(image_files(class_dir)):6} images -> {map_to_target_class(class_dir.name)}")

    print("\nTarget classes: metal, paper, plastic, other")
    print("Next command: python scripts/prepare_dataset.py")


if __name__ == "__main__":
    main()
