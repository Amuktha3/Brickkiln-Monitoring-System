"""Dataset 1 - SentinelKilnDB (Hugging Face Hub API).

Downloads the parquet shards with huggingface_hub, then converts them into:
  data/processed/sentinelkilndb_yolo/{train,val,test}/{images,labels}/   (Ultralytics OBB layout)
  data/processed/sentinelkilndb_yolo/dataset.yaml
  data/interim/skdb_tiles.csv     one row per tile: split, tile lat/lon, kiln counts per class
  data/interim/skdb_kilns.csv     one row per annotated box: pixel centroid, approx lat/lon, class

Usage:
  python scripts/01_download_sentinelkilndb.py                 # full download + convert
  python scripts/01_download_sentinelkilndb.py --max-rows 2000 # quick smoke test per split
  python scripts/01_download_sentinelkilndb.py --skip-download # convert already-downloaded shards

Licence: CC BY-NC 4.0 (non-commercial). Cite Mondal et al., NeurIPS 2025 D&B.
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geomkin.common import INTERIM, PROCESSED, RAW, get_logger  # noqa: E402
from geomkin.kilnlabels import CLASSES, parse_label, parse_tile_name, pixel_to_latlon  # noqa: E402

log = get_logger("01_sentinelkilndb")
REPO_ID = "SustainabilityLabIITGN/SentinelKilnDB"
RAW_DIR = RAW / "sentinelkilndb"
OUT_DIR = PROCESSED / "sentinelkilndb_yolo"
SPLIT_ALIASES = {"train": "train", "validation": "val", "valid": "val", "val": "val", "test": "test"}


def download(token: str | None) -> None:
    from huggingface_hub import snapshot_download

    log.info("Downloading %s parquet shards -> %s", REPO_ID, RAW_DIR)
    snapshot_download(
        repo_id=REPO_ID,
        repo_type="dataset",
        local_dir=RAW_DIR,
        allow_patterns=["*.parquet", "README.md", "*.json"],
        max_workers=8,
        token=token,
    )


def split_of(path: Path) -> str | None:
    """Find train/val/test in any folder or file-name token: val_0001.parquet, validation-00000-of-3, val/x.parquet."""
    import re

    rel = path.relative_to(RAW_DIR) if path.is_relative_to(RAW_DIR) else path
    for part in reversed(rel.parts):
        for tok in re.split(r"[-_.\s]+", part.lower()):
            if tok in SPLIT_ALIASES:
                return SPLIT_ALIASES[tok]
    return None


def image_bytes(cell) -> bytes:
    if isinstance(cell, dict):
        return cell.get("bytes") or Path(cell["path"]).read_bytes()
    if isinstance(cell, (bytes, bytearray)):
        return bytes(cell)
    raise TypeError(f"unexpected image cell type {type(cell)}")


def convert(max_rows: int | None, label_col: str) -> None:
    import pyarrow.parquet as pq

    shards = sorted(RAW_DIR.rglob("*.parquet"))
    if not shards:
        sys.exit(f"No parquet files under {RAW_DIR}. Run without --skip-download first.")
    log.info("Found %d parquet shards", len(shards))

    tiles_f = open(INTERIM / "skdb_tiles.csv", "w", newline="")
    kilns_f = open(INTERIM / "skdb_kilns.csv", "w", newline="")
    tiles_w = csv.writer(tiles_f)
    kilns_w = csv.writer(kilns_f)
    tiles_w.writerow(["image_name", "split", "tile_lat", "tile_lon", "n_boxes", *[f"n_{c}" for c in CLASSES]])
    kilns_w.writerow(["box_id", "image_name", "split", "class", "px", "py", "lat_approx", "lon_approx",
                      "tile_lat", "tile_lon"])

    seen = Counter()
    bad_labels = 0
    box_id = 0
    for shard in shards:
        split = split_of(shard)
        if split is None:
            log.warning("cannot infer split for %s, skipping", shard)
            continue
        img_dir = OUT_DIR / split / "images"
        lbl_dir = OUT_DIR / split / "labels"
        img_dir.mkdir(parents=True, exist_ok=True)
        lbl_dir.mkdir(parents=True, exist_ok=True)

        pf = pq.ParquetFile(shard)
        cols = pf.schema_arrow.names
        if label_col not in cols:
            sys.exit(f"{label_col!r} not in parquet columns {cols}")
        log.info("%s [%s]: %d rows", shard.name, split, pf.metadata.num_rows)

        for batch in pf.iter_batches(batch_size=512, columns=["image_name", "image", label_col]):
            for row in batch.to_pylist():
                if max_rows and seen[split] >= max_rows:
                    break
                name = row["image_name"]
                stem = Path(name).stem
                tile_lat, tile_lon = parse_tile_name(name)

                (img_dir / f"{stem}.png").write_bytes(image_bytes(row["image"]))

                lines, counts = [], Counter()
                for entry in row[label_col] or []:
                    try:
                        obb = parse_label(entry)
                    except ValueError as e:
                        bad_labels += 1
                        if bad_labels <= 5:
                            log.warning("bad label in %s: %s", name, e)
                        continue
                    lines.append(obb.to_yolo_obb_line())
                    counts[obb.cls] += 1
                    px, py = obb.centroid
                    lat, lon = pixel_to_latlon(px, py, tile_lat, tile_lon, anchor="center")
                    kilns_w.writerow([box_id, name, split, obb.cls, f"{px:.2f}", f"{py:.2f}",
                                      f"{lat:.6f}", f"{lon:.6f}", tile_lat, tile_lon])
                    box_id += 1
                # empty label file == negative sample (Ultralytics treats it as background)
                (lbl_dir / f"{stem}.txt").write_text("\n".join(lines) + ("\n" if lines else ""))
                tiles_w.writerow([name, split, tile_lat, tile_lon, sum(counts.values()),
                                  *[counts[c] for c in CLASSES]])
                seen[split] += 1
            if max_rows and seen[split] >= max_rows:
                break

    tiles_f.close()
    kilns_f.close()

    yaml_path = OUT_DIR / "dataset.yaml"
    yaml_path.write_text(
        f"path: {OUT_DIR.as_posix()}\n"
        "train: train/images\nval: val/images\ntest: test/images\n"
        "names:\n" + "".join(f"  {i}: {c}\n" for i, c in enumerate(CLASSES))
    )
    log.info("Tiles per split: %s | boxes: %d | unparsable labels: %d", dict(seen), box_id, bad_labels)
    log.info("Wrote %s, %s, %s", yaml_path, INTERIM / "skdb_tiles.csv", INTERIM / "skdb_kilns.csv")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skip-download", action="store_true")
    ap.add_argument("--max-rows", type=int, default=None, help="limit tiles per split (smoke test)")
    ap.add_argument("--label-col", default="yolo_obb_label", choices=["yolo_obb_label", "dota_label"])
    ap.add_argument("--hf-token", default=None, help="only needed if the repo becomes gated")
    args = ap.parse_args()
    if not args.skip_download:
        download(args.hf_token)
    convert(args.max_rows, args.label_col)


if __name__ == "__main__":
    main()
