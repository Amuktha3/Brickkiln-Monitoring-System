"""Core numerical checks for the matching, geography, metrics, raster and risk maths (no torch needed)."""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from geomkin.geo import dedup_boxes, getis_ord_gi_star, knn_edges  # noqa: E402
from geomkin.metrics import ece, full_report, threshold_for_risk  # noqa: E402
from geomkin.raster import block_sum, pop_within_array  # noqa: E402


def _boxes(n=50, seed=0):
    rng = np.random.default_rng(seed)
    lat, lon = 26 + rng.random(n) * 0.5, 80 + rng.random(n) * 0.5
    rows = []
    for k in range(n):
        for rep in range(2):  # every kiln seen in two tiles, ~5 m apart
            rows.append([f"t{k}_{rep}.png", "train", "FCBK", lat[k] + rng.normal(0, 3e-5), lon[k] + rng.normal(0, 3e-5)])
    return pd.DataFrame(rows, columns=["image_name", "split", "class", "lat_approx", "lon_approx"])


def test_dedup_merges_cross_tile_copies_only():
    b = _boxes()
    _, k = dedup_boxes(b, 40)
    assert len(k) == 50
    # two different kilns in the SAME tile must never merge, however close
    same = pd.DataFrame([["a.png", "train", "FCBK", 26.0, 80.0], ["a.png", "train", "FCBK", 26.0001, 80.0]],
                        columns=b.columns)
    assert len(dedup_boxes(same, 40)[1]) == 2


def test_knn_edges_respect_max_distance():
    rng = np.random.default_rng(1)
    ei, d = knn_edges(26 + rng.random(200) * 0.2, 80 + rng.random(200) * 0.2, k=5, max_m=2000)
    assert ei.shape[0] == 2 and (d <= 2000).all() and (ei[0] != ei[1]).all()


def test_pop_within_matches_disk_area():
    res = 1 / 1200
    arr = np.ones((2400, 2400), np.float32)
    v = pop_within_array(arr, 0, 0, res, 80.0, 27.0, [26.5], [80.5], [1, 2, 5])[0]
    pix = (res * 111320) * (res * 111320 * math.cos(math.radians(26.5)))
    for got, r in zip(v, (1, 2, 5)):
        assert got == pytest.approx(math.pi * (r * 1000) ** 2 / pix, rel=0.02)


def test_nodata_counts_as_zero_and_block_sum():
    arr = np.full((240, 240), -99999, np.float32)
    arr[120, 120] = 500
    assert pop_within_array(arr, 0, 0, 1 / 1200, 80.0, 27.0, [26.9], [80.1], [1])[0, 0] == 500
    assert block_sum(np.ones((240, 240)), 120).tolist() == [[14400, 14400], [14400, 14400]]


def test_gi_star_finds_planted_hotspot():
    rng = np.random.default_rng(0)
    rows, cols = np.repeat(np.arange(30), 30), np.tile(np.arange(30), 30)
    v = rng.exponential(1, 900)
    v[(abs(rows - 10) <= 1) & (abs(cols - 20) <= 1)] += 8
    z = getis_ord_gi_star(v, rows, cols)
    assert z[(rows == 10) & (cols == 20)][0] > 10


def test_metrics_and_selective_threshold():
    rng = np.random.default_rng(0)
    y = rng.integers(0, 3, 3000)
    logits = np.eye(3)[y] * 2 + rng.normal(0, 1, (3000, 3))
    p = np.exp(logits) / np.exp(logits).sum(1, keepdims=True)
    rep = full_report(p, y, ["A", "B", "C"])
    assert 0 < rep["ece"] < 1 and rep["macro_f1"] > 0.5
    thr = threshold_for_risk(p, y, 0.05)
    keep = p.max(1) >= thr
    assert (p[keep].argmax(1) != y[keep]).mean() <= 0.05 + 1e-9
    assert ece(np.eye(3)[y], y) == pytest.approx(0.0)
