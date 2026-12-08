"""GeoM-KIN neural components (PyTorch only - no torch_geometric needed).

ChipCNN          visual branch: 3x32x32 kiln chip -> d
TemporalEncoder  temporal branch: per-frame CNN + month embedding + Transformer over a masked S2 sequence -> d
SpatialGAT       spatial branch: 2-layer multi-head graph attention over the kiln kNN graph -> d
FusionModel      cross-attention (visual token queries [visual, temporal, spatial]) or concatenation + head
"""
from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F


def _conv(i, o):
    return nn.Sequential(nn.Conv2d(i, o, 3, padding=1, bias=False), nn.BatchNorm2d(o), nn.ReLU(inplace=True))


class ChipCNN(nn.Module):
    def __init__(self, d: int = 128, p: float = 0.2):
        super().__init__()
        self.features = nn.Sequential(
            _conv(3, 32), _conv(32, 32), nn.MaxPool2d(2),
            _conv(32, 64), _conv(64, 64), nn.MaxPool2d(2),
            _conv(64, 128), _conv(128, 128), nn.AdaptiveAvgPool2d(1), nn.Flatten())
        self.proj = nn.Sequential(nn.Dropout(p), nn.Linear(128, d), nn.ReLU(inplace=True))

    def forward(self, x):
        return self.proj(self.features(x))


class CNNClassifier(nn.Module):
    """Experiment 1 (visual only, end-to-end)."""

    def __init__(self, d: int = 128, n_classes: int = 3, p: float = 0.3):
        super().__init__()
        self.enc = ChipCNN(d, p)
        self.head = nn.Sequential(nn.Dropout(p), nn.Linear(d, n_classes))

    def forward(self, x):
        e = self.enc(x)
        return self.head(e), e


class TemporalEncoder(nn.Module):
    def __init__(self, in_ch: int = 4, d: int = 128, heads: int = 4, layers: int = 2, p: float = 0.1,
                 max_t: int = 24):
        super().__init__()
        self.frame = nn.Sequential(_conv(in_ch, 32), nn.MaxPool2d(2), _conv(32, 64), nn.AdaptiveAvgPool2d(1),
                                   nn.Flatten(), nn.Linear(64, d))
        self.month = nn.Embedding(13, d)  # 0 = padding
        self.pos = nn.Parameter(torch.zeros(1, max_t + 1, d))
        self.cls = nn.Parameter(torch.zeros(1, 1, d))
        self.missing = nn.Parameter(torch.zeros(1, d))
        layer = nn.TransformerEncoderLayer(d, heads, 2 * d, p, batch_first=True)
        self.tf = nn.TransformerEncoder(layer, layers)
        nn.init.normal_(self.pos, std=0.02)
        nn.init.normal_(self.cls, std=0.02)

    def forward(self, x, mask, month, has):
        """x (B,T,C,H,W) float; mask (B,T) True = valid frame; month (B,T) 1..12 (0 pad); has (B,) bool."""
        B, T = mask.shape
        out = self.missing.expand(B, -1)
        if not bool(has.any()):
            return out
        sel = has.nonzero(as_tuple=True)[0]
        xb, mb, mo = x[sel], mask[sel], month[sel]
        n = xb.size(0)
        f = self.frame(xb.flatten(0, 1)).view(n, T, -1) + self.month(mo)
        tok = torch.cat([self.cls.expand(n, -1, -1), f], 1) + self.pos[:, :T + 1]
        pad = torch.cat([torch.zeros(n, 1, dtype=torch.bool, device=x.device), ~mb], 1)
        h = self.tf(tok, src_key_padding_mask=pad)[:, 0]
        return out.index_put((sel,), h)


class GATLayer(nn.Module):
    """Multi-head graph attention with an edge-distance term (Velickovic et al. 2018, pure PyTorch)."""

    def __init__(self, din: int, dout: int, heads: int = 4, p: float = 0.1, concat: bool = True):
        super().__init__()
        self.h, self.d, self.concat = heads, dout, concat
        self.W = nn.Linear(din, heads * dout, bias=False)
        self.a_src = nn.Parameter(torch.empty(heads, dout))
        self.a_dst = nn.Parameter(torch.empty(heads, dout))
        self.a_edge = nn.Linear(1, heads, bias=False)
        self.bias = nn.Parameter(torch.zeros(heads * dout if concat else dout))
        self.drop = nn.Dropout(p)
        nn.init.xavier_uniform_(self.a_src)
        nn.init.xavier_uniform_(self.a_dst)

    def forward(self, x, edge_index, edge_attr):
        N, H, D = x.size(0), self.h, self.d
        h = self.W(x).view(N, H, D)
        src, dst = edge_index
        e = (h[src] * self.a_src).sum(-1) + (h[dst] * self.a_dst).sum(-1) + self.a_edge(edge_attr)
        e = F.leaky_relu(e, 0.2)
        idx = dst.unsqueeze(1).expand(-1, H)
        emax = torch.full((N, H), torch.finfo(e.dtype).min, device=x.device, dtype=e.dtype).scatter_reduce(
            0, idx, e, reduce="amax", include_self=True)
        w = torch.exp(e - emax[dst])
        den = torch.zeros(N, H, device=x.device, dtype=e.dtype).index_add(0, dst, w) + 1e-16
        alpha = self.drop(w / den[dst])
        out = torch.zeros(N, H, D, device=x.device, dtype=h.dtype).index_add(0, dst, alpha.unsqueeze(-1) * h[src])
        out = out.reshape(N, H * D) if self.concat else out.mean(1)
        return out + self.bias


class SpatialGAT(nn.Module):
    def __init__(self, din: int, d: int = 128, heads: int = 4, p: float = 0.1):
        super().__init__()
        self.l1 = GATLayer(din, d // heads, heads, p, concat=True)
        self.l2 = GATLayer(d, d, heads, p, concat=False)
        self.drop = nn.Dropout(p)

    def forward(self, x, edge_index, edge_attr):
        h = F.elu(self.l1(self.drop(x), edge_index, edge_attr))
        return F.elu(self.l2(self.drop(h), edge_index, edge_attr))


class FusionModel(nn.Module):
    """Experiments 2-5 and 'frozen' baseline. Visual input = frozen (cross-fitted) CNN embedding."""

    def __init__(self, d_emb: int = 128, d: int = 128, use_t: bool = True, use_g: bool = True,
                 fusion: str = "xattn", n_classes: int = 3, p: float = 0.3, max_t: int = 24):
        super().__init__()
        self.use_t, self.use_g, self.fusion = use_t, use_g, fusion
        self.vis = nn.Sequential(nn.Linear(d_emb, d), nn.ReLU(inplace=True))
        self.temporal = TemporalEncoder(d=d, max_t=max_t) if use_t else None
        self.spatial = SpatialGAT(d_emb, d) if use_g else None
        n_tok = 1 + int(use_t) + int(use_g)
        if fusion == "xattn":
            self.mod = nn.Parameter(torch.zeros(n_tok, d))
            self.xattn = nn.MultiheadAttention(d, 4, dropout=0.1, batch_first=True)
            self.norm1 = nn.LayerNorm(d)
            self.ff = nn.Sequential(nn.Linear(d, 2 * d), nn.ReLU(inplace=True), nn.Dropout(p), nn.Linear(2 * d, d))
            self.norm2 = nn.LayerNorm(d)
            head_in = d
        else:
            head_in = d * n_tok
        self.head = nn.Sequential(nn.Dropout(p), nn.Linear(head_in, d), nn.ReLU(inplace=True), nn.Dropout(p),
                                  nn.Linear(d, n_classes))

    def forward(self, node_idx, emb_all, graph=None, temporal=None, g_cache=None):
        toks, keymask = [self.vis(emb_all[node_idx])], [torch.zeros_like(node_idx, dtype=torch.bool)]
        if self.use_t:
            x, m, mon, has = temporal
            toks.append(self.temporal(x, m, mon, has))
            keymask.append(~has)  # no time series -> the attention ignores this token
        if self.use_g:
            g = g_cache if g_cache is not None else self.spatial(emb_all, *graph)
            toks.append(g[node_idx])
            keymask.append(torch.zeros_like(node_idx, dtype=torch.bool))
        if self.fusion == "xattn":
            T = torch.stack(toks, 1) + self.mod
            q = T[:, :1]
            a, w = self.xattn(q, T, T, key_padding_mask=torch.stack(keymask, 1), need_weights=True)
            z = self.norm1(q + a)
            z = self.norm2(z + self.ff(z)).squeeze(1)
            self.last_attn = w.detach().squeeze(1)  # (B, n_tok) modality weights, for interpretation
        else:
            z = torch.cat(toks, 1)
        return self.head(z), z


def enable_mc_dropout(model: nn.Module) -> None:
    """Eval mode everywhere (BatchNorm frozen) except dropout, for Monte Carlo dropout."""
    model.eval()
    for m in model.modules():
        if isinstance(m, (nn.Dropout, nn.MultiheadAttention)):
            m.train()
