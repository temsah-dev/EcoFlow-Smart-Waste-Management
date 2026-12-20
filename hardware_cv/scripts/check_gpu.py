from __future__ import annotations


def main() -> None:
    try:
        import torch
        import torchvision
    except Exception as exc:
        raise RuntimeError(
            "Could not import torch/torchvision. Make sure this venv contains a CUDA-enabled "
            "PyTorch build and a matching torchvision installation."
        ) from exc

    print(f"Python PyTorch: {torch.__version__}")
    print(f"Torchvision: {torchvision.__version__}")
    print(f"CUDA available: {torch.cuda.is_available()}")
    print(f"PyTorch CUDA runtime: {torch.version.cuda}")

    if not torch.cuda.is_available():
        raise RuntimeError(
            "CUDA is not available. Do not start training yet. Activate the venv where "
            "your RTX 4060 already worked and rerun this script."
        )

    print(f"GPU: {torch.cuda.get_device_name(0)}")
    print(f"VRAM: {torch.cuda.get_device_properties(0).total_memory / (1024**3):.2f} GB")
    x = torch.randn(512, 512, device="cuda")
    y = x @ x
    torch.cuda.synchronize()
    print(f"CUDA test: OK ({y.device})")


if __name__ == "__main__":
    main()
