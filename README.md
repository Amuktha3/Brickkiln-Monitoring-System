# GeoM-KIN — Geo-Temporal Multi-Modal Kiln Intelligence Network

Brick-kiln detection, technology classification with uncertainty, GIS environmental risk assessment and
individual kiln inspection prioritisation for India. Everything except the dashboard frontend is here; the
frontend reads the files in `data/processed/` (see *Outputs for the dashboard*).

## Pipeline

| # | Script | What it does | Needs |
|---|--------|--------------|-------|
| 01 | `01_download_sentinelkilndb.py` | Hugging Face API → YOLO-OBB dataset + tile/box tables | — |
| 02 | `02_download_apad.py` | APAD inventory via AWS S3 + GitHub API | — |
| 03 | `03_download_worldpop.py` | WorldPop REST API → India 100 m population | — |
| 04 | `04_download_cpcb.py` | CPCB via data.gov.in API (snapshot) / OpenAQ (history) | API keys in `.env` |
| 05 | `05_fetch_sentinel2_timeseries.py` | Sentinel-2 L2A monthly patches per kiln (Planetary Computer STAC) | — |
| 06 | `06_audit_datasets.py` | audit + join checks → `reports/audit.md` | 01–04 |
| 07 | `07_calibrate_tile_geometry.py` | measures SKDB pixel geometry from cross-tile duplicates | 01 |
| 08 | `08_build_kiln_db.py` | unique kilns + one-to-one SKDB↔APAD matching → `kiln_db.csv` | 02, 07 |
| 09 | `09_spatial_split.py` | leakage-free spatially blocked train/val/test | 08 |
| 10 | `10_yolo_obb.py` | YOLO11-OBB train / val / predict / kiln-level geo evaluation | 09, GPU |
| 11 | `11_build_classifier_samples.py` | kiln chips, S2 sequences, kNN graph | 09 (05 optional) |
| 12 | `12_train_classifier.py` | CNN + Temporal Transformer + GAT + cross-attention, MC dropout, calibration, abstention, OOD, 5-way ablation | 11, GPU |
| 13 | `13_risk_assessment.py` | emissions, population exposure, density, clusters, Gi* hotspots (FDR), CPCB context | 08 (12 optional) |
| 14 | `14_monte_carlo_priority.py` | Monte Carlo risk propagation, ranking stability, inspection categories + reasons | 13 |
| 15 | `15_export_frontend.py` | compact JSON for the web app → `frontend_data/` | 14 |

Settings for 13–14 live in `config/risk.yaml` (weights, radii, emission-factor uncertainty, policy thresholds).

## Setup

```bash
python -m venv .venv && .venv\Scripts\activate        # Windows  (Linux/Mac: source .venv/bin/activate)
pip install -r requirements.txt
# PyTorch: pick the command for your GPU at https://pytorch.org/get-started/locally/  e.g.
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu121
pip install ultralytics
pytest tests                                            # 14 quick checks of the core maths
```

## Run order (after the downloads 01–05)

```bash
python scripts/07_calibrate_tile_geometry.py --apply
python scripts/08_build_kiln_db.py
python scripts/09_spatial_split.py

python scripts/10_yolo_obb.py smoke                      # 1 epoch on 64 tiles: checks the setup
python scripts/10_yolo_obb.py train                      # GPU: ~1-3 h for yolo11s at 256 px
python scripts/10_yolo_obb.py val --split test
python scripts/10_yolo_obb.py predict --split test
python scripts/10_yolo_obb.py evalgeo --split test

# optional but needed for the temporal branch (start with a few thousand kilns)
python scripts/05_fetch_sentinel2_timeseries.py --kilns data/interim/skdb_kilns_unique.csv --sample 3000
python scripts/11_build_classifier_samples.py
python scripts/12_train_classifier.py --smoke            # runs every stage on tiny synthetic data first
python scripts/12_train_classifier.py                    # full ablation + deployed predictions

python scripts/13_risk_assessment.py
python scripts/14_monte_carlo_priority.py
```
`run_pipeline.bat` runs 07 → 14 in order on Windows.

**No GPU, no Colab?** `python scripts\local_pipeline.py` runs everything from training onward on the CPU
(label check → YOLO → evaluation → Sentinel-2 → classifier → risk → export), skips finished steps and resumes
after interruptions. If you already have a trained `best.pt`, put it in `runs\obb\kiln\weights\` and YOLO
training is skipped.

**GPU elsewhere?** Stages 10 and 12 run on CPU but slowly. Google Colab (free T4) works: copy the project there,
re-run 09 on Colab (the split files hold absolute paths), train, then copy `runs/` and
`data/processed/predictions.csv` back.

## Web app (built in, no Lovable needed)

`frontend/app/` is a complete four-page web app (no build step, no external libraries): Kiln Intelligence,
Live Environmental Map, Scenario Simulator (with a 5-step guided demo), Inspection Command Centre.
After `15_export_frontend.py`, double-click **`run_app.bat`**: it copies the data and opens the app at
http://localhost:8000 with a satellite basemap. Hosted copies fall back to vector state outlines.

## Web app (Lovable, optional alternative)

`frontend/LOVABLE_PROMPTS.md` builds the four-page app (Kiln Intelligence, Live Environmental Map, Scenario
Simulator, Inspection Command Centre) in 6 prompts. Run `15_export_frontend.py` and put `frontend_data/*` in the
web project's `public/data/`. The simulator re-implements the deterministic risk score in TypeScript and checks
itself against the exported `Rbase` values.

## Outputs for the dashboard (`data/processed/`)

| File | Use |
|------|-----|
| `kiln_intelligence.geojson` / `.csv` | one point per kiln: location, state, predicted technology + probabilities, abstain/OOD flags, expected emissions, population 1/2/5 km, nearby kilns, cluster, CPCB context, risk mean/interval, P(top), risk & uncertainty level, priority category/score/rank, plain-language reasons |
| `inspection_ranking.csv` | the ranked inspection table |
| `hotspot_grid.geojson` | ~11 km cells with kiln count, emissions, population, exposure-weighted emissions, Gi* z, FDR-significant flag |
| `clusters.csv` | kiln clusters with size, emissions, high-priority counts |
| `cpcb_stations.geojson` | monitoring stations with latest PM2.5 (separate layer, never attached to kilns) |
| `detections_kilns_<split>.csv` | YOLO detections merged across tiles, with lat/lon |

Reports (`data/reports/`): `audit.md`, `tile_geometry.md`, `matching.md`, `spatial_split.md`,
`detection_test.json`, `ablation.md`, `monte_carlo.json`, `priority_summary.md`.

## Key data findings (from the audit)

1. **Tile geometry.** SentinelKilnDB tiles use fixed-degree pixels (~9.05e-5°): ~10.07 m north-south and
   ~10.07·cos(lat) m east-west. Fitted on 58,529 cross-tile duplicate pairs; it cuts the duplicate
   distance from 38 m to 7 m and gives 60,265 unique kilns (published 62,671).
2. **Leakage.** 14,553 kilns appear in more than one of the official splits → spatially blocked split (09).
3. **APAD emissions are per technology, not per kiln** (two values per pollutant). E_k therefore depends on
   the technology class, and the classifier's probabilities carry into the emissions estimate.
4. **APAD has no CFCBK class.** Its FCBK includes CFCBK; the CFCBK emission factor is an assumption
   (FCBK value, flagged, wider uncertainty) unless you set a literature value in `config/risk.yaml`.
5. **SKDB↔APAD:** 84% of APAD kilns have a SKDB kiln within 50 m. Type agreement is 86%. FCBK→Zigzag
   disagreements (1,673) outnumber the reverse (591), which fits FCBK-to-zigzag conversions. The
   time series can test this.

## Scope and limits

The system ranks kilns for *further investigation*. It does not establish that a kiln violates regulations
or caused a measured pollution level. CPCB data is ambient context only. Population is an exposure
indicator, not dose. Model uncertainty is kept separate from environmental risk.

## Licences

SentinelKilnDB CC BY-NC 4.0 (non-commercial; cite Mondal et al., NeurIPS 2025 D&B) · APAD CC BY 4.0
(Scientific Data 2025, doi:10.1038/s41597-025-05148-9) · WorldPop CC BY 4.0 · CPCB/data.gov.in GODL-India ·
geoBoundaries CC BY 4.0 · Sentinel-2 Copernicus open licence.

## Running the web app (live mode)

```
run_app.bat                 # = python scripts\live_server.py  -> http://localhost:8000
```

The live server serves the app and fetches the latest CPCB hourly snapshot from data.gov.in on start, every
15 minutes (`--every N`) and whenever you press **Refresh live data**. Each fetch is appended to
`data/interim/cpcb_long.csv`, so station history grows over time. The app polls `/api/status` every minute and,
when new readings arrive, redraws stations and recomputes every kiln's nearest-station PM2.5. Kiln locations,
emissions and priorities are model outputs: they change only when you re-run scripts 13-15.
The header badge reads LIVE (green), LIVE with an error (amber, e.g. missing API key) or STATIC SNAPSHOT
(the app was opened without the live server).

## Checking emissions and population

`python scripts\17_check_emissions_population.py` writes `data/reports/emissions_population_check.md`:
APAD emission factors per technology and fuel, how our per-kiln E compares with APAD's own record, and
population sanity checks (zeros, 1 <= 2 <= 5 km, agreement with APAD's pop1km).

## 05 Live Monitoring (simulated emission stream)

The **Live Monitoring** tab runs a synthetic real-time emission stream for every kiln (`frontend/app/livesim.js`),
clearly tagged SIMULATED. Each kiln's expected rate is its own annual estimate E ÷ (180 firing days × 24 h);
the live rate adds a daily cycle, correlated noise, the brick season (fires Nov–Jun), random maintenance stops and
combustion episodes (black smoke, 1.6–6× for 30–240 min; more frequent for FCBK than zigzag or CFCBK).
Over a long run the simulated total matches the annual estimates within a few percent.

Monitoring urgency (0–100) = 45 × live excess (1-h mean ÷ expected) + 10 × persistence + 20 × baseline risk
+ 15 × population within 2 km (percentile) + 10 × nearest-station PM2.5. Levels: Immediate ≥ 70, High ≥ 50,
Elevated ≥ 30, Normal; idle kilns stay Normal. The page shows a live map coloured by urgency, totals, a live
emission chart, the most urgent kilns and an alert feed. Every kiln panel gains a live section with its rate,
urgency breakdown and recent history. "Inject episode" starts an episode at the open kiln for demos.
Replace `LiveSim.step` with real stack-monitoring (CEMS) data when it becomes available.

Population and emissions are shown only where kilns are: per kiln, and as 2 km impact zones on the map
(zoom in). The ~11 km grid is off by default and only contains cells that have kilns.
