"""The DeepLOB network (Zhang, Zohren, Roberts, 2019), as described in section IV of the paper."""

from __future__ import annotations

import torch
from torch import nn


def _conv(inputs: int, outputs: int, kernel: tuple[int, int], stride=(1, 1)) -> nn.Sequential:
    # Padding keeps the time axis at its length; across levels the kernel shrinks the axis.
    pad = kernel[0] - 1
    return nn.Sequential(
        nn.ZeroPad2d((0, 0, pad // 2, pad - pad // 2)),
        nn.Conv2d(inputs, outputs, kernel, stride),
        nn.LeakyReLU(0.01),
    )


def _block(inputs: int, first: tuple[int, int], stride=(1, 1)) -> nn.Sequential:
    return nn.Sequential(
        _conv(inputs, 16, first, stride), _conv(16, 16, (4, 1)), _conv(16, 16, (4, 1))
    )


def _starting_weights(module: nn.Module) -> None:
    """The scheme of the paper's authors: Glorot uniform, orthogonal for the LSTM's recurrent weights, and an
    open forget gate. It starts from larger weights than PyTorch's default, which matters with Adam's
    epsilon at 1, where the size of the gradients sets the pace of learning."""
    if isinstance(module, nn.Conv2d | nn.Linear):
        nn.init.xavier_uniform_(module.weight)
        nn.init.zeros_(module.bias)
    elif isinstance(module, nn.LSTM):
        n = module.hidden_size
        for part in module.weight_ih_l0.chunk(4):
            nn.init.xavier_uniform_(part)
        for part in module.weight_hh_l0.chunk(4):
            nn.init.orthogonal_(part)
        nn.init.zeros_(module.bias_ih_l0)
        nn.init.zeros_(module.bias_hh_l0)
        with torch.no_grad():
            module.bias_ih_l0[n : 2 * n] = 1  # the forget gate starts open


class DeepLOB(nn.Module):
    """Batches of (time, 4 * depth) windows to scores for down, flat and up."""

    def __init__(self, depth: int = 10):
        super().__init__()
        self.levels = nn.Sequential(
            _block(1, (1, 2), (1, 2)),  # price with size
            _block(16, (1, 2), (1, 2)),  # offer with bid
            _block(16, (1, depth)),  # all levels
        )
        self.short = nn.Sequential(_conv(16, 32, (1, 1)), _conv(32, 32, (3, 1)))
        self.long = nn.Sequential(_conv(16, 32, (1, 1)), _conv(32, 32, (5, 1)))
        self.pool = nn.Sequential(nn.MaxPool2d((3, 1), 1, (1, 0)), _conv(16, 32, (1, 1)))
        self.lstm = nn.LSTM(96, 64, batch_first=True)
        self.out = nn.Linear(64, 3)
        self.apply(_starting_weights)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        z = self.levels(x.unsqueeze(1))
        z = torch.cat([self.short(z), self.long(z), self.pool(z)], dim=1)
        z, _ = self.lstm(z.squeeze(3).transpose(1, 2))
        return self.out(z[:, -1])
