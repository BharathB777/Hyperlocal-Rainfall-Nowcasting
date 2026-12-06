"""
Standard ConvLSTM Baseline (Shi et al., 2015) for fair meteorological comparison.
"""
import torch
import torch.nn as nn


class ConvLSTMCell2D(nn.Module):
    def __init__(self, in_ch: int, hid_ch: int, k: int = 3):
        super().__init__()
        self.hid_ch = hid_ch
        self.conv = nn.Conv2d(in_ch + hid_ch, 4 * hid_ch, k, padding=k // 2)

    def forward(self, x: torch.Tensor, h: torch.Tensor, c: torch.Tensor):
        gates = self.conv(torch.cat([x, h], dim=1))
        i, f, o, g = torch.chunk(gates, 4, dim=1)
        i, f, o, g = torch.sigmoid(i), torch.sigmoid(f), torch.sigmoid(o), torch.tanh(g)
        c_next = f * c + i * g
        h_next = o * torch.tanh(c_next)
        return h_next, c_next


class ConvLSTMBaseline(nn.Module):
    """Standard 2-layer ConvLSTM baseline (Shi et al., 2015)."""

    def __init__(self, in_channels: int = 10, out_channels: int = 3, hidden: int = 24):
        super().__init__()
        self.hidden = hidden
        self.enc = nn.Conv2d(in_channels, hidden, 3, padding=1)
        self.cell1 = ConvLSTMCell2D(hidden, hidden)
        self.cell2 = ConvLSTMCell2D(hidden, hidden)
        self.out_conv = nn.Conv2d(hidden, out_channels, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, _, h_sz, w_sz = x.shape
        feat = torch.relu(self.enc(x))
        h1 = torch.zeros(b, self.hidden, h_sz, w_sz, device=x.device)
        c1 = torch.zeros_like(h1)
        h2 = torch.zeros_like(h1)
        c2 = torch.zeros_like(h1)
        for _ in range(2):
            h1, c1 = self.cell1(feat, h1, c1)
            h2, c2 = self.cell2(h1, h2, c2)
        return self.out_conv(h2)
