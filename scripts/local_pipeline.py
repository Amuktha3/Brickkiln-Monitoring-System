"""One-command, restart-safe CPU pipeline for GeoM-KIN on your own laptop (no Colab, no NVIDIA GPU needed).

    python scripts\\local_pipeline.py              # run / continue everything from the training part onward
    python scripts\\local_pipeline.py --dry-run    # show what would run

Re-run the same command after closing the window, a crash or a restart: finished steps are skipped,
interrupted YOLO training resumes, finished classifier experiments are reused.

  0. label check   16_check_labels - STOPS before any training if the conversion looks broken
  1. split         09 (only if missing)
  2. YOLO train    skipped if runs/obb/kiln/weights/best.pt exists (e.g. copied from Google Drive);
                   otherwise a CPU profile: yolo11n-obb, 160 px, half the tiles per epoch, 15 epochs
  3. YOLO eval     test-set mAP + kiln-level geo metrics + predicted kiln locations
  4. Sentinel-2    time series for --s2-sample kilns (0 = skip the temporal branch)
  5. classifier    11 + 12 --resume with a CPU profile (fewer epochs and MC passes)
  6. risk          13, 14, 15  -> data for the web app in frontend_data/
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def say(m):
    print(f"\n=== {m}", flush=True)


def run(args, dry):
    print("$ python", " ".join(args), flush=True)
    if dry:
        return
    r = subprocess.run([PY, *args], cwd=ROOT)
    if r.returncode != 0:
        sys.exit(f"\nSTEP FAILED: python {' '.join(args)}\nFix the error above and re-run "
                 "python scripts\\local_pipeline.py - finished steps will be skipped.")


def yolo_state():
    w = ROOT / "runs/obb/kiln/weights"
    if not (w / "last.pt").exists():
        return "finished" if (w / "best.pt").exists() else "missing"
    try:
        import torch

        ck = torch.load(w / "last.pt", map_location="cpu", weights_only=False)
        return "finished" if ck.get("optimizer") is None or ck.get("epoch", -1) == -1 else "interrupted"
    except Exception:
        return "finished" if (w / "best.pt").exists() else "missing"


def model_imgsz(default: int) -> int:
    """Image size the trained model used - read from best.pt itself, so evaluation matches training."""
    best = ROOT / "runs/obb/kiln/weights/best.pt"
    try:
        import torch

        return int(torch.load(best, map_location="cpu", weights_only=False)["train_args"]["imgsz"])
    except Exception:
        args = ROOT / "runs/obb/kiln/args.yaml"
        if args.exists():
            for line in args.read_text().splitlines():
                if line.startswith("imgsz:"):
                    return int(line.split(":")[1])
        return default


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--yolo-epochs", type=int, default=15)
    ap.add_argument("--yolo-imgsz", type=int, default=160)
    ap.add_argument("--yolo-fraction", type=float, default=0.5)
    ap.add_argument("--yolo-model", default="yolo11n-obb.pt")
    ap.add_argument("--s2-sample", type=int, default=1000, help="kilns with Sentinel-2 series (0 = skip)")
    ap.add_argument("--skip-label-check", action="store_true", help="train even if the label check fails")
    a = ap.parse_args()
    dry = a.dry_run
    os.chdir(ROOT)
    try:
        import torch

        torch_ok = True
        print(f"PyTorch {torch.__version__}, CPU threads {torch.get_num_threads()}")
    except ImportError:
        torch_ok = False
        print("PyTorch is not installed. Run:\n  pip install torch torchvision --index-url "
              "https://download.pytorch.org/whl/cpu\n  pip install ultralytics")
        if not dry:
            sys.exit(1)

    say("0/6 label check")
    lj = ROOT / "data/reports/label_check.json"
    if not lj.exists():
        run(["scripts/16_check_labels.py"], dry)
    if lj.exists():
        v = json.loads(lj.read_text())
        print(f"boxes {v['boxes']:,}, conversion problems {v['problems']:,} ({v['problem_share']:.2%})")
        if not v["conversion_ok"] and not a.skip_label_check:
            sys.exit("Label conversion problems found - NOT training on broken labels. Send "
                     "data/reports/label_check.md and label_check.png to Claude.")

    say("1/6 spatial split")
    if (ROOT / "data/processed/splits/test.txt").exists():
        print("present - skip")
    else:
        run(["scripts/09_spatial_split.py"], dry)

    say("2/6 YOLO training")
    st = yolo_state() if torch_ok else "missing"
    if st == "finished":
        print("model present (runs/obb/kiln/weights/best.pt) - skip training")
    elif st == "interrupted":
        run(["scripts/10_yolo_obb.py", "train", "--resume"], dry)
    else:
        print(f"CPU training: {a.yolo_model}, {a.yolo_imgsz}px, {a.yolo_fraction:.0%} of tiles/epoch, "
              f"{a.yolo_epochs} epochs. Watch the time of epoch 1 - that times {a.yolo_epochs} is the total. "
              "You can close the window any time; re-running continues from the last finished epoch.")
        run(["scripts/10_yolo_obb.py", "train", "--model", a.yolo_model, "--epochs", str(a.yolo_epochs),
             "--patience", "5", "--imgsz", str(a.yolo_imgsz), "--batch", "32", "--workers", "0",
             "--device", "cpu", "--fraction", str(a.yolo_fraction)], dry)

    say("3/6 YOLO test evaluation")
    rep = ROOT / "data/reports/detection_test.json"
    txt = rep.read_text() if rep.exists() else ""
    imgsz = model_imgsz(a.yolo_imgsz)
    print(f"evaluating at {imgsz}px (the size the model was trained at)")
    if "box_metrics" not in txt:
        run(["scripts/10_yolo_obb.py", "val", "--split", "test", "--batch", "32", "--device", "cpu",
             "--imgsz", str(imgsz)], dry)
    if not (ROOT / "data/processed/detections_kilns_test.csv").exists():
        run(["scripts/10_yolo_obb.py", "predict", "--split", "test", "--device", "cpu", "--imgsz", str(imgsz)], dry)
    if "kiln_level" not in txt:
        run(["scripts/10_yolo_obb.py", "evalgeo", "--split", "test"], dry)

    say("4/6 Sentinel-2 time series")
    marker = ROOT / "data/interim/s2_timeseries/_done.txt"
    if a.s2_sample <= 0:
        print("skipped (--s2-sample 0): the temporal experiments will run without time series")
    elif marker.exists() and marker.read_text().strip() == str(a.s2_sample):
        print("done - skip")
    else:
        run(["scripts/05_fetch_sentinel2_timeseries.py", "--kilns", "data/interim/skdb_kilns_unique.csv",
             "--sample", str(a.s2_sample), "--workers", "6"], dry)
        if not dry:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(str(a.s2_sample))

    say("5/6 multi-modal classifier (CPU profile)")
    if (ROOT / "data/processed/classifier/results/full_xattn.json").exists() and \
            (ROOT / "data/processed/predictions.csv").exists():
        print("finished - skip")
    else:
        if not (ROOT / "data/processed/classifier/chips.npz").exists():
            run(["scripts/11_build_classifier_samples.py"], dry)
        if not (ROOT / "data/processed/classifier_smoke/predictions_smoke.csv").exists():
            run(["scripts/12_train_classifier.py", "--smoke", "--device", "cpu"], dry)
        run(["scripts/12_train_classifier.py", "--resume", "--device", "cpu", "--folds", "2",
             "--cnn-epochs", "9", "--fusion-epochs", "10", "--patience", "3", "--mc", "10", "--batch", "512"], dry)

    say("6/6 risk, Monte Carlo, web-app export")
    for s in ("13_risk_assessment.py", "14_monte_carlo_priority.py", "15_export_frontend.py"):
        run([f"scripts/{s}"], dry)
    say("ALL DONE - copy frontend_data\\* into the web app's public\\data\\ folder")


if __name__ == "__main__":
    main()
