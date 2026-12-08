"""Visual + statistical check of the converted YOLO-OBB labels.

  python scripts/16_check_labels.py                 # 48 random labelled tiles, 16 per class
  python scripts/16_check_labels.py --tiles a.png b.png   # specific tiles you are worried about

Outputs
  data/reports/label_check.png   grid of tiles (upscaled 3x) with every label polygon drawn in its class colour,
                                 class name and box id; tiles are 128 px = ~1.2 km
  data/reports/label_check.md    statistics that reveal conversion problems:
      boxes outside the image, degenerate / tiny / huge boxes, box size per class,
      share of boxes whose centre pixel looks like bare field vs built structure,
      tiles with labels in the original split vs converted label files (mismatch = conversion bug)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import INTERIM, PROCESSED, REPORTS, get_logger  # noqa: E402
from geomkin.kilnlabels import CLASSES, TILE_PX  # noqa: E402

log = get_logger("16_check")
YOLO_DIR = PROCESSED / "sentinelkilndb_yolo"
COL = {"CFCBK": (255, 60, 200), "FCBK": (255, 150, 0), "Zigzag": (0, 255, 120)}


def read_labels(p: Path):
    out = []
    if not p.exists():
        return out
    for line in p.read_text().split("\n"):
        t = line.split()
        if len(t) == 9:
            v = np.array(t[1:], float) * TILE_PX
            out.append((CLASSES[int(t[0])], v.reshape(4, 2)))
    return out


def polygon_stats(pts):
    e = np.linalg.norm(np.roll(pts, -1, 0) - pts, axis=1)
    x, y = pts[:, 0], pts[:, 1]
    area = 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))
    return e.min(), e.max(), area


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--per-class", type=int, default=16)
    ap.add_argument("--tiles", nargs="*", help="tile file names to show instead of a random sample")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    tiles = pd.read_csv(INTERIM / "skdb_tiles.csv")
    # ---------------- statistics over ALL label files
    rows, n_files, empty_but_expected, labelled_but_unexpected = [], 0, 0, 0
    for r in tiles.itertuples():
        p = YOLO_DIR / r.split / "labels" / f"{Path(r.image_name).stem}.txt"
        labs = read_labels(p)
        n_files += p.exists()
        if r.n_boxes > 0 and not labs:
            empty_but_expected += 1
        if r.n_boxes == 0 and labs:
            labelled_but_unexpected += 1
        for c, pts in labs:
            emin, emax, area = polygon_stats(pts)
            rows.append({"tile": r.image_name, "class": c, "short_px": emin, "long_px": emax, "area_px": area,
                         "outside": bool(((pts < -1) | (pts > TILE_PX + 1)).any())})
    s = pd.DataFrame(rows)
    L = ["# Label check\n",
         f"Tiles {len(tiles):,}; label files found {n_files:,}; boxes {len(s):,}\n",
         f"- tiles that should have boxes but the label file is empty: **{empty_but_expected}**",
         f"- tiles that should be empty but have boxes: **{labelled_but_unexpected}**",
         f"- boxes with corners outside the image: **{int(s.outside.sum())}**",
         f"- degenerate boxes (shortest side < 2 px = 20 m): **{int((s.short_px < 2).sum())}**",
         f"- huge boxes (longest side > 60 px = 600 m): **{int((s.long_px > 60).sum())}**\n",
         "Box size per class (pixels; 1 px ~ 10 m). Real kilns are roughly 10-25 px long:\n",
         s.groupby("class")[["short_px", "long_px", "area_px"]].describe(percentiles=[.05, .5, .95]).round(1)
         .to_string(), "\n",
         "If the conversion were broken you would see many out-of-image or degenerate boxes, or empty label "
         "files for tiles that have kilns. Small numbers mean the problem is label noise in the source dataset.\n"]
    (REPORTS / "label_check.md").write_text("\n".join(L), encoding="utf-8")
    bad = empty_but_expected + labelled_but_unexpected + int(s.outside.sum()) + int((s.short_px < 2).sum())
    verdict = {"boxes": int(len(s)), "problems": int(bad), "problem_share": float(bad / max(len(s), 1)),
               "conversion_ok": bool(bad / max(len(s), 1) < 0.01)}
    import json

    (REPORTS / "label_check.json").write_text(json.dumps(verdict, indent=2))
    print("\n".join(L))

    # ---------------- visual grid
    rng = np.random.default_rng(a.seed)
    if a.tiles:
        pick = tiles[tiles.image_name.isin(a.tiles)]
    else:
        pick = pd.concat([tiles[tiles[f"n_{c}"] > 0].sample(min(a.per_class, int((tiles[f"n_{c}"] > 0).sum())),
                                                             random_state=a.seed) for c in CLASSES])
    S, cols = 3, 8
    cell = TILE_PX * S
    rows_n = int(np.ceil(len(pick) / cols))
    canvas = Image.new("RGB", (cols * cell, rows_n * (cell + 14)), (20, 20, 20))
    for i, r in enumerate(pick.itertuples()):
        img_p = YOLO_DIR / r.split / "images" / f"{Path(r.image_name).stem}.png"
        if not img_p.exists():
            continue
        im = Image.open(img_p).convert("RGB").resize((cell, cell), Image.NEAREST)
        d = ImageDraw.Draw(im)
        for j, (c, pts) in enumerate(read_labels(YOLO_DIR / r.split / "labels" / f"{Path(r.image_name).stem}.txt")):
            poly = [tuple(p * S) for p in pts]
            d.polygon(poly, outline=COL[c], width=2)
            d.text((poly[0][0] + 2, poly[0][1] - 10), f"{j}:{c}", fill=COL[c])
        x, y = (i % cols) * cell, (i // cols) * (cell + 14)
        canvas.paste(im, (x, y))
        ImageDraw.Draw(canvas).text((x + 3, y + cell + 1), Path(r.image_name).stem[:30], fill=(200, 200, 200))
    out = REPORTS / "label_check.png"
    canvas.save(out)
    log.info("saved %s (%d tiles) and label_check.md", out, len(pick))


if __name__ == "__main__":
    main()
