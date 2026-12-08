"""Parsing SentinelKilnDB labels and converting tile pixels to approximate geo-coordinates.

SentinelKilnDB facts used here (from the dataset card):
  * tiles are 128 x 128 px RGB at 10 m/px  -> ~1.28 km x 1.28 km
  * file names are "<lat>,<lon>.png" (the card shows "_" in some places)
  * YOLO-OBB label: class_name x1 y1 x2 y2 x3 y3 x4 y4
  * DOTA label:     x1 y1 x2 y2 x3 y3 x4 y4 class_name difficult

NOT documented (verify with scripts/06_audit_datasets.py before trusting geo output):
  * whether the lat/lon in the file name is the tile CENTRE or a corner
  * whether YOLO-OBB coordinates are normalised (0-1) or pixels
  * the projection the tiles were cut in
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

CLASSES = ["CFCBK", "FCBK", "Zigzag"]
CLASS_TO_ID = {c.lower(): i for i, c in enumerate(CLASSES)}
TILE_PX = 128
GSD_M = 10.0
M_PER_DEG_LAT = 111_320.0
# Calibrated with scripts/07_calibrate_tile_geometry.py on 58,529 cross-tile duplicate pairs:
# tiles use fixed-DEGREE pixels (EPSG:4326 grid), ~10.07 m north-south and ~10.07*cos(lat) m east-west.
PIXEL_DEG = 10.069 / M_PER_DEG_LAT

_NAME_RE = re.compile(r"(-?\d+(?:\.\d+)?)[,_ ](-?\d+(?:\.\d+)?)")


def parse_tile_name(name: str) -> tuple[float, float]:
    """'20.1249_72.7295.png' or '20.1249,72.7295.png' -> (lat, lon)."""
    stem = name.rsplit("/", 1)[-1]
    stem = stem[: -len(".png")] if stem.lower().endswith(".png") else stem
    m = _NAME_RE.fullmatch(stem.strip())
    if not m:
        raise ValueError(f"cannot parse lat/lon from tile name {name!r}")
    lat, lon = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"out-of-range lat/lon in {name!r}")
    return lat, lon


@dataclass
class OBB:
    cls: str
    pts: list[tuple[float, float]]  # 4 corners, pixel units

    @property
    def cls_id(self) -> int:
        return CLASS_TO_ID[self.cls.lower()]

    @property
    def centroid(self) -> tuple[float, float]:
        xs, ys = zip(*self.pts)
        return sum(xs) / 4, sum(ys) / 4

    def to_yolo_obb_line(self) -> str:
        """Ultralytics OBB format: class_id x1 y1 ... x4 y4, normalised to [0,1]."""
        flat = " ".join(f"{min(max(v / TILE_PX, 0.0), 1.0):.6f}" for p in self.pts for v in p)
        return f"{self.cls_id} {flat}"


def _tokens(entry) -> list[str]:
    if isinstance(entry, (list, tuple)):
        return [str(t) for t in entry]
    return [t for t in re.split(r"[,\s]+", str(entry).strip()) if t]


def _is_number(tok: str) -> bool:
    try:
        float(tok)
        return True
    except ValueError:
        return False


def parse_label(entry) -> OBB:
    """Parse one YOLO-OBB or DOTA label entry (string or list) into pixel-space OBB.

    Detects the layout from where the class name sits, and detects normalised
    coordinates (all values <= 1.0) vs pixel coordinates.
    """
    toks = _tokens(entry)
    if len(toks) < 9:
        raise ValueError(f"label has {len(toks)} tokens, need >= 9: {entry!r}")
    if not _is_number(toks[0]):  # YOLO-OBB: class first
        cls, nums = toks[0], toks[1:9]
    elif not _is_number(toks[8]):  # DOTA: class after 8 coords
        cls, nums = toks[8], toks[:8]
    elif toks[0].isdigit() and int(toks[0]) < len(CLASSES):  # numeric class id first
        cls, nums = CLASSES[int(toks[0])], toks[1:9]
    else:
        raise ValueError(f"cannot locate class in label {entry!r}")
    vals = [float(v) for v in nums]
    if cls.lower() not in CLASS_TO_ID:
        raise ValueError(f"unknown class {cls!r}")
    if max(abs(v) for v in vals) <= 1.0:
        vals = [v * TILE_PX for v in vals]
    pts = [(vals[i], vals[i + 1]) for i in range(0, 8, 2)]
    return OBB(cls=CLASSES[CLASS_TO_ID[cls.lower()]], pts=pts)


def pixel_to_latlon(px: float, py: float, tile_lat: float, tile_lon: float,
                    anchor: str = "center", geometry: str = "degree") -> tuple[float, float]:
    """Tile pixel -> WGS84.

    geometry="degree" (default, calibrated): every pixel is PIXEL_DEG x PIXEL_DEG degrees.
    geometry="flat10": every pixel is 10 m x 10 m on the ground (original assumption, kept for comparison).
    anchor="center": tile name is the tile centre (confirmed by the audit); "topleft" for the corner.
    """
    if geometry == "degree":
        if anchor == "center":
            dx, dy = px - TILE_PX / 2, TILE_PX / 2 - py
        elif anchor == "topleft":
            dx, dy = px, -py
        else:
            raise ValueError(anchor)
        return tile_lat + dy * PIXEL_DEG, tile_lon + dx * PIXEL_DEG
    if anchor == "center":
        dx_m = (px - TILE_PX / 2) * GSD_M
        dy_m = (TILE_PX / 2 - py) * GSD_M
    elif anchor == "topleft":
        dx_m = px * GSD_M
        dy_m = -py * GSD_M
    else:
        raise ValueError(anchor)
    lat = tile_lat + dy_m / M_PER_DEG_LAT
    lon = tile_lon + dx_m / (M_PER_DEG_LAT * math.cos(math.radians(tile_lat)))
    return lat, lon


def haversine_m(lat1, lon1, lat2, lon2):
    """Vectorised-friendly haversine distance in metres (works with numpy arrays)."""
    import numpy as np

    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6_371_000 * np.arcsin(np.sqrt(a))
