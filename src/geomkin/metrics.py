"""Classification, calibration and selective-prediction metrics (numpy only)."""
from __future__ import annotations

import numpy as np


def confusion(y, yhat, k: int) -> np.ndarray:
    m = np.zeros((k, k), int)
    np.add.at(m, (np.asarray(y), np.asarray(yhat)), 1)
    return m


def per_class(y, yhat, k: int, names=None) -> dict:
    cm = confusion(y, yhat, k)
    tp = np.diag(cm).astype(float)
    prec = np.divide(tp, cm.sum(0), out=np.zeros(k), where=cm.sum(0) > 0)
    rec = np.divide(tp, cm.sum(1), out=np.zeros(k), where=cm.sum(1) > 0)
    f1 = np.divide(2 * prec * rec, prec + rec, out=np.zeros(k), where=(prec + rec) > 0)
    names = names or [str(i) for i in range(k)]
    return {
        "accuracy": float(tp.sum() / max(cm.sum(), 1)),
        "macro_f1": float(f1[cm.sum(1) > 0].mean()) if (cm.sum(1) > 0).any() else 0.0,
        "per_class": {n: {"precision": float(p), "recall": float(r), "f1": float(f), "support": int(s)}
                      for n, p, r, f, s in zip(names, prec, rec, f1, cm.sum(1))},
        "confusion": cm.tolist(),
    }


def ece(probs, y, bins: int = 15) -> float:
    conf = probs.max(1)
    correct = probs.argmax(1) == y
    edges = np.linspace(0, 1, bins + 1)
    e = 0.0
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (conf > lo) & (conf <= hi)
        if m.any():
            e += m.mean() * abs(correct[m].mean() - conf[m].mean())
    return float(e)


def brier(probs, y) -> float:
    oh = np.eye(probs.shape[1])[y]
    return float(((probs - oh) ** 2).sum(1).mean())


def nll(probs, y) -> float:
    return float(-np.log(np.clip(probs[np.arange(len(y)), y], 1e-12, 1)).mean())


def risk_coverage(probs, y, score=None):
    """Selective risk vs coverage, sorting by confidence (or a given score, higher = keep first)."""
    score = probs.max(1) if score is None else score
    order = np.argsort(-score)
    err = (probs.argmax(1) != y)[order].astype(float)
    n = len(y)
    cov = np.arange(1, n + 1) / n
    risk = np.cumsum(err) / np.arange(1, n + 1)
    trap = getattr(np, "trapezoid", None) or np.trapz
    aurc = float(trap(risk, cov)) if n > 1 else float(risk.mean())
    return cov, risk, aurc


def threshold_for_risk(probs, y, target_risk: float = 0.05, score=None) -> float:
    """Smallest confidence threshold whose selective error on this set is <= target (largest coverage)."""
    score = probs.max(1) if score is None else score
    order = np.argsort(-score)
    err = (probs.argmax(1) != y)[order].astype(float)
    risk = np.cumsum(err) / np.arange(1, len(y) + 1)
    ok = np.where(risk <= target_risk)[0]
    if len(ok) == 0:
        return 1.0
    return float(score[order][ok.max()])


def entropy(p) -> np.ndarray:
    return -(p * np.log(np.clip(p, 1e-12, 1))).sum(-1)


def full_report(probs, y, names) -> dict:
    k = probs.shape[1]
    rep = per_class(y, probs.argmax(1), k, names)
    _, _, aurc = risk_coverage(probs, y)
    rep.update({"ece": ece(probs, y), "brier": brier(probs, y), "nll": nll(probs, y), "aurc": aurc, "n": int(len(y))})
    return rep
