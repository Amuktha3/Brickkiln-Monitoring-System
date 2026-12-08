"""Population raster helpers. Core maths is pure numpy (testable); reading uses rasterio windows."""
from __future__ import annotations

import math

import numpy as np

M_PER_DEG = 111_320.0


def disk_kernels(res_deg: float, lat: float, radii_km: list[float]) -> tuple[int, list[np.ndarray]]:
    """Boolean masks of pixels whose centres lie within each radius of the centre pixel (EPSG:4326 grid)."""
    hw = int(math.ceil(max(radii_km) * 1000 / (res_deg * M_PER_DEG * math.cos(math.radians(lat))))) + 1
    off = np.arange(-hw, hw + 1)
    dy = off[:, None] * res_deg * M_PER_DEG
    dx = off[None, :] * res_deg * M_PER_DEG * math.cos(math.radians(lat))
    d = np.hypot(dx, dy)
    return hw, [d <= r * 1000 for r in radii_km]


def pop_within_array(arr: np.ndarray, row0: int, col0: int, res: float, west: float, north: float,
                     lats, lons, radii_km) -> np.ndarray:
    """Population within radii for points, given an array window whose top-left pixel is (row0, col0)
    of a grid with origin (west, north) and pixel size res. Negative values (nodata) count as 0."""
    a = np.where(arr > 0, arr, 0).astype(np.float64)
    lats, lons = np.asarray(lats, float), np.asarray(lons, float)
    hw, ks = disk_kernels(res, float(np.mean(lats)), radii_km)
    pad = np.pad(a, hw)
    out = np.zeros((len(lats), len(radii_km)))
    for i, (la, lo) in enumerate(zip(lats, lons)):
        r = int((north - la) / res) - row0 + hw
        c = int((lo - west) / res) - col0 + hw
        if r - hw < 0 or c - hw < 0 or r + hw + 1 > pad.shape[0] or c + hw + 1 > pad.shape[1]:
            out[i] = np.nan
            continue
        win = pad[r - hw:r + hw + 1, c - hw:c + hw + 1]
        out[i] = [win[k].sum() for k in ks]
    return out


def pop_within(raster_path, lats, lons, radii_km, cell_deg: float = 0.5) -> np.ndarray:
    """Population within each radius of each point, reading the GeoTIFF in cells (memory-safe)."""
    import rasterio
    from rasterio.windows import Window

    lats, lons = np.asarray(lats, float), np.asarray(lons, float)
    out = np.full((len(lats), len(radii_km)), np.nan)
    with rasterio.open(raster_path) as ds:
        if ds.crs.to_epsg() != 4326:
            raise ValueError("expects an EPSG:4326 raster (WorldPop is)")
        res, west, north = ds.res[0], ds.bounds.left, ds.bounds.top
        buf = int(math.ceil(max(radii_km) * 1000 / (res * M_PER_DEG * 0.7))) + 2
        key = np.floor(lats / cell_deg).astype(int) * 100000 + np.floor(lons / cell_deg).astype(int)
        for k in np.unique(key):
            sel = np.where(key == k)[0]
            rows = ((north - lats[sel]) / res).astype(int)
            cols = ((lons[sel] - west) / res).astype(int)
            r0, r1 = max(rows.min() - buf, 0), min(rows.max() + buf + 1, ds.height)
            c0, c1 = max(cols.min() - buf, 0), min(cols.max() + buf + 1, ds.width)
            if r0 >= r1 or c0 >= c1:
                continue
            arr = ds.read(1, window=Window(c0, r0, c1 - c0, r1 - r0))
            if ds.nodata is not None:
                arr = np.where(arr == ds.nodata, 0, arr)
            out[sel] = pop_within_array(arr, r0, c0, res, west, north, lats[sel], lons[sel], radii_km)
    return out


def block_sum(arr: np.ndarray, f: int) -> np.ndarray:
    """Sum non-overlapping f x f blocks (edges trimmed to a multiple of f)."""
    h, w = (arr.shape[0] // f) * f, (arr.shape[1] // f) * f
    a = np.where(arr[:h, :w] > 0, arr[:h, :w], 0)
    return a.reshape(h // f, f, w // f, f).sum((1, 3))


def grid_population(raster_path, south, west, north, east, cell_deg) -> tuple[np.ndarray, float, float]:
    """Population per grid cell over a bounding box, aligned to the raster grid. Returns (grid, west0, north0)."""
    import rasterio
    from rasterio.windows import Window

    with rasterio.open(raster_path) as ds:
        res = ds.res[0]
        f = max(int(round(cell_deg / res)), 1)
        c0 = max(int((west - ds.bounds.left) / res) // f * f, 0)
        r0 = max(int((ds.bounds.top - north) / res) // f * f, 0)
        c1 = min(int(math.ceil((east - ds.bounds.left) / res / f)) * f, ds.width)
        r1 = min(int(math.ceil((ds.bounds.top - south) / res / f)) * f, ds.height)
        rows = []
        for r in range(r0, r1, f):
            strip = ds.read(1, window=Window(c0, r, c1 - c0, min(f, r1 - r)))
            if ds.nodata is not None:
                strip = np.where(strip == ds.nodata, 0, strip)
            if strip.shape[0] < f:
                strip = np.pad(strip, ((0, f - strip.shape[0]), (0, 0)))
            rows.append(block_sum(strip, f)[0])
        return np.array(rows), ds.bounds.left + c0 * res, ds.bounds.top - r0 * res


def grid_population_exact(raster_path, south: float, west: float, north: float, east: float,
                          cell_deg: float, n_rows: int, n_cols: int, strip: int = 1200) -> np.ndarray:
    """Population per hotspot-grid cell, assigning every raster pixel to the cell that contains its centre.

    The grid (origin west/north, step cell_deg) need not line up with the raster's own pixel grid.
    Reads the raster in horizontal strips, so memory stays small.
    """
    import rasterio
    from rasterio.windows import Window

    out = np.zeros(n_rows * n_cols)
    with rasterio.open(raster_path) as ds:
        res = ds.res[0]
        c0 = max(int(math.floor((west - ds.bounds.left) / res)), 0)
        c1 = min(int(math.ceil((east - ds.bounds.left) / res)), ds.width)
        r0 = max(int(math.floor((ds.bounds.top - north) / res)), 0)
        r1 = min(int(math.ceil((ds.bounds.top - south) / res)), ds.height)
        if c0 >= c1 or r0 >= r1:
            return out.reshape(n_rows, n_cols)
        lon_c = ds.bounds.left + (np.arange(c0, c1) + 0.5) * res
        col_idx = np.floor((lon_c - west) / cell_deg).astype(int)
        okc = (col_idx >= 0) & (col_idx < n_cols)
        for r in range(r0, r1, strip):
            h = min(strip, r1 - r)
            a = ds.read(1, window=Window(c0, r, c1 - c0, h)).astype(np.float64)
            if ds.nodata is not None:
                a[a == ds.nodata] = 0
            a[a < 0] = 0
            lat_c = ds.bounds.top - (np.arange(r, r + h) + 0.5) * res
            row_idx = np.floor((north - lat_c) / cell_deg).astype(int)
            okr = (row_idx >= 0) & (row_idx < n_rows)
            sub = a[np.ix_(okr, okc)]
            if sub.size == 0:
                continue
            flat = (row_idx[okr][:, None] * n_cols + col_idx[okc][None, :]).ravel()
            out += np.bincount(flat, weights=sub.ravel(), minlength=n_rows * n_cols)
    return out.reshape(n_rows, n_cols)
