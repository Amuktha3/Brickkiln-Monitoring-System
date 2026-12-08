# GeoM-KIN web app: Lovable build guide

Paste the prompts **one at a time, in order**. Wait for each to finish, check the preview, then send the next.
Lovable works much better in steps than with one giant prompt.

## Before you start: get the data into the project

1. Run the pipeline and the export:
   `python scripts\14_monte_carlo_priority.py` then `python scripts\15_export_frontend.py`
   This writes `frontend_data\` with `kilns.json`, `hotspots.json`, `clusters.json`, `stations.json`, `meta.json`.
2. In Lovable, create a new project and send **Prompt 1**.
3. Connect the project to GitHub (Lovable → GitHub icon → Connect → create repository).
4. Clone the repo, copy the data into `public/data/`, push:
   ```
   git clone https://github.com/<you>/<repo>.git
   cd <repo>
   mkdir public\data
   copy C:\Users\HP\Downloads\geomkin_phase1\geomkin\frontend_data\* public\data\
   git add public/data && git commit -m "GeoM-KIN data" && git push
   ```
   Lovable syncs from GitHub automatically. Repeat step 4 whenever you re-run the pipeline.

---

## Prompt 1: foundation, data layer, layout

```
Build "GeoM-KIN", a geospatial environmental monitoring web app for brick kilns in India. React + TypeScript + Vite + Tailwind + shadcn/ui. No backend: all data is static JSON in /public/data/, loaded with fetch at startup.

DESIGN: a dark "monitoring control room" look. Near-black slate background (#0b1220), panels #111a2e with 1px #1e2a44 borders, cyan accent #22d3ee, Inter for text, JetBrains Mono for all numbers. Dense but readable. Top bar: "GeoM-KIN | Live Monitor" on the left, a mode pill in the centre (MONITORING / SIMULATION), and on the right "Data as of <meta.generatedAt>" and "CPCB latest reading <meta.dataTimestamps.cpcbLatestReading>". Left sidebar navigation with 4 pages:
  01 Kiln Intelligence (/intelligence)
  02 Live Environmental Map (/map)  <- default route
  03 Scenario Simulator (/simulator)
  04 Inspection Command Centre (/command)

DATA FILES (create TypeScript types and a single DataProvider context that loads them once, with a loading screen showing progress):
1) /data/kilns.json is COLUMNAR: an object of equal-length arrays, one array per field. Convert it once into an array of Kiln objects. Fields (null = unknown):
   id, lat, lon, state, source ("SKDB" | "SKDB+APAD" | "APAD"), match (APAD match status), label (dataset label), labelSrc,
   apadType, typeAgree ("agree" | "compatible" | "disagree" | null),
   pCFCBK, pFCBK, pZigzag (technology probabilities, sum to 1), probSrc ("model" | "label_skdb" | "label_apad"),
   pred (most likely technology), abstain (bool), ood (bool), unc ("high" | "low"), U (0-1 uncertainty),
   E (expected PM2.5 emissions, tonnes/year), pop1, pop2, pop5 (population within 1/2/5 km), D (other kilns within 2 km),
   nearestKilnM, cluster (-1 = none), clusterSize, hotspot (bool, inside a statistically significant hotspot cell),
   stn, stnKm, stnPm25 (nearest CPCB station, distance, latest PM2.5 - OBSERVED, context only),
   schools1km, hosp1km, Rbase, Rmean, Rlo, Rhi (risk score 0-1: deterministic, Monte Carlo mean, 5th and 95th percentile),
   Ptop (probability of being in the top 10% risk), risk ("high" | "moderate" | "low"),
   cat (integer index into meta.categories), score (priority score), rank (1 = inspect first), why (reasons text, "; "-separated).
2) /data/hotspots.json: GeoJSON grid polygons with properties nKilns, E, burden, population, z, q, hotspot (bool).
3) /data/clusters.json: array of {cluster_id, n_kilns, lat, lon, state, E_total, max_pop_2km, share_CFCBK, share_FCBK, share_Zigzag, R_mean, high_or_critical, verification_needed}.
4) /data/stations.json: array of {station, city, state, lat, lon, readings: {"PM2.5", "PM10", "NO2", "SO2", "CO", "OZONE", "NH3"}, updated}.
5) /data/meta.json: counts, categories (6 names, index = kiln.cat), emissionFactors {ef: {CFCBK, FCBK, Zigzag}, notes, cv}, weights {emissions, exposure, density}, policy, topFraction, exposureRadiusKm, densityRadiusKm, monteCarlo (stability stats), models (classifier/detection metrics or null), provenance (4 definitions), disclaimer, licences, dataTimestamps.

CATEGORY COLOURS (use everywhere, with a legend): 0 Critical verification #ef4444, 1 High priority inspection #f97316, 2 Verification required #eab308, 3 Moderate priority #38bdf8, 4 Routine monitoring (verify class) #a78bfa, 5 Routine monitoring #64748b.
TECHNOLOGY COLOURS: CFCBK #f472b6, FCBK #fb923c, Zigzag #34d399.

PROVENANCE BADGES - a core rule of this app. Make a <Provenance kind="observed|inventory|model|scenario"/> badge component and put it next to EVERY displayed number or chart:
  observed (green "OBSERVED") = CPCB measurements
  inventory (blue "INVENTORY") = APAD estimates
  model (violet "MODEL") = GeoM-KIN outputs: technology probabilities, E, risk, priority
  scenario (amber, striped "SCENARIO") = simulator outputs
Hovering a badge shows the matching meta.provenance text. Simulated values must never look like measurements.

Footer on every page: meta.disclaimer and meta.licences in small muted text.

For now build the layout, the navigation, the data loading and a placeholder for each page that shows the counts from meta.counts.
```

## Prompt 2: Live Environmental Map

```
Build page 02 "Live Environmental Map" (/map).

MAP: react-leaflet, full height, preferCanvas: true. Basemap switcher: "Satellite" (Esri World Imagery: https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}, attribution "Tiles © Esri") and "Dark" (CARTO dark_all). Start centred on India's Indo-Gangetic Plain [26.5, 82] at zoom 6.

PERFORMANCE: there are about 45,000 kilns. Draw them as L.circleMarker on the canvas renderer. Below zoom 9, cluster them with the "supercluster" library and show count bubbles; at zoom 9 and above, draw individual markers (radius 4, stroke 1). Only render what is inside the current map bounds.

LAYER PANEL (top-right, collapsible):
  - Kilns, coloured by [Priority category | Technology (pred) | Uncertainty (unc) | Population within 2 km (sequential scale) | Expected emissions E]
  - Hotspot grid (hotspots.json): fill cells with q < 0.05 (hotspot=true) red at 35% opacity, other cells as faint outlines only. Tooltip: kilns, emissions, population, z, q. Badge: MODEL.
  - CPCB stations (stations.json): square markers coloured by PM2.5 using India's AQI PM2.5 bands (0-30 good, 31-60 satisfactory, 61-90 moderate, 91-120 poor, 121-250 very poor, >250 severe). Popup lists all readings plus the "updated" time. Badge: OBSERVED. This is a SEPARATE layer and is never shown as a property of a kiln.
  - Clusters (clusters.json): circles at the cluster centre, sized by n_kilns.
FILTERS (left floating panel): state (multi-select), technology, priority category, uncertainty, "only hotspot kilns". Show "N kilns shown".

KILN DETAIL DRAWER (opens on marker click; a reusable component - other pages use it too):
  Header: kiln id, state, priority category chip, rank "#rank of N".
  Technology: a horizontal stacked bar of pCFCBK/pFCBK/pZigzag (MODEL), plus "Most likely: pred (xx%)". If probSrc is not "model", say "from dataset label" instead. Show warning chips for abstain ("Model abstained"), ood ("Unusual image"), typeAgree=="disagree" ("Inventory says <apadType>: possible technology change").
  Emissions: E t/yr PM2.5 (MODEL, computed from technology x APAD emission factors - INVENTORY). Add a footnote when the CFCBK emission factor note contains "ASSUMPTION".
  Exposure: pop1/pop2/pop5, schools1km/hosp1km when present (INVENTORY), D kilns within 2 km, cluster size.
  Risk: Rmean with a 5-95% interval bar (Rlo-Rhi), Ptop as "in the top 10% in xx% of simulations" (MODEL).
  Ambient context: nearest CPCB station name, distance, latest PM2.5 (OBSERVED) with the note "Ambient reading - cannot be attributed to this kiln".
  "Why this priority": render `why` split on "; " as a bullet list.
  Recommended action, by category: 0 "Field verification of technology + environmental inspection", 1 "Schedule environmental inspection", 2 "Verify technology (imagery review or field visit)", 3 "Include in next inspection cycle", 4 "Remote imagery check of technology", 5 "Routine monitoring".
  Buttons: "Zoom to kiln", "Open in Command Centre", "Copy coordinates".

LIVE DATA: a "Refresh live data" button (and auto-refresh every 10 minutes) that re-fetches stations.json and meta.json with cache-busting, then shows "CPCB snapshot updated <time>". Label it honestly: "Latest available snapshot - not a continuous sensor feed".
```

## Prompt 3: the scenario engine

```
Create src/sim/engine.ts, a pure TypeScript scenario engine (no React), plus unit tests (vitest). It must reproduce the Python pipeline's deterministic risk score exactly.

Inputs: the Kiln[] array, meta.emissionFactors.ef, meta.weights, meta.topFraction (0.10).

Percentile rank (must match Python): for an array x of length N, replace null/NaN with -Infinity, sort a copy ascending, and for each value v set rank(v) = (number of elements <= v) / N. Ties get the same (highest) rank. Use binary search; sort once per indicator.

Baseline:
  E_k = pCFCBK*ef.CFCBK + pFCBK*ef.FCBK + pZigzag*ef.Zigzag
  P_k = pop2 (null -> 0)
  D_k = D
  w = weights normalised to sum to 1
  R_k = w.emissions*rank(E) + w.exposure*rank(P) + w.density*rank(D)
SELF-TEST: with no scenario changes, max |R_k - kiln.Rbase| must be < 0.002. Show the result in the simulator footer as "Engine check: passed / failed (max error x)".

Scenario parameters (all optional, applied only to kilns inside the selected REGION; the region is "all", a list of states, a cluster id, or a lat/lon rectangle or circle drawn on the map):
  conversionShare s in [0,1]  - Zigzag conversion: pZigzag' = pZigzag + s*pFCBK, pFCBK' = (1-s)*pFCBK (CFCBK unchanged)
  activityFactor a in [0,3]   - kiln activity multiplier: E' = E * a
  emissionFactorScale f       - global scaling of all emission factors (affects absolute tonnes only, not ranks)
  populationFactor g          - P' = P * g (population growth / exposure assumption)
  weights override            - three sliders, normalised
  removeKilns: string[]       - kilns closed in the scenario (excluded from ranks; D recomputed)

When kilns are removed, recompute D_k = number of remaining kilns within meta.densityRadiusKm km (haversine; use a simple grid spatial index).

Scenario classification (deterministic - label it SCENARIO, never mix it up with the Monte Carlo baseline):
  riskLevel = "high" if the kiln is in the top topFraction by R', "moderate" if in the top 30%, else "low"
  category from (riskLevel, kiln.unc): (high,high)=0, (high,low)=1, (moderate,high)=2, (moderate,low)=3, (low,high)=4, (low,low)=5
  priority order: category ascending, then R' descending

Output per kiln: E', R', rank', riskLevel', category', deltaR = R' - R(baseline engine), deltaRank. Totals: total E (t/yr) baseline vs scenario, counts per category, number of kilns whose category changed, and the population living within 2 km of high-risk kilns (sum of P over high-risk kilns - an upper bound, because circles overlap; say so in the UI).

Run the engine in a Web Worker, debounced 250 ms after any control change. It must finish in under 1 s for 45,000 kilns.
```

## Prompt 4: Scenario Simulator page

```
Build page 03 "Scenario Simulator" (/simulator) using src/sim/engine.ts. Switching to this page sets the top-bar mode pill to SIMULATION (amber).

LAYOUT: left control panel (360 px), centre map (same map component and kiln drawer as /map), right results panel (380 px).

CONTROL PANEL "Simulation Control Panel":
  Scenario preset (radio):
    - Baseline: current estimated conditions (all parameters neutral)
    - Increased kiln activity (activityFactor 1.5 in the region)
    - Zigzag conversion programme (conversionShare 0.5 for FCBK kilns in the region)
    - Kiln closures (click kilns on the map to toggle them closed)
    - Custom
  Region selector: All India | States (multi-select) | Cluster (pick on the map) | Draw rectangle | Draw circle (use leaflet-draw or a simple custom drag tool). Highlight the region on the map.
  Sliders (show values in mono font): Zigzag conversion share 0-100%, Kiln activity 0-300%, Population exposure factor 50-200%, Emission factor scale 50-200%.
  Weights: three linked sliders for Emissions / Exposure / Density (always sum to 100%), with "Reset to baseline (40/40/20)".
  A "Scenario summary" card: preset name and every non-default parameter in plain words.
  Buttons: Run, Reset, Save scenario (localStorage), Load scenario, Export scenario CSV (kiln id, baseline category, scenario category, R, R', deltaRank).

MAP: kilns coloured by scenario category. Toggle "Show change" to colour by deltaR on a diverging scale (blue = risk decreased, red = risk increased) and draw a ring around kilns whose category changed. A striped amber banner across the top of the map: "SCENARIO - hypothetical assumptions, not a forecast or measurement".

RESULTS PANEL (every value with a SCENARIO badge):
  KPI cards: Kilns in scope | High priority (baseline -> scenario, with delta arrow) | Total expected PM2.5 t/yr (baseline -> scenario, %) | Kilns changing category | Population near high-risk kilns (with the overlap caveat).
  Plotly grouped bar chart: kilns per category, baseline vs scenario.
  "Biggest movers" table: the 10 kilns whose risk rose most and the 10 whose risk fell most; clicking a row flies the map to the kiln and opens its drawer.
  Engine self-test status in the footer.

Add a "Guided demo" button that walks through 5 steps with tooltips: (1) show actual kilns on the satellite map, (2) open the highest-priority kiln, (3) turn on hotspots and population, (4) apply a 50% Zigzag conversion in the top hotspot cluster, (5) show the ranking change and open the new #1 kiln. This is for the live presentation.
```

## Prompt 5: Inspection Command Centre

```
Build page 04 "Inspection Command Centre" (/command).

Split view: left 55% is a ranked inspection table, right 45% is a map plus the kiln drawer.

TABLE (TanStack Table, virtualised for 45,000 rows): columns Rank, Kiln ID, State, Category (colour chip), Technology (pred + %), Ptop, Rmean (with small interval bar Rlo-Rhi), E t/yr, Pop 2 km, Kilns 2 km, Uncertainty, Flags (abstain / ood / disagree icons), Top reason (first item of `why`). Sortable; default sort by rank.
Filters above the table: search by id, state, category (multi), technology, uncertainty, "hotspot only", "needs verification only" (categories 0, 2, 4). Show "N of 45,000".
Selecting a row: the map flies to the kiln (zoom 14, satellite), highlights it, and opens the drawer. ?kiln=<id> in the URL selects a kiln, so drawer buttons on other pages can link here.

INSPECTION PLAN builder: checkboxes on rows plus "Add top N" (N input). The plan panel lists the selected kilns in order, totals (kilns, combined E, population within 2 km), and exports:
  - CSV (id, lat, lon, state, category, reasons, recommended action)
  - a printable "field sheet" view: one card per kiln with coordinates, a Google Maps link (https://www.google.com/maps?q=lat,lon), technology, reasons and recommended action
State-level summary: a small bar chart of high/critical kilns per state; clicking a bar filters the table.
Note above the table: "Ranking = Monte Carlo baseline (1,000 simulations). For what-if rankings use the Scenario Simulator."
```

## Prompt 6: Kiln Intelligence page

```
Build page 01 "Kiln Intelligence" (/intelligence): what the AI found and how reliable it is.

ROW 1 KPI cards: Kilns mapped | High priority + critical | Hotspot cells (FDR 5%) | Kilns needing technology verification (unc=="high") | CPCB stations online. Use meta.counts.
ROW 2 (Plotly charts, MODEL badges):
  - Technology mix: donut of pred counts; a toggle switches to the dataset labels (label).
  - Confidence histogram: max(pCFCBK, pFCBK, pZigzag), only where probSrc=="model"; if there are none, show "Classifier not trained yet - showing dataset labels".
  - Priority categories per state: stacked bar.
  - Exposure vs risk: scatter of pop2 (log x) against Rmean, coloured by category, sampled to 5,000 points; clicking a point opens the drawer.
ROW 3 "Model performance" (only if meta.models.classifier is not null): a table with one row per experiment (cnn, cnn_frozen, cnn_temporal, cnn_gat, cnn_temporal_gat, full_xattn) and columns macro_f1, accuracy, F1 per class, ece, brier, nll, aurc, selective coverage for the test split; highlight full_xattn. If meta.models.classifier.full_xattn.mean_modality_attention_test exists, show it as a bar ("how much the fused model relied on visual / temporal / spatial evidence"). If meta.models.detection exists, show box mAP50, mAP50-95 and kiln-level precision/recall/F1.
ROW 4 "Data provenance and limits": cards for SentinelKilnDB, APAD, WorldPop, CPCB, Sentinel-2 with what each provides, its badge type and its timestamp (meta.dataTimestamps); the emission-factor table with notes (highlight the CFCBK assumption); Monte Carlo stability (meta.monteCarlo: mean Spearman, top-set overlap); and the disclaimer.
Also a searchable kiln table (id, state, technology, confidence, category) that opens the shared kiln drawer.
```

## Tips

- If Lovable struggles with 45,000 markers, send: *"Use deck.gl ScatterplotLayer on top of MapLibre for the kiln layer instead of Leaflet; keep everything else."*
- If kilns.json is too large for a fast first load, re-export with `python scripts\15_export_frontend.py --no-reasons` and ask Lovable to build the "why" text from the fields instead.
- Make all fixes as small, specific prompts ("the drawer doesn't close on Esc"), not by re-sending a whole page prompt.
