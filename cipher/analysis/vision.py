"""Identify the main object in an image - locally, no cloud vision API.

Uses a local pretrained MobileNetV2 (via torchvision) to classify an image into
one of 1000 ImageNet categories. The model weights (~14 MB) download once on
first use - deliberately, never silently behind airplane_mode - and are read
from torch's cache after that.

When Windows Smart App Control blocks torchvision's compiled extension (it does
on this laptop), the SAME weights are loaded into CIPHER's own copy of the
architecture in _mobilenet.py. Rebuilt 2026-10-07 around the recovered pieces.
"""

from __future__ import annotations

from pathlib import Path

_URL = "https://download.pytorch.org/models/mobilenet_v2-7ebf99e0.pth"


def _cached(url: str) -> bool:
    """True if torch already has this checkpoint on disk."""
    try:
        import torch

        name = url.rsplit("/", 1)[-1]
        return (Path(torch.hub.get_dir()) / "checkpoints" / name).exists()
    except Exception:
        return False


def _offline_refusal(url: str) -> RuntimeError:
    return RuntimeError(
        "The object-recognition weights (~14 MB) are not in torch's "
        "cache, and airplane_mode is ON so CIPHER will not download "
        "them.\n"
        "Either turn airplane_mode off in data/config.json for one "
        "run, or fetch them deliberately:\n"
        f"  python -c \"import torch;"
        f"torch.hub.load_state_dict_from_url('{url}')\"")


def _imagenet_categories() -> list[str]:
    """The 1000 class names, WITHOUT importing torchvision."""
    import importlib.util

    # find_spec LOCATES the package without executing it, so this works even
    # though `import torchvision` raises. Loading _meta.py by path then skips
    # torchvision/__init__.py entirely - which is the part that blows up.
    spec = importlib.util.find_spec("torchvision")
    if spec is None or not spec.submodule_search_locations:
        raise RuntimeError("torchvision is not installed, so the ImageNet "
                           "class names are unavailable.")
    meta_path = Path(list(spec.submodule_search_locations)[0]) / "models" / "_meta.py"
    meta_spec = importlib.util.spec_from_file_location("_cipher_tv_meta", meta_path)
    module = importlib.util.module_from_spec(meta_spec)
    meta_spec.loader.exec_module(module)
    return list(module._IMAGENET_CATEGORIES)


class ObjectRecognizer:
    def __init__(self) -> None:
        self._model = None
        self._preprocess = None
        self._categories: list[str] = []
        self.backend = ""
        self._fallback_reason = ""

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        from .. import OFFLINE
        try:
            import torch  # noqa: F401
            from torchvision.models import mobilenet_v2, MobileNet_V2_Weights
        except Exception as e:           # Smart App Control blocks torchvision/_C.pyd
            self._fallback_reason = f"{type(e).__name__}: {e}"[:160]
            return self._load_builtin(OFFLINE)

        weights = MobileNet_V2_Weights.DEFAULT
        # torchvision downloads these weights on first use. That is fine ONCE,
        # deliberately, but it must never happen silently behind airplane_mode -
        # so under airplane_mode a missing cache is an error explaining the
        # single command that fetches it, not 14 MB leaving the laptop
        # unannounced. Once cached, nothing here touches the network again.
        if OFFLINE and not _cached(weights.url):
            raise _offline_refusal(weights.url)
        self._model = mobilenet_v2(weights=weights).eval()
        self._preprocess = weights.transforms()
        self._categories = weights.meta["categories"]
        self.backend = "torchvision"

    def _load_builtin(self, offline: bool) -> None:
        import torch
        from . import _mobilenet

        url = _URL
        ckpt = Path(torch.hub.get_dir()) / "checkpoints" / url.rsplit("/", 1)[-1]
        if not ckpt.exists():
            if offline:
                raise _offline_refusal(url)
            torch.hub.load_state_dict_from_url(url)      # deliberate, one time
        if not ckpt.exists():
            raise RuntimeError(
                f"torchvision is unusable ({self._fallback_reason}) and the "
                f"cached weights are not at {ckpt}.")
        self._model = _mobilenet.load(str(ckpt))
        self._preprocess = _mobilenet.preprocess
        self._categories = _imagenet_categories()
        self.backend = "builtin"
        # Say so. A fallback nobody is told about is how a subtly different
        # model ends up being trusted as the real one - it loads the SAME
        # weights, but that claim should be visible, not assumed.
        print(f"  (torchvision unusable: {self._fallback_reason}\n"
              f"   using CIPHER's built-in MobileNetV2 with the same weights)")

    def classify(self, path: str, topk: int = 3) -> list[tuple[str, float]]:
        import torch
        from PIL import Image

        self._ensure_loaded()
        img = Image.open(path).convert("RGB")
        batch = self._preprocess(img)
        if batch.dim() == 3:                     # torchvision transforms: no batch dim
            batch = batch.unsqueeze(0)
        with torch.no_grad():
            probs = torch.softmax(self._model(batch)[0], dim=0)
        top = torch.topk(probs, topk)
        return [(self._categories[i], float(p)) for p, i in zip(top.values, top.indices)]

    def describe(self, path: str) -> str:
        p = Path(path).expanduser()
        if not p.is_file():
            return f"I couldn't find an image at {path!r}."
        (label, prob), *rest = self.classify(str(p))
        others = ", ".join(f"{lbl} ({q:.0%})" for lbl, q in rest)
        hedge = "" if prob >= 0.5 else "probably "
        return f"That looks {hedge}like a {label} ({prob:.0%}). Other guesses: {others}."
