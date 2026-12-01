"""MobileNetV2 in plain PyTorch, for when torchvision's C++ extension is blocked.

WHY THIS EXISTS. On this laptop Windows Smart App Control blocks
`torchvision/_C.pyd` ("WinError 4551: An Application Control policy has blocked
this file"), which is the same thing that happened to PyAV and scipy - see the
Smart App Control note in the README. `import torchvision` then fails outright at
`_meta_registrations`, because the compiled ops never registered, and
`python -m cipher identify` died with it.

The blocked extension provides detection ops (nms, roi_align, deform_conv) and
image decoding. CLASSIFICATION needs none of them: MobileNetV2 is convolutions,
batch norm and ReLU6, all pure PyTorch. So rather than ask the owner to turn off
a Windows security feature that cannot be turned back on, the twenty lines of
architecture are written out here and the ORIGINAL pretrained weights are loaded
into them.

These are the same weights torchvision would use - the file already in torch's
cache, `mobilenet_v2-7ebf99e0.pth`. Nothing is downloaded and nothing is
retrained. The layer names below are chosen to match that checkpoint exactly,
and `load_state_dict(strict=True)` is what proves it: a single wrong name or
shape and it raises rather than quietly producing nonsense.
"""

from __future__ import annotations

import torch
from torch import nn

# ImageNet preprocessing for MobileNet_V2_Weights.IMAGENET1K_V1.
RESIZE, CROP = 256, 224
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)

# (expand_ratio, out_channels, repeats, first_stride) - the standard V2 setting.
_CONFIG = [
    (1, 16, 1, 1),
    (6, 24, 2, 2),
    (6, 32, 3, 2),
    (6, 64, 4, 2),
    (6, 96, 3, 1),
    (6, 160, 3, 2),
    (6, 320, 1, 1),
]


def _conv_bn_relu(inp: int, oup: int, kernel: int = 3, stride: int = 1,
                  groups: int = 1) -> nn.Sequential:
    """Conv-BN-ReLU6 as ONE Sequential, so it numbers as `.0` and `.1` like
    torchvision's Conv2dNormActivation does in the checkpoint."""
    return nn.Sequential(
        nn.Conv2d(inp, oup, kernel, stride, (kernel - 1) // 2,
                  groups=groups, bias=False),
        nn.BatchNorm2d(oup),
        nn.ReLU6(inplace=True),
    )


class InvertedResidual(nn.Module):
    def __init__(self, inp: int, oup: int, stride: int, expand: int) -> None:
        super().__init__()
        hidden = int(round(inp * expand))
        # The skip connection exists only when the shape is unchanged.
        self.use_res = stride == 1 and inp == oup
        layers: list[nn.Module] = []
        if expand != 1:
            layers.append(_conv_bn_relu(inp, hidden, kernel=1))   # pointwise
        layers += [
            _conv_bn_relu(hidden, hidden, stride=stride, groups=hidden),  # depthwise
            nn.Conv2d(hidden, oup, 1, 1, 0, bias=False),          # project (linear)
            nn.BatchNorm2d(oup),
        ]
        self.conv = nn.Sequential(*layers)

    def forward(self, x):
        return x + self.conv(x) if self.use_res else self.conv(x)


class MobileNetV2(nn.Module):
    def __init__(self, num_classes: int = 1000) -> None:
        super().__init__()
        channels, last = 32, 1280
        features: list[nn.Module] = [_conv_bn_relu(3, channels, stride=2)]
        for expand, out, repeats, first_stride in _CONFIG:
            for i in range(repeats):
                features.append(InvertedResidual(
                    channels, out, first_stride if i == 0 else 1, expand))
                channels = out
        features.append(_conv_bn_relu(channels, last, kernel=1))
        self.features = nn.Sequential(*features)
        # classifier.0 is the dropout; the checkpoint only carries classifier.1.
        self.classifier = nn.Sequential(nn.Dropout(0.2), nn.Linear(last, num_classes))

    def forward(self, x):
        x = self.features(x)
        x = nn.functional.adaptive_avg_pool2d(x, (1, 1))
        return self.classifier(torch.flatten(x, 1))


def load(checkpoint: str) -> MobileNetV2:
    """Build the network and load `checkpoint` into it, strictly."""
    model = MobileNetV2()
    state = torch.load(checkpoint, map_location="cpu", weights_only=True)
    model.load_state_dict(state, strict=True)   # raises if anything mismatches
    return model.eval()


def preprocess(img) -> "torch.Tensor":
    """PIL image -> normalised 1x3x224x224 batch, without torchvision.transforms."""
    w, h = img.size
    scale = RESIZE / min(w, h)
    img = img.resize((round(w * scale), round(h * scale)), resample=2)  # BILINEAR
    w, h = img.size
    left, top = (w - CROP) // 2, (h - CROP) // 2
    img = img.crop((left, top, left + CROP, top + CROP))

    x = torch.frombuffer(bytearray(img.tobytes()), dtype=torch.uint8)
    x = x.view(CROP, CROP, 3).permute(2, 0, 1).float().div_(255.0)
    mean = torch.tensor(MEAN).view(3, 1, 1)
    std = torch.tensor(STD).view(3, 1, 1)
    return x.sub_(mean).div_(std).unsqueeze(0)
