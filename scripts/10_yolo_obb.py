"""YOLO11-OBB kiln detection: train, evaluate (box mAP + kiln-level geo metrics), predict with geo-coordinates.

  python scripts/10_yolo_obb.py train   --model yolo11s-obb.pt --epochs 100 --imgsz 256 --batch 64
  python scripts/10_yolo_obb.py val     --weights runs/obb/kiln/weights/best.pt --split test
  python scripts/10_yolo_obb.py predict --weights runs/obb/kiln/weights/best.pt --split test
  python scripts/10_yolo_obb.py evalgeo --split test          # kiln-level P/R/F1 vs ground-truth kilns
  python scripts/10_yolo_obb.py smoke                         # 1-epoch run on 64 tiles to test the setup
  python scripts/10_yolo_obb.py train --resume                # continue after a Colab disconnect

Uses the spatially blocked split from 09_spatial_split.py (dataset_spatial.yaml).
Tiles are 128 px; training at --imgsz 256 upsamples them, which helps with ~10-15 px kilns.
OBB coordinates -> lat/lon use the calibrated degree-pixel geometry (kilnlabels.pixel_to_latlon).

Outputs
  runs/obb/<name>/...                      Ultralytics training run (weights, curves, results.csv)
  data/processed/detections_boxes_<split>.csv   one row per detected box (tile, pixel centre, lat/lon, class, conf)
  data/processed/detections_kilns_<split>.csv   boxes from overlapping tiles merged into kilns
  data/reports/detection_<split>.json      box mAP (val) and kiln-level geo metrics (evalgeo)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from geomkin.common import INTERIM, PROCESSED, REPORTS, get_logger  # noqa: E402
from geomkin.geo import dedup_boxes, local_xy  # noqa: E402
from geomkin.kilnlabels import CLASSES, parse_tile_name, pixel_to_latlon  # noqa: E402

log = get_logger("10_yolo")
YAML = PROCESSED / "sentinelkilndb_yolo" / "dataset_spatial.yaml"
SPLITS = PROCESSED / "splits"


def cmd_train(a):
    from ultralytics import YOLO

    if not YAML.exists():
        sys.exit("dataset_spatial.yaml missing - run 08_build_kiln_db.py and 09_spatial_split.py first")
    last = ROOT / "runs" / "obb" / a.name / "weights" / "last.pt"
    if a.resume:
        if not last.exists():
            sys.exit(f"nothing to resume: {last} does not exist - run 'train' without --resume")
        import torch

        ckpt = torch.load(last, map_location="cpu", weights_only=False)
        if ckpt.get("optimizer") is None or ckpt.get("epoch", -1) == -1:
            log.info("training '%s' already FINISHED (best weights: %s) - nothing to resume, skipping",
                     a.name, last.with_name("best.pt"))
            return
        log.info("resuming interrupted training from %s (epoch %s)", last, ckpt.get("epoch"))
        YOLO(str(last)).train(resume=True)
        return
    model = YOLO(a.model)
    model.train(data=str(YAML), epochs=a.epochs, imgsz=a.imgsz, batch=a.batch, device=a.device, fraction=a.fraction,
                project=str(ROOT / "runs" / "obb"), name=a.name, exist_ok=True, patience=a.patience,
                workers=a.workers, cos_lr=True, seed=0, deterministic=False,
                degrees=180.0, flipud=0.5, fliplr=0.5, mosaic=1.0, close_mosaic=10, scale=0.3,
                hsv_h=0.01, hsv_s=0.4, hsv_v=0.3, plots=True)
    log.info("best weights: %s", ROOT / "runs" / "obb" / a.name / "weights" / "best.pt")


def need_data():
    if not YAML.exists() or not (SPLITS / "test.txt").exists():
        sys.exit("Tile data/splits are missing (a new Colab runtime starts empty). Re-run the data cell "
                 "(01, 02, 07, 08, 09) first - your trained weights on Drive are not affected.")
    if not Path(split_paths("test")[0]).exists():
        sys.exit("Split files point to images that no longer exist - re-run the data cell (01, 02, 07, 08, 09).")


def cmd_val(a):
    from ultralytics import YOLO

    need_data()
    if not Path(a.weights).exists():
        sys.exit(f"weights not found: {a.weights}")
    m = YOLO(a.weights).val(data=str(YAML), split=a.split, imgsz=a.imgsz, batch=a.batch, device=a.device,
                            plots=True, project=str(ROOT / "runs" / "obb"), name=f"val_{a.split}", exist_ok=True)
    box = m.box
    rep = {"split": a.split, "precision": float(box.mp), "recall": float(box.mr), "mAP50": float(box.map50),
           "mAP50_95": float(box.map),
           "per_class_mAP50_95": {CLASSES[int(i)]: float(v) for i, v in zip(m.ap_class_index, box.maps[m.ap_class_index])}}
    out = REPORTS / f"detection_{a.split}.json"
    old = json.loads(out.read_text()) if out.exists() else {}
    old["box_metrics"] = rep
    out.write_text(json.dumps(old, indent=2))
    print(json.dumps(rep, indent=2))


def split_paths(split: str) -> list[str]:
    p = SPLITS / f"{split}.txt"
    if not p.exists():
        sys.exit(f"{p} missing - run 09_spatial_split.py")
    return [s for s in p.read_text().split("\n") if s.strip()]


def cmd_predict(a):
    from ultralytics import YOLO

    need_data()
    model = YOLO(a.weights)
    paths = split_paths(a.split) if a.split != "all" else sum((split_paths(s) for s in ("train", "val", "test")), [])
    rows = []
    for i in range(0, len(paths), 512):
        for r in model.predict(paths[i:i + 512], imgsz=a.imgsz, conf=a.conf, iou=0.5, device=a.device,
                               stream=True, verbose=False):
            if r.obb is None or len(r.obb) == 0:
                continue
            name = Path(r.path).name
            tlat, tlon = parse_tile_name(name)
            xywhr = r.obb.xywhr.cpu().numpy()
            for (cx, cy, w, h, rot), c, cf in zip(xywhr, r.obb.cls.cpu().numpy(), r.obb.conf.cpu().numpy()):
                la, lo = pixel_to_latlon(float(cx), float(cy), tlat, tlon)
                rows.append([name, float(cx), float(cy), float(w), float(h), float(rot), CLASSES[int(c)], float(cf),
                             la, lo, tlat, tlon])
        log.info("  %d/%d tiles", min(i + 512, len(paths)), len(paths))
    det = pd.DataFrame(rows, columns=["image_name", "px", "py", "w_px", "h_px", "rot", "class", "conf",
                                      "lat_approx", "lon_approx", "tile_lat", "tile_lon"])
    det.insert(0, "box_id", np.arange(len(det)))
    det["split"] = a.split
    det.to_csv(PROCESSED / f"detections_boxes_{a.split}.csv", index=False)
    kilns = merge_detections(det)
    kilns.to_csv(PROCESSED / f"detections_kilns_{a.split}.csv", index=False)
    log.info("%d boxes -> %d detected kilns (%s)", len(det), len(kilns), a.split)


def merge_detections(det: pd.DataFrame, radius: float = 40) -> pd.DataFrame:
    """Merge detections of one kiln from overlapping tiles: max confidence, confidence-weighted class vote."""
    if det.empty:
        return pd.DataFrame(columns=["det_kiln_id", "lat", "lon", "class", "conf", "n_boxes"])
    b, _ = dedup_boxes(det, radius, prefix="DK")
    out = []
    for kid, g in b.groupby("kiln_id"):
        votes = g.groupby("class").conf.sum()
        w = g.conf / g.conf.sum()
        out.append({"det_kiln_id": kid, "lat": float((g.lat_approx * w).sum()), "lon": float((g.lon_approx * w).sum()),
                    "class": votes.idxmax(), "conf": float(g.conf.max()), "n_boxes": len(g),
                    **{f"vote_{c}": float(votes.get(c, 0) / votes.sum()) for c in CLASSES}})
    return pd.DataFrame(out)


def geo_eval(det: pd.DataFrame, gt: pd.DataFrame, radius: float = 30) -> dict:
    """Kiln-level detection metrics: greedy one-to-one matching of detected kilns to ground-truth kilns."""
    from scipy.spatial import cKDTree

    res = {"n_gt": int(len(gt)), "n_det": int(len(det)), "radius_m": radius}
    if len(det) == 0 or len(gt) == 0:
        return {**res, "precision": 0.0, "recall": 0.0, "f1": 0.0}
    lat0 = float(gt.lat.mean())
    xd, xg = local_xy(det.lat, det.lon, lat0), local_xy(gt.lat, gt.lon, lat0)
    cand = cKDTree(xg).query_ball_point(xd, radius)
    pairs = sorted(((float(np.hypot(*(xd[i] - xg[j]))), i, j) for i, js in enumerate(cand) for j in js))
    ud, ug, m = set(), set(), []
    for d, i, j in pairs:
        if i in ud or j in ug:
            continue
        ud.add(i)
        ug.add(j)
        m.append((i, j, d))
    tp = len(m)
    p, r = tp / len(det), tp / len(gt)
    res.update({"tp": tp, "precision": p, "recall": r, "f1": 2 * p * r / (p + r) if p + r else 0.0,
                "median_loc_error_m": float(np.median([x[2] for x in m])) if m else None})
    mi, mj = np.array([x[0] for x in m], int), np.array([x[1] for x in m], int)
    dc, gc = det["class"].to_numpy(), gt["class"].to_numpy()
    res["class_accuracy_on_matched"] = float((dc[mi] == gc[mj]).mean()) if tp else None
    per = {}
    for c in CLASSES:  # class-aware: a hit needs the right class
        tpc = int(((dc[mi] == c) & (gc[mj] == c)).sum())
        nd, ng = int((dc == c).sum()), int((gc == c).sum())
        pc, rc = (tpc / nd if nd else 0.0), (tpc / ng if ng else 0.0)
        per[c] = {"precision": pc, "recall": rc, "f1": 2 * pc * rc / (pc + rc) if pc + rc else 0.0,
                  "n_gt": ng, "n_det": nd}
    res["per_class"] = per
    return res


def cmd_evalgeo(a):
    p = PROCESSED / f"detections_kilns_{a.split}.csv"
    if not p.exists():
        sys.exit(f"{p.name} missing - run 'predict --split {a.split}' first")
    det = pd.read_csv(PROCESSED / f"detections_kilns_{a.split}.csv")
    ks = pd.read_csv(INTERIM / "kiln_split.csv")
    uk = pd.read_csv(INTERIM / "skdb_kilns_unique.csv").merge(ks, on="kiln_id")
    gt = uk[uk.split_spatial == a.split]
    res = geo_eval(det, gt, a.radius)
    out = REPORTS / f"detection_{a.split}.json"
    old = json.loads(out.read_text()) if out.exists() else {}
    old["kiln_level"] = res
    out.write_text(json.dumps(old, indent=2))
    print(json.dumps(res, indent=2))


def cmd_smoke(a):
    from ultralytics import YOLO

    sdir = SPLITS / "smoke"
    sdir.mkdir(parents=True, exist_ok=True)
    for s in ("train", "val"):
        (sdir / f"{s}.txt").write_text("\n".join(split_paths(s)[:64]) + "\n")
    y = YAML.with_name("dataset_smoke.yaml")
    y.write_text(YAML.read_text().replace(str((SPLITS / "train.txt").resolve().as_posix()),
                                          (sdir / "train.txt").resolve().as_posix())
                 .replace(str((SPLITS / "val.txt").resolve().as_posix()), (sdir / "val.txt").resolve().as_posix()))
    YOLO(a.model).train(data=str(y), epochs=1, imgsz=a.imgsz, batch=8, device=a.device, workers=0,
                        project=str(ROOT / "runs" / "obb"), name="smoke", exist_ok=True, plots=False)
    log.info("Smoke test OK - the full training setup works.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["train", "val", "predict", "evalgeo", "smoke"])
    ap.add_argument("--model", default="yolo11s-obb.pt", help="pretrained OBB checkpoint (n/s/m/l/x)")
    ap.add_argument("--weights", default=str(ROOT / "runs" / "obb" / "kiln" / "weights" / "best.pt"))
    ap.add_argument("--name", default="kiln")
    ap.add_argument("--epochs", type=int, default=100)
    ap.add_argument("--patience", type=int, default=20)
    ap.add_argument("--imgsz", type=int, default=256)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--workers", type=int, default=4, help="use 0 on Windows if dataloader errors appear")
    ap.add_argument("--device", default=None, help="0 for first GPU, cpu, or leave empty for auto")
    ap.add_argument("--split", default="test", choices=["train", "val", "test", "all"])
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--resume", action="store_true", help="continue an interrupted training run")
    ap.add_argument("--fraction", type=float, default=1.0, help="share of training tiles used per epoch (CPU: 0.5)")
    ap.add_argument("--radius", type=float, default=30, help="kiln-level match radius (m) for evalgeo")
    a = ap.parse_args()
    {"train": cmd_train, "val": cmd_val, "predict": cmd_predict, "evalgeo": cmd_evalgeo, "smoke": cmd_smoke}[a.cmd](a)


if __name__ == "__main__":
    main()
