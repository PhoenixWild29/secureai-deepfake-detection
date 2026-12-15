"""ResNet production checkpoints must load with torch.load(weights_only=True)."""

from __future__ import annotations

from pathlib import Path

import pytest

torch = pytest.importorskip("torch")

_REPO_ROOT = Path(__file__).resolve().parents[1]
_RESNET_CHECKPOINTS = (
    _REPO_ROOT / "ai_model" / "resnet_resnet50_best.pth",
    _REPO_ROOT / "ai_model" / "resnet_resnet50_final.pth",
)


@pytest.mark.parametrize("path", _RESNET_CHECKPOINTS, ids=lambda p: p.name)
def test_resnet_checkpoint_loads_weights_only(path: Path) -> None:
    if not path.is_file():
        pytest.skip(f"checkpoint not in repo: {path.name}")

    state = torch.load(path, map_location="cpu", weights_only=True)
    assert isinstance(state, dict)
    assert state, f"empty state dict from {path.name}"
    # Production ResNet weights use a 'model.' prefix on parameter keys.
    sample_key = next(iter(state))
    assert isinstance(state[sample_key], torch.Tensor)
