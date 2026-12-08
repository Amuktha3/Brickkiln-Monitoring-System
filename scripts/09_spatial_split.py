"""Leakage-free, spatially blocked train/val/test split for SentinelKilnDB tiles and kilns.

Why: the official split puts 14,553 physical kilns in more than one split (overlapping tiles), and
neighbouring tiles share landscape. Evaluation on it over-states performance.

How
  1. tiles that share a kiln are glued into one group (connected components) - a kiln never crosses splits
  2. groups are placed in square spatial blocks (--block-deg, default 0.5 deg ~ 50 km)
  3. whole blocks go to train/val/test (target --ratios), greedily balancing CFCBK and tile counts
  4. val/test tiles closer than --buffer-km to any train tile are dropped from evaluation (no pixel overlap)

Outputs
  data/processed/splits/{train,val,test}.txt   absolute image paths (Ultralytics accepts these)
  data/processed/sentinelkilndb_yolo/dataset_spatial.yaml
  data/interim/tile_split.csv, data/interim/kiln_split.csv
  data/reports/spatial_split.md
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import INTERIM, PROCESSED, REPORTS, get_logger  # noqa: E402
from geomkin.geo import components, local_xy  # noqa: E402
from geomkin.kilnlabels import CLASSES  # noqa: E402

log = get_logger("09_split")
YOLO_DIR = PROCESSED / "sentinelkilndb_yolo"


def assign_blocks(blocks: pd.DataFrame, ratios: dict, seed: int) -> dict:
    """Greedy balancing of several quantities at once.

    Blocks are placed largest-first. Each goes to the split that minimises the summed squared gap between
    every split's share and its target ratio, over tiles, kilns and each class (CFCBK weighted x3 because
    it is rare and geographically concentrated).
    """
    metrics = ["n_tiles", "n_kilns", "n_CFCBK", "n_FCBK", "n_Zigzag"]
    wts = np.array([1.0, 1.0, 3.0, 1.0, 1.0])
    b = blocks.sample(frac=1, random_state=seed).sort_values("n_tiles", ascending=False)
    names = list(ratios)
    tot = np.maximum(b[metrics].sum().to_numpy(float), 1)
    target = np.array([ratios[s] for s in names])[:, None]
    have = np.zeros((len(names), len(metrics)))
    out = {}
    for r in b.itertuples(index=False):
        v = np.array([getattr(r, m) for m in metrics], float)
        best, best_loss = None, np.inf
        for i, s in enumerate(names):
            h = have.copy()
            h[i] += v
            loss = float((((h / tot - target) ** 2) * wts).sum())
            if loss < best_loss:
                best, best_loss = i, loss
        have[best] += v
        out[r.block] = names[best]
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--block-deg", type=float, default=0.5)
    ap.add_argument("--ratios", default="0.70,0.15,0.15", help="train,val,test")
    ap.add_argument("--buffer-km", type=float, default=1.4, help="drop eval tiles this close to train tiles")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ratios = dict(zip(("train", "val", "test"), map(float, args.ratios.split(","))))

    tiles = pd.read_csv(INTERIM / "skdb_tiles.csv")
    boxes = pd.read_csv(INTERIM / "skdb_boxes_with_kiln.csv")  # from 08_build_kiln_db.py
    tiles = tiles.reset_index(drop=True)
    tidx = {n: i for i, n in enumerate(tiles.image_name)}

    # 1. glue tiles that share a kiln
    bt = boxes[["kiln_id", "image_name"]].drop_duplicates()
    bt["ti"] = bt.image_name.map(tidx)
    first = bt.groupby("kiln_id").ti.transform("first")
    pairs = np.c_[first.to_numpy(), bt.ti.to_numpy()]
    pairs = pairs[pairs[:, 0] != pairs[:, 1]]
    tiles["group"] = components(len(tiles), pairs)

    # 2. block of each group = block of its mean tile centre
    g = tiles.groupby("group")[["tile_lat", "tile_lon"]].transform("mean")
    tiles["block"] = (np.floor(g.tile_lat / args.block_deg).astype(int).astype(str) + "_"
                      + np.floor(g.tile_lon / args.block_deg).astype(int).astype(str))
    for c in CLASSES:
        if f"n_{c}" not in tiles:
            tiles[f"n_{c}"] = 0
    blocks = tiles.groupby("block").agg(n_tiles=("image_name", "size"), n_kilns=("n_boxes", "sum"),
                                        **{f"n_{c}": (f"n_{c}", "sum") for c in CLASSES}).reset_index()

    # 3. blocks -> splits
    bmap = assign_blocks(blocks, ratios, args.seed)
    tiles["split_spatial"] = tiles.block.map(bmap)

    # 4. buffer: eval tiles overlapping (centre distance < buffer) any train tile -> excluded
    from scipy.spatial import cKDTree

    xy = local_xy(tiles.tile_lat, tiles.tile_lon)
    tr = tiles.split_spatial.eq("train").to_numpy()
    d, _ = cKDTree(xy[tr]).query(xy[~tr])
    drop = np.zeros(len(tiles), bool)
    drop[np.where(~tr)[0][d < args.buffer_km * 1000]] = True
    tiles.loc[drop, "split_spatial"] = "excluded"
    # a kiln whose tile group was excluded is excluded as a whole (keep groups intact)
    excl_groups = set(tiles.loc[drop, "group"])
    tiles.loc[tiles.group.isin(excl_groups) & ~tiles.split_spatial.eq("train"), "split_spatial"] = "excluded"

    tiles[["image_name", "split", "split_spatial", "block", "group", "tile_lat", "tile_lon", "n_boxes"]].to_csv(
        INTERIM / "tile_split.csv", index=False)
    ks = boxes.merge(tiles[["image_name", "split_spatial"]], on="image_name").groupby("kiln_id").split_spatial.agg(
        lambda s: s.iat[0] if s.nunique() == 1 else "CONFLICT")
    assert (ks != "CONFLICT").all(), "a kiln ended up in two splits - grouping failed"
    ks.rename("split_spatial").reset_index().to_csv(INTERIM / "kiln_split.csv", index=False)

    # Ultralytics file lists (images live under <orig split>/images/)
    sdir = PROCESSED / "splits"
    sdir.mkdir(parents=True, exist_ok=True)
    for s in ("train", "val", "test"):
        sub = tiles[tiles.split_spatial == s]
        paths = [(YOLO_DIR / orig / "images" / f"{Path(n).stem}.png").resolve().as_posix()
                 for n, orig in zip(sub.image_name, sub.split)]
        (sdir / f"{s}.txt").write_text("\n".join(paths) + "\n", encoding="utf-8")
    (YOLO_DIR / "dataset_spatial.yaml").write_text(
        f"path: {YOLO_DIR.resolve().as_posix()}\n"
        f"train: {(sdir / 'train.txt').resolve().as_posix()}\n"
        f"val: {(sdir / 'val.txt').resolve().as_posix()}\n"
        f"test: {(sdir / 'test.txt').resolve().as_posix()}\n"
        "names:\n" + "".join(f"  {i}: {c}\n" for i, c in enumerate(CLASSES)), encoding="utf-8")

    # report
    t = tiles.groupby("split_spatial").agg(tiles=("image_name", "size"), boxes=("n_boxes", "sum"),
                                           **{c: (f"n_{c}", "sum") for c in CLASSES})
    k = ks.value_counts().rename("unique_kilns")
    L = ["# Spatially blocked split\n",
         f"Block size {args.block_deg} deg, {len(blocks)} blocks, {tiles.group.nunique():,} tile groups, "
         f"buffer {args.buffer_km} km, seed {args.seed}\n",
         "## Tiles and boxes\n", t.to_string(), "\n", "## Unique kilns\n", k.to_string(), "\n",
         "Every kiln is in exactly one split (checked). `excluded` = evaluation tiles within the buffer of "
         "training imagery; they are not used for training or evaluation.\n",
         "## Old vs new split (tiles)\n", pd.crosstab(tiles.split, tiles.split_spatial).to_string(), "\n"]
    (REPORTS / "spatial_split.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
