@echo off
REM GeoM-KIN stages 07-14 (run the downloads 01-05 first). Stops at the first error.
cd /d "%~dp0"
for %%S in (
  "07_calibrate_tile_geometry.py --apply"
  "08_build_kiln_db.py"
  "09_spatial_split.py"
  "10_yolo_obb.py train"
  "10_yolo_obb.py val --split test"
  "10_yolo_obb.py predict --split test"
  "10_yolo_obb.py evalgeo --split test"
  "11_build_classifier_samples.py"
  "12_train_classifier.py"
  "13_risk_assessment.py"
  "14_monte_carlo_priority.py"
  "15_export_frontend.py"
) do (
  echo.
  echo ===== %%~S =====
  python scripts\%%~S || (echo FAILED: %%~S & exit /b 1)
)
echo.
echo All stages finished. Dashboard files are in data\processed\
