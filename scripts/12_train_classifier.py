"""Train and evaluate the GeoM-KIN multi-modal kiln-technology classifier with uncertainty and ablations.

Stage A  visual CNN on kiln chips (Experiment 1, end-to-end). Node embeddings for the graph are CROSS-FITTED:
         training kilns are embedded by fold models that never saw them (spatial-block folds), val/test
         kilns by the model trained on all training kilns. This stops the GAT from learning to copy
         memorised neighbour labels.
Stage B  fusion models on top of the embeddings (all share the same frozen visual input):
           cnn_frozen        visual only (same input as the others - fair baseline for B)
           cnn_temporal      + Temporal Transformer            (concatenation)
           cnn_gat           + Spatial GAT                     (concatenation)
           cnn_temporal_gat  + both                            (concatenation)
           full_xattn        + both, cross-attention fusion    (proposed GeoM-KIN)
Uncertainty for every experiment: MC dropout (--mc passes) -> predictive entropy and mutual information,
temperature scaling fitted on val, abstention threshold for --target-risk selective error on val,
Mahalanobis out-of-distribution score on the fused representation (flag above val 99th percentile).

  python scripts/12_train_classifier.py --smoke          # run every stage on tiny synthetic data first
  python scripts/12_train_classifier.py                  # full run (GPU strongly recommended)
  python scripts/12_train_classifier.py --experiments cnn,full_xattn --deploy full_xattn

Outputs: data/processed/classifier/results/<exp>.json, embeddings.npz, models/*.pt
         data/processed/predictions.csv (deployed experiment, every kiln)
         data/reports/ablation.md
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import PROCESSED, REPORTS, get_logger  # noqa: E402
from geomkin.kilnlabels import CLASSES  # noqa: E402
from geomkin.metrics import entropy, full_report, threshold_for_risk  # noqa: E402

log = get_logger("12_classifier")
EXPS = {
    "cnn_frozen": dict(use_t=False, use_g=False, fusion="concat"),
    "cnn_temporal": dict(use_t=True, use_g=False, fusion="concat"),
    "cnn_gat": dict(use_t=False, use_g=True, fusion="concat"),
    "cnn_temporal_gat": dict(use_t=True, use_g=True, fusion="concat"),
    "full_xattn": dict(use_t=True, use_g=True, fusion="xattn"),
}


# ----------------------------------------------------------------------------- data
def load_data(smoke: bool) -> dict:
    if smoke:
        return synthetic_data()
    d = PROCESSED / "classifier"
    c = np.load(d / "chips.npz")
    g = np.load(d / "graph.npz")
    out = {"x": c["x"], "y": c["y"].astype(int), "split": c["split"].astype(str), "block": c["block"].astype(str),
           "kiln_id": c["kiln_id"].astype(str), "edge_index": g["edge_index"], "dist": g["dist_m"]}
    tp = d / "temporal.npz"
    if tp.exists():
        t = np.load(tp)
        out.update(t_idx=t["idx"], t_x=np.clip(t["x"].astype(np.float32) / 3000.0, 0, 3).astype(np.float16),
                   t_mask=t["mask"], t_month=t["month"])
    else:
        out.update(t_idx=np.zeros(0, int), t_x=np.zeros((0, 1, 4, 8, 8), np.float16), t_mask=np.zeros((0, 1), bool),
                   t_month=np.zeros((0, 1), int))
    return out


def synthetic_data(n: int = 400, seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    y = rng.choice(3, n, p=[0.1, 0.5, 0.4])
    x = rng.integers(80, 140, (n, 32, 32, 3)).astype(np.uint8)
    for i in range(n):  # class-specific blob so the models can learn something
        r = [4, 6, 8][y[i]]
        x[i, 16 - r:16 + r, 16 - r:16 + r] = [40 + 30 * y[i], 50, 60]
    lat, lon = rng.uniform(25, 27, n), rng.uniform(80, 82, n)
    block = (np.floor(lat * 4).astype(int) * 100 + np.floor(lon * 4).astype(int)).astype(str)
    ub = np.unique(block)
    bs = dict(zip(ub, rng.choice(["train", "val", "test"], len(ub), p=[0.6, 0.2, 0.2])))
    split = np.array([bs[b] for b in block])
    from scipy.spatial import cKDTree

    _, nb = cKDTree(np.c_[lat, lon]).query(np.c_[lat, lon], k=6)
    ei = np.vstack([nb[:, 1:].ravel(), np.repeat(np.arange(n), 5)])
    m = int(n * 0.4)
    t_idx = rng.choice(n, m, replace=False)
    T = 8
    t_mask = np.arange(T)[None] < rng.integers(2, T + 1, m)[:, None]
    return {"x": x, "y": y, "split": split, "block": block, "kiln_id": np.array([f"SK{i:06d}" for i in range(n)]),
            "edge_index": ei, "dist": rng.uniform(100, 3000, ei.shape[1]).astype(np.float32),
            "t_idx": t_idx, "t_x": rng.random((m, T, 4, 12, 12)).astype(np.float16), "t_mask": t_mask,
            "t_month": np.where(t_mask, rng.integers(1, 13, (m, T)), 0)}


# ----------------------------------------------------------------------------- helpers
def torch_setup(args):
    import torch

    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    dev = torch.device(args.device or ("cuda" if torch.cuda.is_available() else "cpu"))
    log.info("device: %s", dev)
    return torch, dev


def class_weights(y, k=3):
    cnt = np.bincount(y, minlength=k).astype(float)
    w = 1 / np.sqrt(np.maximum(cnt, 1))
    return w / w.mean()


def chips_to_tensor(torch, xb, mean, std, augment):
    x = torch.as_tensor(xb).float().permute(0, 3, 1, 2) / 255.0
    if augment:
        if np.random.rand() < 0.5:
            x = x.flip(3)
        if np.random.rand() < 0.5:
            x = x.flip(2)
        x = torch.rot90(x, int(np.random.randint(4)), (2, 3))
        x = x * (1 + 0.1 * (torch.rand(x.size(0), 1, 1, 1) - 0.5)) + 0.05 * (torch.rand(x.size(0), 3, 1, 1) - 0.5)
    return (x - mean) / std


def macro_f1(y, yhat, k=3):
    from geomkin.metrics import per_class

    return per_class(y, yhat, k)["macro_f1"]


def fit_temperature(logits, y):
    from scipy.optimize import minimize_scalar

    def nll_t(t):
        z = logits / t
        z = z - z.max(1, keepdims=True)
        lp = z - np.log(np.exp(z).sum(1, keepdims=True))
        return -lp[np.arange(len(y)), y].mean()

    r = minimize_scalar(nll_t, bounds=(0.05, 20), method="bounded")
    return float(r.x)


def softmax_np(z):
    z = z - z.max(1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(1, keepdims=True)


def mahalanobis_fit(z, y, k=3):
    mu = np.stack([z[y == c].mean(0) if (y == c).any() else z.mean(0) for c in range(k)])
    zc = z - mu[y]
    cov = zc.T @ zc / max(len(z) - 1, 1)
    cov += np.eye(cov.shape[0]) * (1e-3 * np.trace(cov) / cov.shape[0] + 1e-6)
    return mu, np.linalg.inv(cov)


def mahalanobis_score(z, mu, prec):
    d = [(((z - m) @ prec) * (z - m)).sum(1) for m in mu]
    return np.min(np.stack(d, 1), 1)


# ----------------------------------------------------------------------------- stage A: CNN
def train_cnn(torch, dev, D, tr_idx, va_idx, args, tag):
    from geomkin.models import CNNClassifier

    nn = torch.nn
    x, y = D["x"], D["y"]
    sub = x[np.random.default_rng(0).choice(tr_idx, min(len(tr_idx), 4000), replace=False)].reshape(-1, 3) / 255.0
    mean = torch.tensor(sub.mean(0)).view(1, 3, 1, 1).float()
    std = torch.tensor(sub.std(0) + 1e-6).view(1, 3, 1, 1).float()
    model = CNNClassifier().to(dev)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, args.cnn_epochs)
    lossf = nn.CrossEntropyLoss(weight=torch.tensor(class_weights(y[tr_idx]), dtype=torch.float32, device=dev),
                                label_smoothing=0.05)
    best, best_state, bad = -1, None, 0
    for ep in range(args.cnn_epochs):
        model.train()
        perm = np.random.permutation(tr_idx)
        for i in range(0, len(perm), args.batch):
            b = perm[i:i + args.batch]
            xb = chips_to_tensor(torch, x[b], mean, std, True).to(dev)
            loss = lossf(model(xb)[0], torch.as_tensor(y[b], device=dev))
            opt.zero_grad()
            loss.backward()
            opt.step()
        sched.step()
        pv = cnn_logits(torch, dev, model, D, va_idx, mean, std)[0].argmax(1)
        f1 = macro_f1(y[va_idx], pv)
        if f1 > best:
            best, bad = f1, 0
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        else:
            bad += 1
        log.info("  [%s] epoch %d loss %.3f val macro-F1 %.3f", tag, ep + 1, float(loss.detach()), f1)
        if bad >= args.patience:
            break
    model.load_state_dict(best_state)
    model.norm = (mean, std)
    return model


def cnn_logits(torch, dev, model, D, idx, mean, std, mc=False):
    from geomkin.models import enable_mc_dropout

    enable_mc_dropout(model) if mc else model.eval()
    L, E = [], []
    with torch.no_grad():
        for i in range(0, len(idx), 1024):
            xb = chips_to_tensor(torch, D["x"][idx[i:i + 1024]], mean, std, False).to(dev)
            lo, em = model(xb)
            L.append(lo.cpu().numpy())
            E.append(em.cpu().numpy())
    return np.concatenate(L) if L else np.zeros((0, 3)), np.concatenate(E) if E else np.zeros((0, 128))


def spatial_folds(blocks: np.ndarray, k: int, seed: int) -> np.ndarray:
    ub, cnt = np.unique(blocks, return_counts=True)
    order = np.random.default_rng(seed).permutation(len(ub))
    ub, cnt = ub[order], cnt[order]
    load, fold_of = np.zeros(k), {}
    for b, c in sorted(zip(ub, cnt), key=lambda t: -t[1]):
        f = int(load.argmin())
        fold_of[b] = f
        load[f] += c
    return np.array([fold_of[b] for b in blocks])


def stage_a(torch, dev, D, args, out_dir):
    """Cross-fitted CNN embeddings. With --resume every finished fold and the final model are reused."""
    from geomkin.models import CNNClassifier

    split = D["split"]
    tr, va = np.where(split == "train")[0], np.where(split == "val")[0]
    N = len(D["y"])
    emb = np.zeros((N, 128), np.float32)
    folds = spatial_folds(D["block"][tr], args.folds, args.seed)
    for f in range(args.folds):
        fp = out_dir / "models" / f"emb_fold{f + 1}_of{args.folds}.npz"
        sel = tr[folds == f]
        if args.resume and fp.exists():
            z = np.load(fp)
            if len(z["idx"]) == len(sel) and (z["idx"] == sel).all():
                emb[sel] = z["emb"]
                log.info("cnn fold %d/%d already finished - reused", f + 1, args.folds)
                continue
        m = train_cnn(torch, dev, D, tr[folds != f], va, args, f"cnn fold {f + 1}/{args.folds}")
        emb[sel] = cnn_logits(torch, dev, m, D, sel, *m.norm)[1]
        np.savez_compressed(fp, idx=sel, emb=emb[sel])  # saved now: an interruption keeps this fold
    fin = out_dir / "models" / "cnn.pt"
    if args.resume and fin.exists():
        ck = torch.load(fin, map_location=dev, weights_only=False)
        final = CNNClassifier().to(dev)
        final.load_state_dict(ck["state"])
        final.norm = (ck["mean"].cpu(), ck["std"].cpu())
        log.info("cnn final already finished - reused")
    else:
        final = train_cnn(torch, dev, D, tr, va, args, "cnn final")
        torch.save({"state": final.state_dict(), "mean": final.norm[0], "std": final.norm[1]}, fin)
    rest = np.where(split != "train")[0]
    emb[rest] = cnn_logits(torch, dev, final, D, rest, *final.norm)[1]
    np.savez_compressed(out_dir / "embeddings.npz", emb=emb, kiln_id=D["kiln_id"], folds_note="train rows are out-of-fold")
    return final, emb


def evaluate_cnn(torch, dev, model, D, args):
    idx = np.arange(len(D["y"]))
    mc = np.stack([softmax_np(cnn_logits(torch, dev, model, D, idx, *model.norm, mc=True)[0]) for _ in range(args.mc)])
    z = cnn_logits(torch, dev, model, D, idx, *model.norm)[1]
    return mc, z


# ----------------------------------------------------------------------------- stage B: fusion
class Batcher:
    """Gathers temporal tensors for a batch of node indices."""

    def __init__(self, torch, D, dev):
        self.torch, self.dev = torch, dev
        N = len(D["y"])
        self.row = np.full(N, -1)
        self.row[D["t_idx"]] = np.arange(len(D["t_idx"]))
        self.tx, self.tm, self.tmo = D["t_x"], D["t_mask"], D["t_month"]

    def temporal(self, idx):
        t = self.torch
        r = self.row[idx]
        has = r >= 0
        T = self.tm.shape[1]
        x = np.zeros((len(idx), T, *self.tx.shape[2:]), np.float32)
        m = np.zeros((len(idx), T), bool)
        mo = np.zeros((len(idx), T), np.int64)
        if has.any():
            x[has], m[has], mo[has] = self.tx[r[has]], self.tm[r[has]], self.tmo[r[has]]
        return (t.as_tensor(x, device=self.dev), t.as_tensor(m, device=self.dev),
                t.as_tensor(mo, device=self.dev), t.as_tensor(has, device=self.dev))


def graph_tensors(torch, D, dev):
    N = len(D["y"])
    ei = np.hstack([D["edge_index"], np.vstack([np.arange(N), np.arange(N)])])  # self loops
    dist = np.r_[D["dist"], np.zeros(N, np.float32)] / 3000.0
    return (torch.as_tensor(ei, dtype=torch.long, device=dev),
            torch.as_tensor(dist, dtype=torch.float32, device=dev).unsqueeze(1))


def train_fusion(torch, dev, D, emb, cfg, args, name):
    from geomkin.models import FusionModel

    nn = torch.nn
    split, y = D["split"], D["y"]
    tr, va = np.where(split == "train")[0], np.where(split == "val")[0]
    model = FusionModel(d_emb=emb.shape[1], max_t=max(D["t_mask"].shape[1], 1), **cfg).to(dev)
    E = torch.as_tensor(emb, device=dev)
    G = graph_tensors(torch, D, dev)
    B = Batcher(torch, D, dev)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, args.fusion_epochs)
    lossf = nn.CrossEntropyLoss(weight=torch.tensor(class_weights(y[tr]), dtype=torch.float32, device=dev),
                                label_smoothing=0.05)
    best, best_state, bad = -1, None, 0
    for ep in range(args.fusion_epochs):
        model.train()
        perm = np.random.permutation(tr)
        for i in range(0, len(perm), args.batch):
            b = perm[i:i + args.batch]
            bi = torch.as_tensor(b, device=dev)
            logits, _ = model(bi, E, G, B.temporal(b) if cfg["use_t"] else None)
            loss = lossf(logits, torch.as_tensor(y[b], device=dev))
            opt.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            opt.step()
        sched.step()
        pv = fusion_forward(torch, dev, model, D, E, G, B, cfg, va)[0].argmax(1)
        f1 = macro_f1(y[va], pv)
        if f1 > best:
            best, bad = f1, 0
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        else:
            bad += 1
        log.info("  [%s] epoch %d loss %.3f val macro-F1 %.3f", name, ep + 1, float(loss.detach()), f1)
        if bad >= args.patience:
            break
    model.load_state_dict(best_state)
    return model, E, G, B


def fusion_forward(torch, dev, model, D, E, G, B, cfg, idx, mc=False):
    from geomkin.models import enable_mc_dropout

    enable_mc_dropout(model) if mc else model.eval()
    L, Z, W = [], [], []
    with torch.no_grad():
        g = model.spatial(E, *G) if cfg["use_g"] else None
        bs = 256 if cfg["use_t"] else 4096  # temporal frames are memory-heavy
        for i in range(0, len(idx), bs):
            b = idx[i:i + bs]
            lo, z = model(torch.as_tensor(b, device=dev), E, G, B.temporal(b) if cfg["use_t"] else None, g_cache=g)
            L.append(lo.cpu().numpy())
            Z.append(z.cpu().numpy())
            if cfg["fusion"] == "xattn":
                W.append(model.last_attn.cpu().numpy())
    return np.concatenate(L), np.concatenate(Z), (np.concatenate(W) if W else None)


# ----------------------------------------------------------------------------- uncertainty + report
def uncertainty_report(name, mc, z, D, args):
    y, split = D["y"], D["split"]
    va, te, tr = (np.where(split == s)[0] for s in ("val", "test", "train"))
    p_mean = mc.mean(0)
    logits = np.log(np.clip(p_mean, 1e-8, 1))
    T = fit_temperature(logits[va], y[va]) if len(va) else 1.0
    p = softmax_np(logits / T)
    H = entropy(p_mean)
    MI = H - entropy(mc).mean(0)
    thr = threshold_for_risk(p[va], y[va], args.target_risk) if len(va) else 0.0
    mu, prec = mahalanobis_fit(z[tr], y[tr])
    md = mahalanobis_score(z, mu, prec)
    ood_thr = float(np.quantile(md[va], 0.99)) if len(va) else float(np.quantile(md, 0.99))
    res = {"experiment": name, "temperature": T, "abstain_threshold": thr, "target_risk": args.target_risk,
           "ood_threshold": ood_thr}
    has_t = np.zeros(len(y), bool)
    has_t[D["t_idx"]] = True
    for s, idx in (("val", va), ("test", te)):
        if len(idx) == 0:
            continue
        r = full_report(p[idx], y[idx], CLASSES)
        keep = p[idx].max(1) >= thr
        r["selective"] = {"coverage": float(keep.mean()),
                          "accuracy": float((p[idx][keep].argmax(1) == y[idx][keep]).mean()) if keep.any() else None,
                          "abstained": int((~keep).sum())}
        r["ood_flagged"] = int((md[idx] > ood_thr).sum())
        sub = idx[has_t[idx]]
        if len(sub) >= 10:
            r["with_time_series"] = {k: v for k, v in full_report(p[sub], y[sub], CLASSES).items()
                                     if k in ("accuracy", "macro_f1", "ece", "n")}
        res[s] = r
    pred = pd.DataFrame({"kiln_id": D["kiln_id"], "split_spatial": split, "label": np.array(CLASSES)[y],
                         **{f"p_{c}": p[:, i] for i, c in enumerate(CLASSES)},
                         "pred": np.array(CLASSES)[p.argmax(1)], "maxprob": p.max(1),
                         "entropy": H, "mutual_info": MI, "abstain": p.max(1) < thr,
                         "ood_score": md, "ood": md > ood_thr, "has_time_series": has_t,
                         "in_train": split == "train", "model": name})
    return res, pred


def ablation_table(results: dict) -> str:
    rows = []
    for n, r in results.items():
        for s in ("val", "test"):
            if s in r:
                x = r[s]
                rows.append({"experiment": n, "split": s, "macro_F1": x["macro_f1"], "accuracy": x["accuracy"],
                             **{f"F1_{c}": x["per_class"][c]["f1"] for c in CLASSES},
                             "ECE": x["ece"], "Brier": x["brier"], "NLL": x["nll"], "AURC": x["aurc"],
                             "coverage@risk": x["selective"]["coverage"],
                             "macroF1_with_TS": x.get("with_time_series", {}).get("macro_f1")})
    df = pd.DataFrame(rows).round(4)
    try:
        return df.to_markdown(index=False)
    except ImportError:
        return "```\n" + df.to_string(index=False) + "\n```"


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--experiments", default="cnn," + ",".join(EXPS))
    ap.add_argument("--deploy", default="full_xattn")
    ap.add_argument("--cnn-epochs", type=int, default=40)
    ap.add_argument("--fusion-epochs", type=int, default=40)
    ap.add_argument("--patience", type=int, default=8)
    ap.add_argument("--batch", type=int, default=256)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--folds", type=int, default=3)
    ap.add_argument("--mc", type=int, default=30, help="MC dropout passes")
    ap.add_argument("--target-risk", type=float, default=0.05, help="max selective error on val for abstention")
    ap.add_argument("--device", default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--resume", action="store_true",
                    help="reuse the saved CNN/embeddings and skip experiments whose results already exist")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.smoke:
        args.cnn_epochs, args.fusion_epochs, args.folds, args.mc, args.batch = 2, 2, 2, 3, 64
    torch, dev = torch_setup(args)

    out_dir = PROCESSED / ("classifier_smoke" if args.smoke else "classifier")
    (out_dir / "results").mkdir(parents=True, exist_ok=True)
    (out_dir / "models").mkdir(parents=True, exist_ok=True)
    D = load_data(args.smoke)
    log.info("kilns %d | split %s | time series %d | edges %d", len(D["y"]),
             dict(zip(*np.unique(D["split"], return_counts=True))), len(D["t_idx"]), D["edge_index"].shape[1])
    exps = [e.strip() for e in args.experiments.split(",") if e.strip()]
    t0 = time.time()

    res_dir = out_dir / "results"

    def saved(name):
        j, c = res_dir / f"{name}.json", res_dir / f"preds_{name}.csv"
        if args.resume and j.exists() and c.exists():
            log.info("[%s] already finished - loading saved results", name)
            return json.loads(j.read_text()), pd.read_csv(c)
        return None

    def keep(name, r, pr):
        results[name], preds[name] = r, pr
        (res_dir / f"{name}.json").write_text(json.dumps(r, indent=2, default=float))
        pr.to_csv(res_dir / f"preds_{name}.csv", index=False)

    emb_p, cnn_p = out_dir / "embeddings.npz", out_dir / "models" / "cnn.pt"
    reuse = False
    if args.resume and emb_p.exists() and cnn_p.exists():
        z = np.load(emb_p)
        reuse = len(z["emb"]) == len(D["y"]) and (z["kiln_id"].astype(str) == D["kiln_id"]).all()
    if reuse:
        from geomkin.models import CNNClassifier

        log.info("stage A already finished - reusing saved CNN and cross-fitted embeddings")
        emb = np.load(emb_p)["emb"]
        ck = torch.load(cnn_p, map_location=dev, weights_only=False)
        cnn = CNNClassifier().to(dev)
        cnn.load_state_dict(ck["state"])
        cnn.norm = (ck["mean"].cpu(), ck["std"].cpu())
    else:
        cnn, emb = stage_a(torch, dev, D, args, out_dir)
    results, preds = {}, {}
    if "cnn" in exps:
        got = saved("cnn")
        if got:
            results["cnn"], preds["cnn"] = got
        else:
            mc, z = evaluate_cnn(torch, dev, cnn, D, args)
            keep("cnn", *uncertainty_report("cnn", mc, z, D, args))
    for name in exps:
        if name not in EXPS:
            continue
        got = saved(name)
        if got:
            results[name], preds[name] = got
            continue
        cfg = EXPS[name]
        model, E, G, B = train_fusion(torch, dev, D, emb, cfg, args, name)
        idx = np.arange(len(D["y"]))
        mc = np.stack([softmax_np(fusion_forward(torch, dev, model, D, E, G, B, cfg, idx, mc=True)[0])
                       for _ in range(args.mc)])
        _, z, w = fusion_forward(torch, dev, model, D, E, G, B, cfg, idx)
        r, pr = uncertainty_report(name, mc, z, D, args)
        if w is not None:
            names = ["visual"] + (["temporal"] if cfg["use_t"] else []) + (["spatial"] if cfg["use_g"] else [])
            te = D["split"] == "test"
            r["mean_modality_attention_test"] = dict(zip(names, w[te].mean(0).round(4).tolist()))
        torch.save(model.state_dict(), out_dir / "models" / f"{name}.pt")
        keep(name, r, pr)  # saved immediately: a disconnect only repeats the experiment that was running

    table = ablation_table(results)
    rep = ["# Classifier ablation (spatially blocked split)\n",
           f"Kilns {len(D['y']):,}; with Sentinel-2 time series {len(D['t_idx']):,}; MC passes {args.mc}; "
           f"abstention target selective error {args.target_risk:.0%} on val.\n",
           "`cnn` = visual CNN end-to-end (Experiment 1). The other rows share the cross-fitted visual embedding.\n",
           table, "\n`macroF1_with_TS` = test kilns that have a Sentinel-2 series (where the temporal branch can help).\n"]
    for n, r in results.items():
        if "mean_modality_attention_test" in r:
            rep.append(f"Mean cross-attention weights ({n}, test): {r['mean_modality_attention_test']}\n")
    if not args.smoke:
        (REPORTS / "ablation.md").write_text("\n".join(rep), encoding="utf-8")
    print("\n".join(rep))

    dep = args.deploy if args.deploy in preds else list(preds)[-1]
    target = (out_dir / "predictions_smoke.csv") if args.smoke else (PROCESSED / "predictions.csv")
    preds[dep].to_csv(target, index=False)
    log.info("deployed '%s' predictions -> %s (%.1f min)", dep, target, (time.time() - t0) / 60)
    if args.smoke:
        log.info("SMOKE TEST PASSED - all stages ran. Now run without --smoke.")


if __name__ == "__main__":
    main()
