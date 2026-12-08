"""One-command, restart-safe Colab runner for GeoM-KIN.

    !python scripts/colab_pipeline.py --drive /content/drive/MyDrive/geomkin_colab

Re-run the same command after ANY disconnect or runtime reset. Every step checks Drive first and is
skipped when its result already exists - finished training is never repeated.

Steps (state is kept on Drive)
  1. data        restore the prepared tiles/splits from Drive cache (minutes), or build them once (01,02,07,08,09)
                 and save the cache  -> DRIVE/cache/data.tar
  2. yolo_train  skipped if runs/obb/kiln finished; resumed if it was interrupted; GPU only
  3. yolo_eval   test-set mAP + kiln-level geo metrics (CPU is fine)  -> DRIVE/reports, DRIVE/outputs
  4. s2          Sentinel-2 series for --s2-sample kilns (05 skips kilns already fetched)
  5. classifier  11 + 12 with --resume: finished experiments are skipped; GPU only
  6. package     DRIVE/geomkin_results.zip for the laptop
"""
from __future__ import annotations

import argparse
import glob
import os
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def say(msg):
    print(f"\n\033[1m=== {msg}\033[0m", flush=True)


def run(args: list[str]) -> None:
    print("$ python", " ".join(args), flush=True)
    r = subprocess.run([PY, *args], cwd=ROOT)
    if r.returncode != 0:
        sys.exit(f"\nSTEP FAILED: python {' '.join(args)}\nFix the error above, then re-run this command - "
                 "finished steps will be skipped.")


def has_gpu() -> bool:
    try:
        import torch

        return torch.cuda.is_available()
    except ImportError:
        return False


def link(local: Path, remote: Path) -> None:
    remote.mkdir(parents=True, exist_ok=True)
    local.parent.mkdir(parents=True, exist_ok=True)
    if local.is_symlink():
        return
    if local.exists():
        # keep anything already produced locally, then replace the folder with the Drive link
        for f in local.iterdir():
            dest = remote / f.name
            if not dest.exists():
                shutil.move(str(f), str(dest))
        shutil.rmtree(local)
    local.symlink_to(remote)


def data_ready() -> bool:
    t = ROOT / "data/processed/splits/test.txt"
    if not t.exists() or not (ROOT / "data/processed/sentinelkilndb_yolo/dataset_spatial.yaml").exists():
        return False
    first = next((s for s in t.read_text().split("\n") if s.strip()), None)
    return bool(first) and Path(first).exists()


CACHE_MEMBERS = ["data/processed/sentinelkilndb_yolo", "data/processed/splits", "data/processed/kiln_db.csv"]


def step_data(drive: Path, dry: bool) -> None:
    say("1/6 data")
    if data_ready():
        print("tile data already present - skip")
        return
    cache = drive / "cache" / "data.tar"
    if cache.exists():
        print(f"restoring prepared data from {cache} ({cache.stat().st_size / 1e9:.1f} GB) ...")
        if not dry:
            t0 = time.time()
            with tarfile.open(cache) as tf:
                try:
                    tf.extractall(ROOT, filter="data")
                except TypeError:  # Python < 3.12
                    tf.extractall(ROOT)
            print(f"restored in {(time.time() - t0) / 60:.1f} min")
        if dry or data_ready():
            return
        print("cache incomplete - rebuilding")
    if dry:
        print("would build: 01 02 07 08 09 and cache to Drive")
        return
    raw = list((ROOT / "data/raw/sentinelkilndb").rglob("*.parquet"))
    run(["scripts/01_download_sentinelkilndb.py", *(["--skip-download"] if raw else [])])
    run(["scripts/02_download_apad.py", "--no-s3"])
    run(["scripts/07_calibrate_tile_geometry.py", "--apply"])
    run(["scripts/08_build_kiln_db.py"])
    run(["scripts/09_spatial_split.py"])
    free = shutil.disk_usage(drive).free / 1e9
    if free < 8:
        print(f"WARNING: only {free:.1f} GB free on Drive - not caching data (a reset will rebuild it)")
        return
    print("caching prepared data to Drive (one time, several minutes) ...")
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix(".tar.part")
    with tarfile.open(tmp, "w") as tf:
        for m in CACHE_MEMBERS + [str(p.relative_to(ROOT)) for p in (ROOT / "data/interim").glob("*.csv")]:
            if (ROOT / m).exists():
                tf.add(ROOT / m, arcname=m)
    tmp.rename(cache)
    print(f"cached: {cache} ({cache.stat().st_size / 1e9:.1f} GB)")


def yolo_state() -> str:
    w = ROOT / "runs/obb/kiln/weights"
    if not (w / "last.pt").exists():
        return "missing"
    try:
        import torch

        ck = torch.load(w / "last.pt", map_location="cpu", weights_only=False)
        return "finished" if ck.get("optimizer") is None or ck.get("epoch", -1) == -1 else "interrupted"
    except Exception:
        return "finished" if (w / "best.pt").exists() else "missing"


def step_yolo_train(args, dry: bool) -> bool:
    say("2/6 YOLO training")
    st = yolo_state()
    if st == "finished":
        print("already finished - skip (weights: runs/obb/kiln/weights/best.pt)")
        return True
    if not has_gpu():
        print(f"YOLO training is {st} and needs a GPU. Switch the runtime to T4 GPU and re-run.")
        return False
    if dry:
        print("would", "resume" if st == "interrupted" else "train")
        return True
    if st == "interrupted":
        run(["scripts/10_yolo_obb.py", "train", "--resume"])
    else:
        run(["scripts/10_yolo_obb.py", "train", "--model", "yolo11s-obb.pt", "--epochs", str(args.epochs),
             "--patience", "10", "--imgsz", "256", "--batch", "128", "--workers", "2"])
    return True


def step_yolo_eval(drive: Path, dry: bool) -> None:
    say("3/6 YOLO test evaluation")
    out = drive / "outputs"
    rep = ROOT / "data/reports/detection_test.json"
    if rep.exists() and "kiln_level" in rep.read_text() and (out / "detections_kilns_test.csv").exists():
        print("already done - skip")
        return
    if dry:
        print("would run val / predict / evalgeo on the test split")
        return
    if not has_gpu():
        print("no GPU - running on CPU (slower, roughly 30-60 min)")
    if not (rep.exists() and "box_metrics" in rep.read_text()):
        run(["scripts/10_yolo_obb.py", "val", "--split", "test", "--batch", "64"])
    if not (out / "detections_kilns_test.csv").exists():
        run(["scripts/10_yolo_obb.py", "predict", "--split", "test"])
        out.mkdir(parents=True, exist_ok=True)
        for f in glob.glob(str(ROOT / "data/processed/detections_*_test.csv")):
            shutil.copy(f, out)
    run(["scripts/10_yolo_obb.py", "evalgeo", "--split", "test"])


def step_s2(drive: Path, n: int, dry: bool) -> None:
    say("4/6 Sentinel-2 time series")
    d = ROOT / "data/interim/s2_timeseries"
    done = drive / "s2_timeseries" / "_done.txt"
    have = len(list(d.glob("*.npz"))) if d.exists() else 0
    if done.exists() and done.read_text().strip() == str(n):
        print(f"already done ({have} kilns) - skip")
        return
    print(f"{have} kilns already fetched; target sample {n}")
    if dry:
        return
    run(["scripts/05_fetch_sentinel2_timeseries.py", "--kilns", "data/interim/skdb_kilns_unique.csv",
         "--sample", str(n), "--workers", "8"])
    done.write_text(str(n))


def step_classifier(drive: Path, dry: bool) -> bool:
    say("5/6 multi-modal classifier")
    res = ROOT / "data/processed/classifier/results"
    out = drive / "outputs"
    if (res / "full_xattn.json").exists() and (out / "predictions.csv").exists():
        print("already finished - skip")
        return True
    if not has_gpu():
        print("The classifier needs a GPU. Your other results are saved. When Colab offers a T4 again "
              "(usually within a day), switch the runtime to T4 GPU and re-run this same command.")
        return False
    if dry:
        print("would run 11, 12 --smoke, 12 --resume")
        return True
    if not (ROOT / "data/processed/classifier/chips.npz").exists() or \
            not (drive / "classifier" / "_samples_done.txt").exists():
        run(["scripts/11_build_classifier_samples.py"])
        (drive / "classifier" / "_samples_done.txt").write_text("ok")
    if not (drive / "classifier" / "_smoke_ok.txt").exists():
        run(["scripts/12_train_classifier.py", "--smoke"])
        (drive / "classifier" / "_smoke_ok.txt").write_text("ok")
    run(["scripts/12_train_classifier.py", "--resume"])
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "data/processed/predictions.csv", out / "predictions.csv")
    return True


def step_package(drive: Path, dry: bool) -> None:
    say("6/6 package results for the laptop")
    if dry:
        return
    files = (["data/processed/kiln_db.csv"] + glob.glob("data/interim/*.csv", root_dir=ROOT)
             + glob.glob("data/reports/*", root_dir=ROOT)
             + glob.glob("data/processed/classifier/results/*.json", root_dir=ROOT)
             + ["runs/obb/kiln/weights/best.pt", "runs/obb/kiln/results.csv"]
             + glob.glob("runs/obb/kiln/*.png", root_dir=ROOT))
    extra = {f"data/processed/{Path(f).name}": f for f in glob.glob(str(drive / "outputs" / "*.csv"))}
    z = drive / "geomkin_results.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            if (ROOT / f).is_file():
                zf.write(ROOT / f, f)
        for arc, src in extra.items():
            zf.write(src, arc)
    print(f"saved {z} ({z.stat().st_size / 1e6:.1f} MB) - download it and unzip into your laptop's geomkin folder")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--drive", required=True)
    ap.add_argument("--s2-sample", type=int, default=3000)
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--dry-run", action="store_true", help="only show what would run")
    a = ap.parse_args()
    drive = Path(a.drive)
    if not drive.exists():
        sys.exit(f"{drive} not found - mount Google Drive first")
    os.chdir(ROOT)
    for local, remote in {"runs": "runs", "data/processed/classifier": "classifier",
                          "data/interim/s2_timeseries": "s2_timeseries", "data/reports": "reports"}.items():
        link(ROOT / local, drive / remote)
    # bring back small outputs from earlier sessions
    for f in glob.glob(str(drive / "outputs" / "*.csv")):
        if not (ROOT / "data/processed" / Path(f).name).exists():
            (ROOT / "data/processed").mkdir(parents=True, exist_ok=True)
            shutil.copy(f, ROOT / "data/processed")
    junk = drive / "runs" / "obb" / "train"
    if (junk / "args.yaml").exists() and "dota8" in (junk / "args.yaml").read_text():
        shutil.rmtree(junk)
        print("removed the accidental demo run runs/obb/train (your model is runs/obb/kiln)")
    print("GPU:", "yes" if has_gpu() else "NO (CPU runtime)")

    step_data(drive, a.dry_run)
    if not data_ready() and not a.dry_run:
        sys.exit("data step did not complete")
    trained = step_yolo_train(a, a.dry_run)
    if trained:
        step_yolo_eval(drive, a.dry_run)
    step_s2(drive, a.s2_sample, a.dry_run)
    clf = step_classifier(drive, a.dry_run)
    step_package(drive, a.dry_run)
    say("STATUS")
    print("YOLO training :", yolo_state())
    print("YOLO test eval:", "done" if (drive / "outputs/detections_kilns_test.csv").exists() else "pending")
    print("Classifier    :", "done" if clf and (drive / "outputs/predictions.csv").exists() else "pending (needs GPU)")
    print("Re-run this same command any time; finished steps are skipped.")


if __name__ == "__main__":
    main()
