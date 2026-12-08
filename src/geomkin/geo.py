"""Geospatial helpers shared by the pipeline (numpy/scipy only, so they run anywhere)."""
from __future__ import annotations

import numpy as np
import pandas as pd

R_EARTH = 6_371_000.0


def local_xy(lat, lon, lat0: float | None = None) -> np.ndarray:
    """Equirectangular metres around lat0 - accurate to <0.5% within a few hundred km."""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    lat0 = float(np.nanmean(lat)) if lat0 is None else lat0
    return np.c_[np.radians(lon) * R_EARTH * np.cos(np.radians(lat0)), np.radians(lat) * R_EARTH]


def haversine_m(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * R_EARTH * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def components(n: int, pairs: np.ndarray) -> np.ndarray:
    """Connected-component label per node for an undirected edge list (k,2)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    if len(pairs) == 0:
        return np.arange(n)
    g = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n))
    return connected_components(g, directed=False)[1]


def dedup_boxes(boxes: pd.DataFrame, radius_m: float = 40.0, prefix: str = "SK") -> tuple[pd.DataFrame, pd.DataFrame]:
    """Merge boxes of the same kiln seen in overlapping tiles.

    Returns (boxes with a kiln_id column, unique kilns table).
    Boxes are only merged when they come from DIFFERENT tiles (two kilns in one tile stay separate).
    """
    from scipy.spatial import cKDTree

    b = boxes.reset_index(drop=True).copy()
    xy = local_xy(b.lat_approx, b.lon_approx)
    pairs = cKDTree(xy).query_pairs(radius_m, output_type="ndarray")
    if len(pairs):
        img = b.image_name.values
        pairs = pairs[img[pairs[:, 0]] != img[pairs[:, 1]]]
    comp = components(len(b), pairs)
    # stable ids ordered by position
    order = pd.Series(comp).groupby(comp).ngroup()
    b["kiln_id"] = [f"{prefix}{i:06d}" for i in order]
    g = b.groupby("kiln_id")
    kilns = pd.DataFrame({
        "lat": g.lat_approx.mean(), "lon": g.lon_approx.mean(),
        "n_boxes": g.size(), "n_tiles": g.image_name.nunique(),
        "n_classes": g["class"].nunique(),
        "class": g["class"].agg(lambda s: s.mode().iat[0]),
        "splits": g.split.agg(lambda s: ",".join(sorted(set(s)))),
    }).reset_index()
    return b, kilns


def neighbours_within(xy: np.ndarray, r: float):
    from scipy.spatial import cKDTree

    return cKDTree(xy).query_ball_point(xy, r, return_length=True)


def knn_edges(lat, lon, k: int = 8, max_m: float = 3000.0) -> tuple[np.ndarray, np.ndarray]:
    """Directed kNN edges (src -> dst) within max_m, plus distances in metres."""
    from scipy.spatial import cKDTree

    xy = local_xy(lat, lon)
    d, idx = cKDTree(xy).query(xy, k=min(k + 1, len(xy)))
    d, idx = d[:, 1:], idx[:, 1:]
    dst = np.repeat(np.arange(len(xy)), idx.shape[1])
    src, dd = idx.ravel(), d.ravel()
    ok = np.isfinite(dd) & (dd <= max_m)
    return np.vstack([src[ok], dst[ok]]), dd[ok]


def points_in_polygons(lon, lat, features: list[dict], name_key: str) -> np.ndarray:
    """Assign each point the `name_key` property of the GeoJSON (Multi)Polygon containing it (else None)."""
    from matplotlib.path import Path

    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    pts = np.c_[lon, lat]
    out = np.full(len(pts), None, dtype=object)
    for f in features:
        geom = f["geometry"]
        polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        name = f["properties"].get(name_key)
        for poly in polys:
            ext = np.asarray(poly[0])
            bb = (pts[:, 0] >= ext[:, 0].min()) & (pts[:, 0] <= ext[:, 0].max()) & \
                 (pts[:, 1] >= ext[:, 1].min()) & (pts[:, 1] <= ext[:, 1].max()) & (out == None)  # noqa: E711
            if not bb.any():
                continue
            inside = Path(ext).contains_points(pts[bb])
            for hole in poly[1:]:
                inside &= ~Path(np.asarray(hole)).contains_points(pts[bb])
            sel = np.where(bb)[0][inside]
            out[sel] = name
    return out


def getis_ord_gi_star(values: np.ndarray, rows: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """Gi* z-scores on a regular grid with queen contiguity (self included), binary weights."""
    v = np.asarray(values, float)
    n = len(v)
    xbar, s = v.mean(), v.std()
    if s == 0 or n < 3:
        return np.zeros(n)
    key = {(r, c): i for i, (r, c) in enumerate(zip(rows, cols))}
    z = np.zeros(n)
    for i, (r, c) in enumerate(zip(rows, cols)):
        nb = [key[(r + dr, c + dc)] for dr in (-1, 0, 1) for dc in (-1, 0, 1) if (r + dr, c + dc) in key]
        w = len(nb)
        num = v[nb].sum() - xbar * w
        den = s * np.sqrt((n * w - w * w) / (n - 1)) if n > 1 else 1
        z[i] = num / den if den > 0 else 0.0
    return z


def pct_rank(x) -> np.ndarray:
    """Percentile rank in [0,1] (ties averaged); NaN stays NaN."""
    s = pd.Series(np.asarray(x, float))
    return s.rank(pct=True, method="average").to_numpy()
