/* GeoM-KIN web app: Kiln Intelligence, Live Environmental Map, Scenario Simulator, Inspection Command Centre. */
(function () {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const CAT_COL = ["#ef4444", "#f97316", "#eab308", "#38bdf8", "#a78bfa", "#64748b"];
  const TECH = ["CFCBK", "FCBK", "Zigzag"];
  const TECH_COL = { CFCBK: "#f472b6", FCBK: "#fb923c", Zigzag: "#34d399" };
  const SEQ = ["#1e3a5f", "#1d4ed8", "#0ea5e9", "#facc15", "#f97316", "#dc2626"];
  const DIV = ["#2563eb", "#60a5fa", "#bfdbfe", "#475569", "#fecaca", "#f87171", "#dc2626"];
  const ACTION = ["Field verification of technology + environmental inspection", "Schedule environmental inspection",
    "Verify technology (imagery review or field visit)", "Include in next inspection cycle",
    "Remote imagery check of technology", "Routine monitoring"];
  const AQI = [[30, "#22c55e", "Good"], [60, "#84cc16", "Satisfactory"], [90, "#eab308", "Moderate"],
    [120, "#f97316", "Poor"], [250, "#ef4444", "Very poor"], [1e9, "#7f1d1d", "Severe"]];
  const TILES = {
    sat: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", "Tiles © Esri"],
    dark: ["https://a.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}.png", "© OpenStreetMap contributors © CARTO"],
  };

  const S = { K: [], meta: null, clusters: [], stations: [], hot: null, states: [], base: null, scen: null,
              maps: {}, sel: null, plan: [], tilesBlocked: false };
  const fmt = (v, d = 0) => (v == null || Number.isNaN(v) ? "—" : Number(v).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d }));
  const pct = (v, d = 0) => (v == null || Number.isNaN(v) ? "—" : (100 * v).toFixed(d) + "%");
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const prov = (k) => `<span class="prov ${k}" data-k="${k}">${k}</span>`;
  const store = { get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
                  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); return true; } catch { return false; } } };

  /* ------------------------------------------------------------------ loading */
  async function getJSON(name, bust) {
    const r = await fetch(`data/${name}${bust ? "?t=" + Date.now() : ""}`);
    if (!r.ok) throw new Error(`${name}: HTTP ${r.status}`);
    return r.json();
  }
  async function load() {
    const t = $("#loading-t");
    try {
      t.textContent = "Loading metadata…";
      S.meta = await getJSON("meta.json");
      t.textContent = `Loading ${fmt(S.meta.counts.kilns)} kilns…`;
      const [cols, hot, cl, st, states] = await Promise.all([
        getJSON("kilns.json"), getJSON("hotspots.json"), getJSON("clusters.json"), getJSON("stations.json"),
        getJSON("states.json").catch(() => []),
      ]);
      S.K = GeoEngine.rowsFromColumns(cols);
      S.hot = hot; S.clusters = cl; S.stations = st; S.states = states;
      t.textContent = "Computing baseline…";
      await new Promise((r) => setTimeout(r, 20));
      S.base = GeoEngine.run(S.K, S.meta, {});
      S.scen = S.base;
      init();
      $("#loading").remove();
    } catch (e) {
      t.innerHTML = `Could not load the data files (<code>${esc(e.message)}</code>).<br>Put the export from
        <code>15_export_frontend.py</code> in a <code>data/</code> folder next to index.html and open the page through a web
        server (e.g. <code>python -m http.server</code>).`;
      console.error(e);
    }
  }

  /* ------------------------------------------------------------------ shared UI */
  function provTitles() {
    $$(".prov").forEach((p) => {
      const k = p.dataset.k || [...p.classList].find((c) => c !== "prov");
      if (!p.textContent) p.textContent = k;
      p.classList.add(k);
      if (S.meta && S.meta.provenance) p.title = S.meta.provenance[k] || "";
    });
  }
  function stamps() {
    $("#stamp-data").textContent = "Data as of " + new Date(S.meta.generatedAt).toLocaleString();
    const c = S.meta.dataTimestamps && S.meta.dataTimestamps.cpcbLatestReading;
    $("#stamp-cpcb").textContent = "CPCB latest reading " + (c ? new Date(c).toLocaleString() : "—");
    $("#disclaimer").textContent = S.meta.disclaimer;
    $("#licences").textContent = " · " + S.meta.licences;
  }
  function route() {
    const v = (location.hash || "#map").slice(1);
    const view = ["intelligence", "map", "simulator", "command", "live"].includes(v) ? v : "map";
    $$(".view").forEach((s) => s.classList.toggle("on", s.id === "view-" + view));
    $$(".tabs a").forEach((a) => a.classList.toggle("on", a.dataset.view === view));
    $("#mode").textContent = view === "simulator" ? "SIMULATION" : "MONITORING";
    $("#mode").classList.toggle("mode-sim", view === "simulator");
    requestAnimationFrame(() => Object.values(S.maps).forEach((m) => m.resize()));
    if (view === "intelligence") renderIntel();
    if (view === "command") renderTable();
    if (view === "live") renderLive();
  }

  /* ------------------------------------------------------------------ colours */
  function quantileBins(vals, nb) {
    const s = vals.filter((v) => v != null && !Number.isNaN(v)).sort((a, b) => a - b);
    return Array.from({ length: nb - 1 }, (_, i) => s[Math.floor(((i + 1) / nb) * (s.length - 1))] ?? 0);
  }
  function binOf(v, edges) { let b = 0; while (b < edges.length && v > edges[b]) b++; return b; }
  function colorArray(mode, catArr) {
    const K = S.K, n = K.length, col = new Int8Array(n);
    if (mode === "cat") for (let i = 0; i < n; i++) col[i] = (catArr ? catArr[i] : K[i].cat) ?? 5;
    else if (mode === "tech") for (let i = 0; i < n; i++) col[i] = TECH.indexOf(K[i].pred);
    else if (mode === "unc") for (let i = 0; i < n; i++) col[i] = K[i].unc === "high" ? 0 : 1;
    else {
      const key = mode === "pop" ? "pop2" : "E";
      const edges = S[`_edges_${key}`] || (S[`_edges_${key}`] = quantileBins(K.map((k) => k[key]), 6));
      for (let i = 0; i < n; i++) col[i] = K[i][key] == null ? -1 : binOf(K[i][key], edges);
    }
    return col;
  }
  function palette(mode) {
    if (mode === "cat") return CAT_COL;
    if (mode === "tech") return TECH.map((t) => TECH_COL[t]);
    if (mode === "unc") return ["#f59e0b", "#3b82f6"];
    if (mode === "delta") return DIV;
    return SEQ;
  }
  function legendHTML(mode) {
    const p = palette(mode);
    if (mode === "cat") return `<b>Priority</b>` + S.meta.categories.map((c, i) => `<div><i style="background:${p[i]}"></i>${c}</div>`).join("");
    if (mode === "tech") return `<b>Technology</b> ${prov("model")}` + TECH.map((t, i) => `<div><i style="background:${p[i]}"></i>${t}</div>`).join("");
    if (mode === "unc") return `<b>Classification uncertainty</b><div><i style="background:${p[0]}"></i>High: verify</div><div><i style="background:${p[1]}"></i>Low</div>`;
    if (mode === "delta") return `<b>Risk change vs baseline</b> ${prov("scenario")}` + ["much lower", "lower", "slightly lower", "no change", "slightly higher", "higher", "much higher"].map((t, i) => `<div><i style="background:${p[i]}"></i>${t}</div>`).join("");
    const key = mode === "pop" ? "pop2" : "E", e = S[`_edges_${key}`] || [];
    const lab = mode === "pop" ? "People within 2 km" : "Expected PM2.5 t/yr";
    const r = [0, ...e];
    return `<b>${lab}</b> ${prov(mode === "pop" ? "inventory" : "model")}` + p.map((c, i) => `<div><i style="background:${c}"></i>${i < e.length ? "≤ " + fmt(e[i], mode === "E" ? 1 : 0) : "> " + fmt(r[i], mode === "E" ? 1 : 0)}</div>`).join("");
  }

  /* ------------------------------------------------------------------ maps */
  function makeMap(id) {
    const m = new MapView($(id));
    if (S.states.length) m.setPolygons("states", S.states.map((s) => ({ rings: s.rings, stroke: "rgba(148,163,184,.55)", fill: "rgba(30,41,59,.35)", label: s.name })));
    m.onTilesFailed = () => {
      S.tilesBlocked = true;
      $("#basemap").value = "vector";
      Object.values(S.maps).forEach((mm) => mm.setTiles(null));
      const n = $("#map-note");
      n.hidden = false;
      n.textContent = "Map tiles can't load here (hosted pages block remote images), so the map shows vector outlines. Run the app locally for satellite imagery.";
      setTimeout(() => (n.hidden = true), 9000);
    };
    S.maps[id] = m;
    return m;
  }
  function kilnPoints(colors, visible, mode) {
    const K = S.K;
    return { lat: Float64Array.from(K, (k) => k.lat), lon: Float64Array.from(K, (k) => k.lon), color: colors,
             palette: palette(mode), visible, radius: (z) => (z < 6 ? 1.6 : z < 8 ? 2.4 : z < 11 ? 3.5 : 5.5),
             outline: "rgba(10,18,32,.8)", drawOrder: mode === "cat" ? [5, 4, 3, 2, 1, 0] : undefined };
  }
  /** 2 km circles around kilns, coloured by people inside: emissions/population shown only where kilns are. */
  const ZONE_PAL = ["rgba(56,189,248,.10)", "rgba(250,204,21,.13)", "rgba(249,115,22,.17)", "rgba(239,68,68,.22)", "rgba(100,116,139,.08)"];
  function zonePoints(vis) {
    const K = S.K;
    if (!S._zoneEdges) S._zoneEdges = quantileBins(K.map((k) => k.pop2), 4);
    const e = S._zoneEdges, mPerPx0 = 156543.03 * Math.cos((25 * Math.PI) / 180);
    return { lat: Float64Array.from(K, (k) => k.lat), lon: Float64Array.from(K, (k) => k.lon), visible: vis, palette: ZONE_PAL,
             color: Int8Array.from(K, (k) => (k.pop2 == null ? 4 : binOf(k.pop2, e))), hitRadius: 0,
             radius: (z) => (z < 8 ? 0 : 2000 / (mPerPx0 / Math.pow(2, z))) };
  }
  function stationPoints() {
    const st = S.stations;
    return { lat: st.map((s) => s.lat), lon: st.map((s) => s.lon), shape: "square", radius: (z) => (z < 7 ? 4 : 6),
             palette: AQI.map((a) => a[1]).concat(["#64748b"]), outline: "#000", hitRadius: 9,
             color: st.map((s) => { const v = s.readings && s.readings["PM2.5"]; return v == null ? AQI.length : AQI.findIndex((a) => v <= a[0]); }) };
  }
  function clusterPoints() {
    const c = S.clusters;
    return { lat: c.map((x) => x.lat), lon: c.map((x) => x.lon), palette: ["rgba(34,211,238,.25)"], color: c.map(() => 0),
             radius: (z) => (z < 7 ? 5 : 9), outline: "#22d3ee", hitRadius: 10 };
  }
  function hotPolys(mode) {
    const F = S.hot.features;
    if (mode === "hot") return F.map((f, i) => ({ rings: f.geometry.coordinates, data: { _i: i },
      fill: f.properties.hotspot ? "rgba(239,68,68,.33)" : null,
      stroke: f.properties.hotspot ? "rgba(239,68,68,.75)" : "rgba(148,163,184,.13)", lineWidth: 0.6 }));
    const v = F.map((f) => f.properties[mode] || 0), pos = v.filter((x) => x > 0).sort((x, y) => x - y);
    const q = [0.2, 0.4, 0.6, 0.8].map((t) => pos[Math.floor(t * (pos.length - 1))] || 0);
    const pal = ["rgba(254,240,138,.16)", "rgba(253,186,116,.24)", "rgba(249,115,22,.3)", "rgba(220,38,38,.36)", "rgba(153,27,27,.45)"];
    S._gridEdges = { mode, q };
    return F.map((f, i) => ({ rings: f.geometry.coordinates, data: { _i: i },
      fill: v[i] > 0 ? pal[q.filter((e) => v[i] > e).length] : null, stroke: "rgba(148,163,184,.18)", lineWidth: 0.5 }));
  }
  function setBasemap(v) {
    Object.values(S.maps).forEach((m) => m.setTiles(v === "vector" || S.tilesBlocked ? null : TILES[v][0], TILES[v] && TILES[v][1]));
  }

  /* ------------------------------------------------------------------ 02 Live map */
  function mapVisible() {
    const st = $("#f-state").value, te = $("#f-tech").value, ca = $("#f-cat").value, un = $("#f-unc").value, ho = $("#f-hot").checked;
    const on = $("#ly-kilns").checked;
    const vis = new Uint8Array(S.K.length);
    let n = 0;
    S.K.forEach((k, i) => {
      const ok = on && (!st || k.state === st) && (!te || k.pred === te) && (ca === "" || k.cat === +ca) && (!un || k.unc === un) && (!ho || k.hotspot);
      vis[i] = ok ? 1 : 0; n += ok;
    });
    $("#map-count").textContent = `${fmt(n)} kilns shown`;
    return vis;
  }
  function refreshMainMap() {
    const m = S.maps["#map-main"], mode = $("#colorby").value;
    m.setPoints("points", kilnPoints(colorArray(mode), mapVisible(), mode));
    const gm = $("#ly-grid").value;
    m.setPolygons("polys", gm ? hotPolys(gm) : null);
    m.setPoints("zones", $("#ly-zones").checked ? zonePoints(mapVisible()) : null);
    m.setPoints("stations", $("#ly-st").checked && S.stations.length ? stationPoints() : null);
    m.setPoints("clusters", $("#ly-cl").checked && S.clusters.length ? clusterPoints() : null);
    const noPop = !S.K.some((k) => k.pop2 != null);
    const zl = $("#ly-zones").checked && noPop ? `<b style="display:block;margin-top:6px">2 km impact zones</b><div class="muted">no population data (run script 13 with the WorldPop raster)</div>` : $("#ly-zones").checked && S._zoneEdges ? `<b style="display:block;margin-top:6px">2 km impact zone: people</b>` +
      ["≤ " + fmt(S._zoneEdges[0]), "≤ " + fmt(S._zoneEdges[1]), "≤ " + fmt(S._zoneEdges[2]), "> " + fmt(S._zoneEdges[2])].map((t, j) => `<div><i style="background:${ZONE_PAL[j].replace(/[\d.]+\)$/, ".7)")}"></i>${t}</div>`).join("") +
      (m.zoom < 8 ? '<div class="muted">zoom in to see zones</div>' : "") : "";
    $("#map-legend").innerHTML = zl + legendHTML(mode) + (gm && gm !== "hot" && S._gridEdges ? `<b style="display:block;margin-top:6px">Grid: ${{ E: "kiln PM2.5 t/yr per cell", nKilns: "kilns per cell" }[gm]}</b>` +
      ["rgba(254,240,138,.5)", "rgba(253,186,116,.6)", "rgba(249,115,22,.7)", "rgba(220,38,38,.75)", "rgba(153,27,27,.85)"].map((c, j) => `<div><i style="background:${c}"></i>${j < 4 ? "≤ " + fmt(S._gridEdges.q[j], gm === "E" ? 1 : 0) : "> " + fmt(S._gridEdges.q[3], gm === "E" ? 1 : 0)}</div>`).join("") : "");
    provTitles();
  }
  function initMap() {
    const m = makeMap("#map-main");
    const states = [...new Set(S.K.map((k) => k.state).filter(Boolean))].sort();
    for (const sel of ["#f-state", "#c-state"]) $(sel).insertAdjacentHTML("beforeend", states.map((s) => `<option>${esc(s)}</option>`).join(""));
    $("#sim-states").innerHTML = states.map((s) => `<option>${esc(s)}</option>`).join("");
    for (const sel of ["#f-cat", "#c-cat"]) $(sel).insertAdjacentHTML("beforeend", S.meta.categories.map((c, i) => `<option value="${i}">${esc(c)}</option>`).join(""));
    $$("#map-panel select, #map-panel input").forEach((e) => e.addEventListener("change", (ev) => {
      if (ev.target.id === "basemap") setBasemap(ev.target.value); else refreshMainMap();
    }));
    m.onClick = (h) => {
      if (!h) return;
      if (h.layer === "points") openKiln(h.index);
      else if (h.layer === "stations") openStation(h.index);
      else if (h.layer === "clusters") { const c = S.clusters[h.index]; m.flyTo(c.lat, c.lon, 11); }
      else if (h.layer === "polys") openCell(m.layers.polys[h.index].data._i);
    };
    let zz = m.zoom >= 8;
    m.onDraw = () => { if ((m.zoom >= 8) !== zz) { zz = m.zoom >= 8; refreshMainMap(); } };
    const hv = $("#map-hover");
    m.onHover = (h, p) => {
      if (!h || h.layer === "polys") { hv.hidden = true; return; }
      hv.hidden = false; hv.style.left = p.x + 14 + "px"; hv.style.top = p.y + 10 + "px";
      if (h.layer === "points") { const k = S.K[h.index]; hv.innerHTML = `<b>${esc(k.id)}</b> · ${esc(k.pred)} · ${esc(S.meta.categories[k.cat])}`; }
      else if (h.layer === "stations") { const s = S.stations[h.index]; hv.innerHTML = `<b>${esc(s.station)}</b> · PM2.5 ${fmt(s.readings["PM2.5"])} ${prov("observed")}`; }
      else { const c = S.clusters[h.index]; hv.innerHTML = `Cluster #${c.cluster_id} · ${c.n_kilns} kilns`; }
    };
    refreshMainMap();
  }

  /* ------------------------------------------------------------------ kiln drawer */
  /* ---------------------------------------------------------- spatial linking */
  const RING_KM = [1, 2, 5], NEAR_KM = 2;
  function cellBox(f) {
    let s = 90, w = 180, n = -90, e = -180;
    for (const [lon, lat] of f.geometry.coordinates[0]) { s = Math.min(s, lat); n = Math.max(n, lat); w = Math.min(w, lon); e = Math.max(e, lon); }
    return { s, w, n, e };
  }
  function cells() {
    if (!S._cells) S._cells = S.hot.features.map((f, i) => ({ i, ...cellBox(f), p: f.properties }));
    return S._cells;
  }
  function cellOf(lat, lon) { return cells().find((c) => lat >= c.s && lat < c.n && lon >= c.w && lon < c.e) || null; }
  function kilnsNear(lat, lon, km, skip) {
    const dl = km / 111, out = [];
    for (let j = 0; j < S.K.length; j++) {
      const q = S.K[j];
      if (j === skip || Math.abs(q.lat - lat) > dl || Math.abs(q.lon - lon) > dl * 1.2) continue;
      const d = GeoEngine.haversine(lat, lon, q.lat, q.lon) / 1000;
      if (d <= km) out.push({ j, d });
    }
    return out.sort((x, y) => x.d - y.d);
  }
  function nearestStation(lat, lon) {
    let best = null;
    S.stations.forEach((s, j) => {
      if (!s.readings || s.readings["PM2.5"] == null) return;
      const d = GeoEngine.haversine(lat, lon, s.lat, s.lon) / 1000;
      if (!best || d < best.d) best = { j, d, s };
    });
    return best;
  }
  function setFocus(f) { Object.values(S.maps).forEach((mm) => mm.setFocus(f)); }
  const kLink = (j, extra) => `<a href="#" class="lnk" data-kiln="${j}">${esc(S.K[j].id)}</a>${extra || ""}`;

  function openKiln(i, scenarioView) {
    const k = S.K[i], c = k.cat ?? 5, m = S.meta;
    S.sel = i; S.open = { kind: "kiln", i, sv: scenarioView };
    Object.values(S.maps).forEach((mm) => mm.setHighlight(k.lat, k.lon));
    const probs = TECH.map((t) => [t, k["p" + t] || 0]);
    const best = probs.reduce((a, b) => (b[1] > a[1] ? b : a));
    const fromModel = k.probSrc === "model";
    const efNote = m.emissionFactors && m.emissionFactors.notes && /ASSUMPTION/.test(m.emissionFactors.notes.CFCBK || "");
    const why = (k.why || "").split("; ").filter(Boolean);
    let scen = "";
    if (scenarioView && S.scen !== S.base) {
      scen = `<div class="d-sec"><h4>Scenario ${prov("scenario")}</h4><div class="d-kv">
        <span>Risk score</span><span>${fmt(S.base.R[i], 3)} → ${fmt(S.scen.R[i], 3)}</span>
        <span>Rank</span><span>${fmt(S.base.rank[i])} → ${fmt(S.scen.rank[i])}</span>
        <span>Category</span><span>${esc(m.categories[S.scen.cat[i]] ?? "closed")}</span>
        <span>Expected PM2.5</span><span>${fmt(S.scen.E[i], 2)} t/yr</span></div></div>`;
    }
    $("#drawer-body").innerHTML = `
      <div class="d-h">${esc(k.id)}</div>
      <div class="d-sub">${esc(k.state || "—")} · ${fmt(k.lat, 5)}, ${fmt(k.lon, 5)} · source ${esc(k.source)}</div>
      <span class="chip" style="background:${CAT_COL[c]}">${esc(m.categories[c])}</span>
      <span class="muted"> rank #${fmt(k.rank)} of ${fmt(S.K.length)}</span>
      <div class="d-sec"><h4>Technology ${prov("model")}</h4>
        <div class="stack">${probs.map(([t, p]) => `<div style="width:${100 * p}%;background:${TECH_COL[t]}" title="${t} ${pct(p)}"></div>`).join("")}</div>
        <div>Most likely <b>${best[0]}</b> (${pct(best[1])}) ${fromModel ? "" : '<span class="muted">from dataset label</span>'}</div>
        ${k.abstain ? '<span class="warn">Model abstained</span>' : ""}${k.ood ? '<span class="warn">Unusual image</span>' : ""}
        ${k.typeAgree === "disagree" ? `<span class="warn">Inventory says ${esc(k.apadType)}: possible technology change</span>` : ""}
        ${k.unc === "high" ? '<span class="warn">Technology uncertain: verify</span>' : ""}</div>
      <div class="d-sec"><h4>Emissions ${prov("model")} ${prov("inventory")}</h4><div class="d-kv">
        <span>Expected PM2.5</span><span>${fmt(k.E, 2)} t/yr</span></div>
        <div class="muted" style="font-size:11.5px">Technology probabilities × APAD emission factors for the <b>${esc(m.fuelScenario || "coal")}</b> fuel scenario (inventory estimates, not measurements). Every kiln of one technology gets the same factor: APAD has no kiln-specific data.${efNote ? " The CFCBK factor is an assumption (APAD has no CFCBK class)." : ""}</div>
        ${k.apadEcoal != null ? `<div class="cmp">APAD's own record for this kiln (APAD label <b>${esc(k.apadType)}</b>): coal ${fmt(k.apadEcoal, 2)} t/yr · biomass ${fmt(k.apadEbio, 2)} t/yr${k.typeAgree === "disagree" ? " (differs from ours because the two sources disagree on the technology)" : k.typeAgree === "compatible" ? " (APAD records CFCBK as FCBK)" : ""}</div>` : ""}</div>
      <div class="d-sec"><h4>Exposure ${prov("inventory")}</h4><div class="d-kv">
        <span>People within 1 km</span><span>${fmt(k.pop1)}</span><span>People within 2 km</span><span>${fmt(k.pop2)}</span>
        <span>People within 5 km</span><span>${fmt(k.pop5)}</span>
        ${k.schools1km != null ? `<span>Schools within 1 km</span><span>${fmt(k.schools1km)}</span>` : ""}
        ${k.hosp1km != null ? `<span>Health facilities within 1 km</span><span>${fmt(k.hosp1km)}</span>` : ""}
        ${k.apadPop1 != null ? `<span>APAD's own pop. within 1 km</span><span>${fmt(k.apadPop1)}</span>` : ""}
        <span>Other kilns within 2 km</span><span>${fmt(k.D)}</span>
        <span>Cluster</span><span>${k.cluster >= 0 ? "#" + k.cluster + " (" + k.clusterSize + " kilns)" : "none"}</span>
        <span>In a hotspot cell</span><span>${k.hotspot ? "yes" : "no"}</span></div>
        <div class="muted" style="font-size:11px">WorldPop 2024 (constrained): people are placed only on mapped settlements, so a kiln in open fields can show 0 within 1 km. Exposure indicator, not dose.${k.apadPop1 != null ? " APAD's figure comes from a different, undocumented source." : ""}</div></div>
      <div class="d-sec"><h4>Risk ${prov("model")}</h4><div class="d-kv">
        <span>Risk score (mean of 1,000 runs)</span><span>${fmt(k.Rmean, 3)}</span>
        <span>In top 10% in</span><span>${pct(k.Ptop)} of simulations</span></div>
        <div class="interval" title="5th-95th percentile ${fmt(k.Rlo, 3)} - ${fmt(k.Rhi, 3)}">
          <div class="rng" style="left:${100 * (k.Rlo || 0)}%;width:${100 * ((k.Rhi || 0) - (k.Rlo || 0))}%"></div>
          <div class="pt" style="left:${100 * (k.Rmean || 0)}%"></div></div>
        <div class="muted" style="font-size:11px">Bar = 5–95% range across simulations, white tick = mean</div></div>
      ${scen}
      <div class="d-sec"><h4>Live emissions ${prov("simulated")}</h4><div id="d-live"></div></div>
      <div class="d-sec"><h4>Linked on the map</h4><div id="d-links"></div></div>
      <div class="d-sec"><h4>Ambient context ${prov("observed")} ${S.live ? '<span class="muted">live</span>' : ""}</h4><div class="d-kv">
        <span>Nearest CPCB station</span><span>${esc(k.stn || "—")}</span><span>Distance</span><span>${fmt(k.stnKm, 1)} km</span>
        <span>Latest PM2.5</span><span>${fmt(k.stnPm25)} µg/m³</span></div>
        <div class="muted" style="font-size:11px">Ambient reading: it cannot be attributed to this kiln.</div></div>
      <div class="d-sec"><h4>Why this priority</h4><ul class="why-list">${why.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></div>
      <div class="d-sec action"><h4>Recommended action</h4>${ACTION[c]}</div>
      <div class="btns"><button class="btn" id="d-zoom">Zoom to kiln</button><button class="btn" id="d-cmd">Open in Command Centre</button>
        <button class="btn" id="d-copy">Copy coordinates</button>
        <a class="btn" href="https://www.google.com/maps?q=${k.lat},${k.lon}" target="_blank" rel="noopener">Google Maps ↗</a></div>`;
    $("#drawer").hidden = false;
    provTitles();
    $("#d-zoom").onclick = () => Object.values(S.maps).forEach((mm) => mm.flyTo(k.lat, k.lon, 13));
    drawKilnLive();
    // spatially linked context: buffers, neighbours, grid cell, station
    const near = kilnsNear(k.lat, k.lon, NEAR_KM, i), cell = cellOf(k.lat, k.lon), st = nearestStation(k.lat, k.lon);
    const popKm = { 1: k.pop1, 2: k.pop2, 5: k.pop5 };
    $("#d-links").innerHTML = `<div class="d-kv">
        <span>Buffer rings (yellow)</span><span>${RING_KM.map((r) => `${r} km: ${fmt(popKm[r])}`).join(" · ")} people</span>
        <span>Kilns within ${NEAR_KM} km (pink)</span><span>${near.length ? near.slice(0, 6).map((x) => kLink(x.j, ` <span class="muted">${fmt(x.d, 1)} km</span>`)).join(", ") + (near.length > 6 ? ` +${near.length - 6}` : "") : "none"}</span>
        <span>Grid cell (cyan)</span><span>${cell ? `<a href="#" class="lnk" data-cell="${cell.i}">${fmt(cell.p.nKilns)} kilns · ${fmt(cell.p.E, 1)} t/yr${cell.p.hotspot ? " · hotspot" : ""}</a>` : "—"}</span>
        <span>Nearest station (green line)</span><span>${st ? `<a href="#" class="lnk" data-st="${st.j}">${esc(st.s.station)}</a> · ${fmt(st.d, 1)} km · PM2.5 ${fmt(st.s.readings["PM2.5"])}` : "—"}</span>
      </div><div class="muted" style="font-size:11px">Rings are analysis distances, not safe/unsafe boundaries. This kiln's emissions are ${cell && cell.p.E ? Math.round((100 * (k.E || 0)) / cell.p.E) + "%" : "—"} of its cell's total.</div>`;
    setFocus({ center: { lat: k.lat, lon: k.lon }, rings: RING_KM.map((r) => ({ km: r, label: `${r} km · ${fmt(popKm[r])} people` })),
      marks: near.map((x) => S.K[x.j]), cell: cell && { ...cell, label: `cell: ${fmt(cell.p.nKilns)} kilns · ${fmt(cell.p.E, 1)} t/yr` },
      links: st ? [{ lat: st.s.lat, lon: st.s.lon, color: "#4ade80", label: `${fmt(st.d, 1)} km · PM2.5 ${fmt(st.s.readings["PM2.5"])}` }] : [] });
    const mm = S.maps["#map-main"];
    if (location.hash === "#map" && mm && mm.zoom < 9) mm.flyTo(k.lat, k.lon, 11.5);
    $("#d-cmd").onclick = () => { location.hash = "#command"; setTimeout(() => selectRow(i), 50); };
    $("#d-copy").onclick = async () => { try { await navigator.clipboard.writeText(`${k.lat}, ${k.lon}`); $("#d-copy").textContent = "Copied ✓"; } catch { $("#d-copy").textContent = `${k.lat}, ${k.lon}`; } };
  }
  function openStation(i) {
    const s = S.stations[i];
    S.open = { kind: "station", name: s.station };
    $("#drawer-body").innerHTML = `<div class="d-h">${esc(s.station)}</div><div class="d-sub">${esc(s.city || "")}, ${esc(s.state || "")}</div>
      ${prov("observed")} <span class="muted">CPCB continuous ambient air-quality monitor</span>
      <div class="d-sec"><h4>Latest readings <span style="text-transform:none">(µg/m³; CO mg/m³)</span></h4><div class="d-kv">${Object.entries(s.readings || {}).map(([p, v]) => `<span>${esc(p)}</span><span>${fmt(v)}</span>`).join("")}</div></div>
      <div class="d-sec"><h4>PM2.5 history ${prov("observed")}</h4><div id="st-hist" class="muted">${S.live ? "loading…" : "Start the app with live_server.py to see the history of collected snapshots."}</div></div>
      <div class="muted">Reading time ${s.updated ? new Date(s.updated).toLocaleString() : "—"}. CPCB publishes hourly averages. Ambient concentrations come from many sources and are never attributed to individual kilns.</div>`;
    $("#drawer").hidden = false; provTitles();
    const served = S.K.reduce((n, k) => n + (k.stn === s.station ? 1 : 0), 0), near = kilnsNear(s.lat, s.lon, 10, -1);
    $("#drawer-body").insertAdjacentHTML("beforeend", `<div class="d-sec"><h4>Linked kilns</h4><div class="d-kv">
      <span>Kilns whose nearest station this is</span><span>${fmt(served)}</span>
      <span>Kilns within 10 km (pink)</span><span>${near.length ? near.slice(0, 6).map((x) => kLink(x.j, ` <span class="muted">${fmt(x.d, 1)} km</span>`)).join(", ") + (near.length > 6 ? ` +${near.length - 6}` : "") : "none"}</span></div>
      <div class="muted" style="font-size:11px">Shown for context only: the reading is not attributed to these kilns.</div></div>`);
    setFocus({ center: { lat: s.lat, lon: s.lon }, rings: [{ km: 10, label: "10 km" }], marks: near.map((x) => S.K[x.j]) });
    if (S.live) fetch("api/history?station=" + encodeURIComponent(s.station), { cache: "no-store" }).then((r) => r.json()).then((h) => {
      const el = $("#st-hist"); if (!el) return;
      const pts = h.filter((x) => x["PM2.5"] != null);
      if (pts.length < 2) { el.textContent = `${pts.length} snapshot(s) collected so far: the history grows with every hourly fetch.`; return; }
      const W = 360, H = 120, ys = pts.map((x) => x["PM2.5"]), mx = Math.max(...ys) * 1.1 || 1;
      const X = (j) => 30 + (j / (pts.length - 1)) * (W - 40), Y = (v) => H - 18 - (v / mx) * (H - 30);
      el.innerHTML = `<svg class="spark" viewBox="0 0 ${W} ${H}"><polyline fill="none" stroke="#4ade80" stroke-width="2" points="${pts.map((x, j) => X(j) + "," + Y(x["PM2.5"])).join(" ")}"/>
        <text x="2" y="12" fill="#94a3b8" font-size="10">${fmt(mx)}</text><text x="2" y="${H - 18}" fill="#94a3b8" font-size="10">0</text>
        <text x="30" y="${H - 3}" fill="#94a3b8" font-size="10">${new Date(pts[0].t).toLocaleString()}</text>
        <text x="${W - 10}" y="${H - 3}" fill="#94a3b8" font-size="10" text-anchor="end">${new Date(pts[pts.length - 1].t).toLocaleString()}</text></svg>
        <div>${pts.length} hourly readings · min ${fmt(Math.min(...ys))} · max ${fmt(Math.max(...ys))} µg/m³</div>`;
    }).catch(() => ($("#st-hist").textContent = "history unavailable"));
  }
  function openCell(ci) {
    const c = cells()[ci], p = c.p;
    S.open = { kind: "cell", i: ci };
    const inK = []; S.K.forEach((k, j) => { if (k.lat >= c.s && k.lat < c.n && k.lon >= c.w && k.lon < c.e) inK.push(j); });
    const tech = {}, cats = {}; let E = 0;
    for (const j of inK) { const k = S.K[j]; tech[k.pred || "?"] = (tech[k.pred || "?"] || 0) + 1; cats[k.cat] = (cats[k.cat] || 0) + 1; E += k.E || 0; }
    const totE = S.K.reduce((t, k) => t + (k.E || 0), 0);
    const top = inK.slice().sort((x, y) => (S.K[x].rank || 1e9) - (S.K[y].rank || 1e9)).slice(0, 8);
    const lat = (c.s + c.n) / 2, lon = (c.w + c.e) / 2, st = nearestStation(lat, lon);
    $("#drawer-body").innerHTML = `<div class="d-h">Area ${c.s.toFixed(2)}–${c.n.toFixed(2)}°N, ${c.w.toFixed(2)}–${c.e.toFixed(2)}°E</div>
      <div class="d-sub">Grid cell (~11 km) · ${p.hotspot ? "statistically significant hotspot (FDR 5%)" : "not a significant hotspot"}</div>
      <div class="d-sec"><h4>Kilns in this area ${prov("model")}</h4><div class="d-kv">
        <span>Kilns</span><span>${fmt(inK.length)}</span>
        <span>Technology</span><span>${Object.entries(tech).map(([t, n]) => `${esc(t)} ${n}`).join(" · ")}</span>
        <span>Priority</span><span>${Object.entries(cats).sort().map(([k, n]) => `<span class="chip" style="background:${CAT_COL[k] || "#64748b"}">${n}</span>`).join(" ")}</span></div></div>
      <div class="d-sec"><h4>Emissions ${prov("model")} ${prov("inventory")}</h4><div class="d-kv">
        <span>Expected PM2.5 (sum of kilns)</span><span>${fmt(E, 1)} t/yr</span>
        <span>Share of all mapped kilns</span><span>${totE ? ((100 * E) / totE).toFixed(2) + "%" : "—"}</span></div></div>
      <div class="d-sec"><h4>People near these kilns ${prov("inventory")}</h4><div class="d-kv">
        <span>Most people within 2 km of one kiln</span><span>${fmt(Math.max(0, ...inK.map((j) => S.K[j].pop2 || 0)))}</span>
        <span>Kilns with &gt; 10,000 people within 2 km</span><span>${fmt(inK.filter((j) => (S.K[j].pop2 || 0) > 10000).length)}</span>
        <span>Gi* z / q (hotspot test)</span><span>${fmt(p.z, 2)} / ${fmt(p.q, 4)}</span></div>
        <div class="muted" style="font-size:11px">Potential exposure concern, not the concentration people breathe (no dispersion modelling).</div></div>
      <div class="d-sec"><h4>Pollution context ${prov("observed")}</h4>${st ? `Nearest station <a href="#" class="lnk" data-st="${st.j}">${esc(st.s.station)}</a> · ${fmt(st.d, 1)} km from the centre · PM2.5 ${fmt(st.s.readings["PM2.5"])} µg/m³` : "no station with a PM2.5 reading"}</div>
      <div class="d-sec"><h4>Highest-priority kilns here</h4>${top.length ? `<ol class="why-list">${top.map((j) => `<li>${kLink(j, ` · #${fmt(S.K[j].rank)} · ${esc(S.K[j].pred || "")} · ${fmt(S.K[j].E, 1)} t/yr`)}</li>`).join("")}</ol>` : "none"}</div>`;
    $("#drawer").hidden = false; provTitles();
    setFocus({ cell: { ...c, label: `${fmt(inK.length)} kilns · ${fmt(E, 1)} t/yr` }, marks: inK.map((j) => S.K[j]),
      center: { lat, lon }, links: st ? [{ lat: st.s.lat, lon: st.s.lon, color: "#4ade80", label: `${fmt(st.d, 1)} km` }] : [] });
  }

  /* ------------------------------------------------------------------ 03 Simulator */
  const SIM = { region: { type: "all" }, removed: new Set(), pick: null, timer: 0, demo: -1 };
  function simParams() {
    const v = (id) => +$(id).value;
    return { conversionShare: v("#s-conv") / 100, activityFactor: v("#s-act") / 100, populationFactor: v("#s-pop") / 100,
             emissionFactorScale: v("#s-ef") / 100, weights: { emissions: v("#w-e"), exposure: v("#w-p"), density: v("#w-d") },
             removed: SIM.removed, region: SIM.region };
  }
  function syncLabels() {
    const set = (id, t) => ($(id + "-v").textContent = t);
    set("#s-conv", $("#s-conv").value + "%"); set("#s-act", $("#s-act").value + "%");
    set("#s-pop", $("#s-pop").value + "%"); set("#s-ef", $("#s-ef").value + "%");
    const w = ["#w-e", "#w-p", "#w-d"].map((i) => +$(i).value), t = w.reduce((a, b) => a + b, 0) || 1;
    ["#w-e", "#w-p", "#w-d"].forEach((i, j) => set(i, Math.round((100 * w[j]) / t) + "%"));
    $("#sim-radius-v").textContent = $("#sim-radius").value;
  }
  function regionText() {
    const r = SIM.region;
    if (r.type === "all") return "all of India";
    if (r.type === "states") return r.states.length ? r.states.join(", ") : "no states selected yet";
    if (r.type === "cluster") return r.id == null ? "click a kiln to pick its cluster" : `cluster #${r.id}`;
    if (r.type === "rect") return r.n == null ? "click the first corner on the map" : `rectangle ${r.s.toFixed(2)}–${r.n.toFixed(2)}°N, ${r.w.toFixed(2)}–${r.e.toFixed(2)}°E`;
    if (r.type === "circle") return r.lat == null ? "click the centre on the map" : `${r.km} km around ${r.lat.toFixed(2)}, ${r.lon.toFixed(2)}`;
  }
  function summary() {
    const p = simParams(), parts = [];
    const preset = $("input[name=preset]:checked").value;
    if (p.conversionShare) parts.push(`${pct(p.conversionShare)} of FCBK converted to Zigzag`);
    if (p.activityFactor !== 1) parts.push(`kiln activity ${pct(p.activityFactor)}`);
    if (p.populationFactor !== 1) parts.push(`population ${pct(p.populationFactor)}`);
    if (p.emissionFactorScale !== 1) parts.push(`emission factors ${pct(p.emissionFactorScale)}`);
    const w = p.weights, t = w.emissions + w.exposure + w.density || 1;
    if (Math.abs(w.emissions / t - 0.4) > 0.01 || Math.abs(w.exposure / t - 0.4) > 0.01) parts.push(`weights ${Math.round((100 * w.emissions) / t)}/${Math.round((100 * w.exposure) / t)}/${Math.round((100 * w.density) / t)}`);
    if (SIM.removed.size) parts.push(`${SIM.removed.size} kiln(s) closed`);
    $("#sim-summary").innerHTML = `<b>${esc($("input[name=preset]:checked").parentElement.textContent.trim())}</b><br>Region: ${esc(regionText())}<br>${parts.length ? esc(parts.join(" · ")) : "No changes: baseline conditions"}`;
    return preset;
  }
  function applyPreset(v) {
    const set = (id, x) => ($(id).value = x);
    set("#s-conv", 0); set("#s-act", 100); set("#s-pop", 100); set("#s-ef", 100);
    if (v === "activity") set("#s-act", 150);
    if (v === "zigzag") set("#s-conv", 50);
    if (v !== "closures") SIM.removed.clear();
    $("#sim-msg").textContent = v === "closures" ? "Click kilns on the map to close / re-open them." : "";
    schedule();
  }
  function schedule() { syncLabels(); summary(); clearTimeout(SIM.timer); SIM.timer = setTimeout(runSim, 250); }
  function runSim() {
    const t0 = performance.now();
    S.scen = GeoEngine.run(S.K, S.meta, simParams());
    const dt = performance.now() - t0;
    const d = GeoEngine.diff(S.base, S.scen, S.K);
    S.simDiff = d;
    const b = S.base.totals, s = S.scen.totals;
    const hi = (t) => t.counts[0] + t.counts[1];
    const arrow = (a, z, inv) => { const x = z - a; if (Math.abs(x) < 1e-9) return ""; const up = x > 0; return `<span class="${up !== !!inv ? "up" : "down"}">${up ? "▲" : "▼"} ${fmt(Math.abs(x))}</span>`; };
    $("#sim-kpis").innerHTML = [
      ["Kilns in scope", fmt(s.inRegion), `of ${fmt(s.kilns)}`],
      ["High priority + critical", `${fmt(hi(b))} → ${fmt(hi(s))}`, arrow(hi(b), hi(s))],
      ["Expected PM2.5 t/yr", fmt(s.totalE), `${arrow(b.totalE, s.totalE)} ${b.totalE ? ((100 * (s.totalE - b.totalE)) / b.totalE).toFixed(1) + "%" : ""}`],
      ["Kilns changing category", fmt(d.changed), ""],
      ["People near high-risk kilns", fmt(s.popNearHigh), "upper bound: 2 km circles overlap"],
    ].map(([l, v, dd]) => `<div class="kpi"><div class="l">${l} ${prov("scenario")}</div><div class="v">${v}</div><div class="d">${dd}</div></div>`).join("");
    Charts.bars($("#sim-chart"), S.meta.categories.map((c) => c.replace(" (verify class)", "*")),
      [{ name: "Baseline", color: "#475569", values: b.counts }, { name: "Scenario", color: "#f59e0b", values: s.counts }], { rotate: true, height: 250 });
    const row = (o) => { const k = S.K[o.i]; return `<tr data-i="${o.i}"><td>${esc(k.id)}</td><td>${esc(k.state || "")}</td><td class="n ${o.dR > 0 ? "up" : "down"}">${o.dR > 0 ? "+" : ""}${o.dR.toFixed(3)}</td><td class="n">${o.dRank > 0 ? "+" : ""}${o.dRank}</td></tr>`; };
    $("#sim-movers").innerHTML = `<table class="mov"><tr class="muted"><td colspan="4">Risk rose most</td></tr>${d.up.filter((o) => o.dR > 0).map(row).join("") || '<tr><td colspan="4" class="muted">none</td></tr>'}
      <tr class="muted"><td colspan="4">Risk fell most</td></tr>${d.down.filter((o) => o.dR < 0).map(row).join("") || '<tr><td colspan="4" class="muted">none</td></tr>'}</table>`;
    $$("#sim-movers tr[data-i]").forEach((tr) => (tr.onclick = () => { const i = +tr.dataset.i; S.maps["#map-sim"].flyTo(S.K[i].lat, S.K[i].lon, 13); openKiln(i, true); }));
    const st = GeoEngine.selfTest(S.K, S.base);
    $("#sim-engine").innerHTML = `Engine check: <span class="${st.ok ? "ok" : "bad"}">${st.ok ? "passed" : "FAILED"}</span> (max error vs pipeline ${st.maxErr.toExponential(1)} over ${fmt(st.n)} kilns) · recomputed in ${dt.toFixed(0)} ms`;
    paintSim();
    provTitles();
  }
  function paintSim() {
    const m = S.maps["#map-sim"], change = $("#sim-change").checked, n = S.K.length;
    let col, mode;
    if (change && S.scen !== S.base) {
      mode = "delta"; col = new Int8Array(n);
      for (let i = 0; i < n; i++) {
        const d = S.scen.R[i] - S.base.R[i];
        col[i] = Number.isNaN(d) ? -1 : d < -0.1 ? 0 : d < -0.03 ? 1 : d < -0.005 ? 2 : d <= 0.005 ? 3 : d <= 0.03 ? 4 : d <= 0.1 ? 5 : 6;
      }
    } else { mode = "cat"; col = colorArray("cat", S.scen.cat); }
    const vis = new Uint8Array(n); for (let i = 0; i < n; i++) vis[i] = S.scen.keep[i] ? 1 : 0;
    m.setPoints("points", kilnPoints(col, vis, mode));
    $("#sim-legend").innerHTML = legendHTML(mode) + (mode === "cat" ? `<div class="muted">${prov("scenario")} deterministic</div>` : "");
    const r = SIM.region;
    m.setRegionShape(r.type === "rect" && r.n != null ? r : r.type === "circle" && r.lat != null ? r : null);
  }
  function initSim() {
    const m = makeMap("#map-sim");
    $$("input[name=preset]").forEach((r) => r.addEventListener("change", () => applyPreset(r.value)));
    $$("#sim-panel input[type=range]").forEach((r) => r.addEventListener("input", () => {
      if (r.id !== "sim-radius") $("input[value=custom]").checked = true;
      if (r.id === "sim-radius" && SIM.region.type === "circle") SIM.region.km = +r.value;
      schedule();
    }));
    $("#sim-region").addEventListener("change", (e) => {
      const t = e.target.value;
      $("#sim-states").hidden = t !== "states"; $("#sim-circle-row").hidden = t !== "circle";
      SIM.region = t === "states" ? { type: "states", states: $$("#sim-states option:checked").map((o) => o.value) }
        : t === "circle" ? { type: "circle", km: +$("#sim-radius").value } : { type: t };
      SIM.pick = t === "rect" ? [] : null;
      $("#sim-region-hint").textContent = t === "rect" ? "Click two opposite corners on the map." : t === "circle" ? "Click the centre on the map." : t === "cluster" ? "Click any kiln that belongs to a cluster." : "";
      schedule();
    });
    $("#sim-states").addEventListener("change", () => { SIM.region = { type: "states", states: $$("#sim-states option:checked").map((o) => o.value) }; schedule(); });
    m.onClick = (h, p) => {
      const r = SIM.region;
      if (r.type === "rect" && SIM.pick) {
        SIM.pick.push(p);
        if (SIM.pick.length === 2) {
          const [a, b] = SIM.pick;
          SIM.region = { type: "rect", s: Math.min(a.lat, b.lat), n: Math.max(a.lat, b.lat), w: Math.min(a.lon, b.lon), e: Math.max(a.lon, b.lon) };
          SIM.pick = []; schedule();
        } else $("#sim-region-hint").textContent = "Now click the opposite corner.";
        return;
      }
      if (r.type === "circle" && r.lat == null) { SIM.region = { type: "circle", lat: p.lat, lon: p.lon, km: +$("#sim-radius").value }; schedule(); return; }
      if (!h || h.layer !== "points") return;
      const k = S.K[h.index];
      if (r.type === "cluster") {
        if (k.cluster >= 0) { SIM.region = { type: "cluster", id: k.cluster }; schedule(); }
        else $("#sim-region-hint").textContent = `${k.id} is not part of a cluster: pick another kiln.`;
        return;
      }
      if ($("input[name=preset]:checked").value === "closures") {
        SIM.removed.has(k.id) ? SIM.removed.delete(k.id) : SIM.removed.add(k.id);
        $("#sim-msg").textContent = `${SIM.removed.size} kiln(s) closed. Click again to re-open.`;
        schedule(); return;
      }
      openKiln(h.index, true);
    };
    $("#sim-change").addEventListener("change", paintSim);
    $("#sim-reset").onclick = () => {
      $("input[value=baseline]").checked = true; $("#sim-region").value = "all"; $("#sim-region").dispatchEvent(new Event("change"));
      ["#w-e", "#w-p", "#w-d"].forEach((i, j) => ($(i).value = [40, 40, 20][j])); applyPreset("baseline");
    };
    $("#sim-save").onclick = () => {
      const ok = store.set("geomkin-scenario", { preset: $("input[name=preset]:checked").value, region: SIM.region, removed: [...SIM.removed],
        sliders: Object.fromEntries($$("#sim-panel input[type=range]").map((r) => [r.id, r.value])) });
      $("#sim-msg").textContent = ok ? "Scenario saved in this browser." : "This browser blocks saving.";
    };
    $("#sim-load").onclick = () => {
      const s = store.get("geomkin-scenario");
      if (!s) { $("#sim-msg").textContent = "No saved scenario in this browser."; return; }
      $(`input[name=preset][value=${s.preset}]`).checked = true;
      Object.entries(s.sliders).forEach(([id, v]) => ($("#" + id).value = v));
      SIM.region = s.region; SIM.removed = new Set(s.removed); $("#sim-region").value = s.region.type; schedule();
    };
    $("#sim-copy").onclick = () => {
      const lines = ["kiln_id,state,baseline_category,scenario_category,R_baseline,R_scenario,rank_change"];
      S.K.forEach((k, i) => { if (!S.scen.keep[i] || S.scen.cat[i] === S.base.cat[i] && Math.abs(S.scen.R[i] - S.base.R[i]) < 1e-6) return;
        lines.push([k.id, `"${k.state || ""}"`, S.meta.categories[S.base.cat[i]], S.meta.categories[S.scen.cat[i]], S.base.R[i].toFixed(4), S.scen.R[i].toFixed(4), S.base.rank[i] - S.scen.rank[i]].join(",")); });
      showCopy("Scenario changes (CSV)", lines.join("\n"), `${lines.length - 1} kilns changed. Paste into Excel or a .csv file.`);
    };
    $("#sim-demo").onclick = startDemo;
    syncLabels(); summary(); runSim();
  }

  /* guided demo for the presentation */
  function startDemo() {
    location.hash = "#simulator";
    const top = S.K.reduce((a, k, i) => (k.rank === 1 ? i : a), 0);
    const hotC = [...S.clusters].sort((a, b) => (b.high_or_critical || 0) - (a.high_or_critical || 0) || b.n_kilns - a.n_kilns)[0];
    const m = S.maps["#map-sim"];
    const steps = [
      ["Step 1/5: the actual kiln locations detected and matched by GeoM-KIN, coloured by inspection priority.", () => { $("#sim-reset").click(); m.flyTo(26.5, 82, 5.3); }],
      ["Step 2/5: the highest-priority kiln. Open its panel to see technology, exposure, risk range and the reasons.", () => { m.flyTo(S.K[top].lat, S.K[top].lon, 12); openKiln(top, true); }],
      ["Step 3/5: the densest high-priority kiln cluster, where emissions and population overlap.", () => { $("#drawer").hidden = true; if (hotC) m.flyTo(hotC.lat, hotC.lon, 10); }],
      ["Step 4/5: apply a 50% Zigzag conversion programme to this cluster.", () => {
        if (hotC) { $("#sim-region").value = "cluster"; SIM.region = { type: "cluster", id: hotC.cluster_id }; }
        $("input[value=zigzag]").checked = true; applyPreset("zigzag"); $("#sim-change").checked = true; }],
      ["Step 5/5: the ranking has been recomputed. Blue kilns now carry lower risk. Open the new #1 kiln from 'Biggest movers' or the Command Centre.", () => { paintSim(); }],
    ];
    const box = $("#demo");
    const show = (j) => {
      SIM.demo = j; steps[j][1]();
      box.hidden = false;
      box.innerHTML = `${steps[j][0]}<div class="btns">${j > 0 ? '<button class="btn" id="dm-b">Back</button>' : ""}
        <button class="btn primary" id="dm-n">${j < steps.length - 1 ? "Next" : "Finish"}</button><button class="btn" id="dm-x">Exit</button></div>`;
      $("#dm-n").onclick = () => (j < steps.length - 1 ? show(j + 1) : (box.hidden = true));
      $("#dm-x").onclick = () => (box.hidden = true);
      if (j > 0) $("#dm-b").onclick = () => show(j - 1);
    };
    setTimeout(() => show(0), 100);
  }

  /* ------------------------------------------------------------------ 04 Command centre */
  const CMD = { page: 0, per: 100, sort: "rank", dir: 1, rows: [] };
  const COLS = [["", ""], ["rank", "Rank"], ["id", "Kiln ID"], ["state", "State"], ["cat", "Category"], ["pred", "Technology"],
    ["Ptop", "P(top 10%)"], ["Rmean", "Risk"], ["E", "PM2.5 t/yr"], ["pop2", "Pop 2 km"], ["D", "Kilns 2 km"], ["unc", "Uncert."], ["", "Flags"], ["", "Top reason"]];
  function filtered() {
    const q = $("#c-search").value.trim().toLowerCase(), st = $("#c-state").value, ca = $("#c-cat").value, te = $("#c-tech").value,
      un = $("#c-unc").value, ho = $("#c-hot").checked, ve = $("#c-ver").checked;
    const rows = [];
    S.K.forEach((k, i) => {
      if (q && !String(k.id).toLowerCase().includes(q)) return;
      if (st && k.state !== st) return; if (ca !== "" && k.cat !== +ca) return; if (te && k.pred !== te) return;
      if (un && k.unc !== un) return; if (ho && !k.hotspot) return; if (ve && ![0, 2, 4].includes(k.cat)) return;
      rows.push(i);
    });
    const key = CMD.sort, d = CMD.dir;
    rows.sort((a, b) => { const x = S.K[a][key], y = S.K[b][key]; if (x == null) return 1; if (y == null) return -1; return (x > y ? 1 : x < y ? -1 : 0) * d; });
    return rows;
  }
  function renderTable() {
    if (!S.K.length) return;
    CMD.rows = filtered();
    const pages = Math.max(1, Math.ceil(CMD.rows.length / CMD.per));
    CMD.page = Math.min(CMD.page, pages - 1);
    $("#c-table thead").innerHTML = `<tr>${COLS.map(([k, l]) => `<th data-k="${k}">${l}${k === CMD.sort ? (CMD.dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("")}</tr>`;
    const slice = CMD.rows.slice(CMD.page * CMD.per, (CMD.page + 1) * CMD.per);
    $("#c-table tbody").innerHTML = slice.map((i) => {
      const k = S.K[i], p = k["p" + k.pred] || 0;
      const flags = (k.abstain ? "⚑" : "") + (k.ood ? "◇" : "") + (k.typeAgree === "disagree" ? "⇄" : "");
      return `<tr data-i="${i}" class="${S.sel === i ? "sel" : ""}"><td><input type="checkbox" data-plan="${i}" ${S.plan.includes(i) ? "checked" : ""}></td>
        <td class="n">${fmt(k.rank)}</td><td class="n">${esc(k.id)}</td><td>${esc(k.state || "—")}</td>
        <td><span class="chip" style="background:${CAT_COL[k.cat ?? 5]}">${esc(S.meta.categories[k.cat ?? 5].replace(" inspection", "").replace("Routine monitoring (verify class)", "Routine*"))}</span></td>
        <td>${esc(k.pred)} <span class="muted">${pct(p)}</span></td><td class="n">${fmt(k.Ptop, 2)}</td>
        <td><span class="bar" title="${fmt(k.Rlo, 3)}–${fmt(k.Rhi, 3)}"><span style="left:${100 * (k.Rlo || 0)}%;width:${Math.max(2, 100 * ((k.Rhi || 0) - (k.Rlo || 0)))}%"></span></span> <span class="num">${fmt(k.Rmean, 2)}</span></td>
        <td class="n">${fmt(k.E, 1)}</td><td class="n">${fmt(k.pop2)}</td><td class="n">${fmt(k.D)}</td><td>${esc(k.unc)}</td>
        <td title="⚑ abstained · ◇ unusual image · ⇄ inventory disagrees">${flags}</td><td class="why">${esc((k.why || "").split("; ")[0])}</td></tr>`;
    }).join("");
    $("#c-page").textContent = `${fmt(CMD.page * CMD.per + 1)}–${fmt(Math.min(CMD.rows.length, (CMD.page + 1) * CMD.per))} of ${fmt(CMD.rows.length)} (all ${fmt(S.K.length)})`;
    $$("#c-table th").forEach((th) => (th.onclick = () => { const k = th.dataset.k; if (!k) return; CMD.dir = CMD.sort === k ? -CMD.dir : 1; CMD.sort = k; renderTable(); }));
    $$("#c-table tbody tr").forEach((tr) => (tr.onclick = (e) => { if (e.target.dataset.plan) return; selectRow(+tr.dataset.i); }));
    $$("#c-table [data-plan]").forEach((cb) => (cb.onchange = () => { const i = +cb.dataset.plan; cb.checked ? S.plan.includes(i) || S.plan.push(i) : (S.plan = S.plan.filter((x) => x !== i)); renderPlan(); }));
    const m = S.maps["#map-cmd"];
    const vis = new Uint8Array(S.K.length); CMD.rows.forEach((i) => (vis[i] = 1));
    m.setPoints("points", kilnPoints(colorArray("cat"), vis, "cat"));
  }
  function selectRow(i) {
    S.sel = i;
    const k = S.K[i];
    const pos = CMD.rows.indexOf(i);
    if (pos >= 0) CMD.page = Math.floor(pos / CMD.per);
    renderTable();
    const m = S.maps["#map-cmd"];
    if ($("#basemap").value !== "vector" && !S.tilesBlocked) m.setTiles(TILES.sat[0], TILES.sat[1]);
    m.flyTo(k.lat, k.lon, 14);
    openKiln(i);
    const tr = $(`#c-table tr[data-i="${i}"]`); if (tr) tr.scrollIntoView({ block: "nearest" });
  }
  function renderPlan() {
    $("#plan-n").textContent = S.plan.length ? `(${S.plan.length} kilns)` : "";
    $("#plan-list").innerHTML = S.plan.length ? S.plan.map((i, j) => { const k = S.K[i];
      return `<div class="plan-item"><span class="n">${j + 1}</span><span class="chip" style="background:${CAT_COL[k.cat ?? 5]}">&nbsp;</span>
        <b class="mono">${esc(k.id)}</b><span class="muted">${esc(k.state || "")}</span><span class="grow"></span>
        <button class="btn" data-go="${i}">map</button><button class="btn" data-rm="${i}">✕</button></div>`; }).join("")
      : '<div class="muted">Tick kilns in the table or use "Add top N".</div>';
    const E = S.plan.reduce((a, i) => a + (S.K[i].E || 0), 0), P = S.plan.reduce((a, i) => a + (S.K[i].pop2 || 0), 0);
    $("#plan-tot").innerHTML = S.plan.length ? `<div class="muted" style="margin-top:6px">Combined expected PM2.5 ${fmt(E, 1)} t/yr ${prov("model")} · people within 2 km ${fmt(P)} (overlapping, upper bound) ${prov("inventory")}</div>` : "";
    $$("[data-go]").forEach((b) => (b.onclick = () => selectRow(+b.dataset.go)));
    $$("[data-rm]").forEach((b) => (b.onclick = () => { S.plan = S.plan.filter((x) => x !== +b.dataset.rm); renderPlan(); renderTable(); }));
    provTitles();
  }
  function showCopy(title, text, note) {
    $("#modal-body").innerHTML = `<h3>${esc(title)}</h3><p class="muted">${esc(note || "")}</p><textarea readonly>${esc(text)}</textarea>
      <div class="btns"><button class="btn primary" id="m-copy">Copy to clipboard</button></div>`;
    $("#modal").hidden = false;
    $("#m-copy").onclick = async () => { try { await navigator.clipboard.writeText(text); $("#m-copy").textContent = "Copied ✓"; }
      catch { $("#modal textarea").select(); $("#m-copy").textContent = "Press Ctrl+C to copy"; } };
  }
  function initCommand() {
    makeMap("#map-cmd").onClick = (h) => { if (h && h.layer === "points") selectRow(h.index); };
    $$(".filters input, .filters select").forEach((e) => e.addEventListener(e.id === "c-search" ? "input" : "change", () => { CMD.page = 0; renderTable(); }));
    $("#c-prev").onclick = () => { CMD.page = Math.max(0, CMD.page - 1); renderTable(); };
    $("#c-next").onclick = () => { CMD.page++; renderTable(); };
    $("#c-addtop").onclick = () => { const n = +$("#c-topn").value || 20; CMD.rows.slice(0, n).forEach((i) => S.plan.includes(i) || S.plan.push(i)); renderPlan(); renderTable(); };
    $("#plan-clear").onclick = () => { S.plan = []; renderPlan(); renderTable(); };
    $("#plan-copy").onclick = () => {
      const L = ["order,kiln_id,lat,lon,state,category,technology,expected_pm25_t_yr,pop_2km,recommended_action,reasons"];
      S.plan.forEach((i, j) => { const k = S.K[i]; L.push([j + 1, k.id, k.lat, k.lon, `"${k.state || ""}"`, `"${S.meta.categories[k.cat]}"`, k.pred, k.E, k.pop2, `"${ACTION[k.cat]}"`, `"${(k.why || "").replace(/"/g, "'")}"`].join(",")); });
      showCopy("Inspection plan (CSV)", L.join("\n"), "Paste into Excel or save as a .csv file.");
    };
    $("#plan-sheet").onclick = () => {
      $("#modal-body").innerHTML = `<h3>Field sheets: ${S.plan.length} kilns</h3><p class="muted">Use your browser's print (Ctrl+P) to print or save as PDF.</p>` +
        S.plan.map((i, j) => { const k = S.K[i]; return `<div class="sheet"><b>${j + 1}. ${esc(k.id)}</b> · ${esc(k.state || "")} ·
          <span class="chip" style="background:${CAT_COL[k.cat]}">${esc(S.meta.categories[k.cat])}</span>
          <div class="d-kv" style="margin-top:6px"><span>Coordinates</span><span>${k.lat.toFixed(5)}, ${k.lon.toFixed(5)}</span>
          <span>Technology (model)</span><span>${esc(k.pred)} ${pct(k["p" + k.pred])}</span><span>People within 2 km</span><span>${fmt(k.pop2)}</span></div>
          <div><a href="https://www.google.com/maps?q=${k.lat},${k.lon}" target="_blank" rel="noopener">Open in Google Maps ↗</a></div>
          <div class="action" style="margin-top:6px"><b>Action:</b> ${ACTION[k.cat]}</div>
          <ul class="why-list">${(k.why || "").split("; ").filter(Boolean).map((w) => `<li>${esc(w)}</li>`).join("")}</ul></div>`; }).join("");
      $("#modal").hidden = false;
    };
    // state chart
    const by = {};
    S.K.forEach((k) => { if (!k.state) return; by[k.state] = by[k.state] || [0, 0]; if (k.cat <= 1) by[k.state][0]++; if (k.cat === 2 || k.cat === 3) by[k.state][1]++; });
    const top = Object.entries(by).sort((a, b) => b[1][0] - a[1][0]).slice(0, 12);
    Charts.bars($("#c-statechart"), top.map((t) => t[0]), [{ name: "High + critical", color: "#f97316", values: top.map((t) => t[1][0]) },
      { name: "Verification + moderate", color: "#38bdf8", values: top.map((t) => t[1][1]) }], { rotate: true, height: 240,
      onClick: (lab) => { const full = top.find((t) => t[0].startsWith(lab.replace("…", "")))?.[0] || lab; $("#c-state").value = full; CMD.page = 0; renderTable(); } });
    const q = new URLSearchParams(location.search).get("kiln");
    if (q) { const i = S.K.findIndex((k) => k.id === q); if (i >= 0) selectRow(i); }
    renderPlan();
  }

  /* ------------------------------------------------------------------ 01 Intelligence */
  let intelDone = false;
  function renderIntel() {
    if (!S.K.length) return;
    const K = S.K, M = S.meta, c = M.counts.byCategory;
    const model = K.filter((k) => k.probSrc === "model");
    const verify = K.filter((k) => k.unc === "high").length;
    $("#intel-kpis").innerHTML = [
      ["Kilns mapped", fmt(K.length), "inside India", "model"],
      ["High priority + critical", fmt((c[M.categories[0]] || 0) + (c[M.categories[1]] || 0)), "P(top 10%) ≥ 50%", "model"],
      ["Hotspot cells (FDR 5%)", fmt(M.counts.hotspotCells), "~11 km grid, Gi*", "model"],
      ["Need technology verification", fmt(verify), model.length ? "uncertain classification" : "classifier not trained yet", "model"],
      ["CPCB stations", fmt(M.counts.stations), "latest snapshot", "observed"],
    ].map(([l, v, d, p]) => `<div class="kpi"><div class="l">${l} ${prov(p)}</div><div class="v">${v}</div><div class="d">${d}</div></div>`).join("");
    const useLabel = $("#intel-useLabel").checked;
    const tc = TECH.map((t) => K.filter((k) => (useLabel ? k.label : k.pred) === t).length);
    Charts.donut($("#ch-tech"), TECH.map((t, i) => ({ label: t, value: tc[i], color: TECH_COL[t] })), { center: fmt(K.length) });
    if (model.length) Charts.histogram($("#ch-conf"), model.map((k) => Math.max(k.pCFCBK || 0, k.pFCBK || 0, k.pZigzag || 0)), { lo: 0.33, hi: 1, bins: 14, name: "kilns" });
    else $("#ch-conf").innerHTML = '<p class="muted">The classifier has not been trained yet, so the app is showing dataset labels. Run the classifier step, then the risk steps and the export again.</p>';
    const by = {};
    K.forEach((k) => { if (!k.state) return; by[k.state] = by[k.state] || [0, 0]; if (k.cat <= 1) by[k.state][0]++; else if (k.cat <= 3) by[k.state][1]++; });
    const top = Object.entries(by).sort((a, b) => b[1][0] + b[1][1] - a[1][0] - a[1][1]).slice(0, 10);
    Charts.bars($("#ch-state"), top.map((t) => t[0]), [{ name: "High + critical", color: "#f97316", values: top.map((t) => t[1][0]) },
      { name: "Verification + moderate", color: "#38bdf8", values: top.map((t) => t[1][1]) }], { rotate: true, height: 250 });
    const step = Math.max(1, Math.floor(K.length / 4000));
    const pts = []; for (let i = 0; i < K.length; i += step) if (K[i].pop2 > 0 && K[i].Rmean != null) pts.push({ x: K[i].pop2, y: K[i].Rmean, color: CAT_COL[K[i].cat ?? 5], i });
    Charts.scatter($("#ch-scatter"), pts, { logx: true, xlabel: "people within 2 km (log scale)", ylo: 0, yhi: 1, onClick: (p) => openKiln(p.i) });
    // model performance
    let h = "";
    const det = M.models && M.models.detection;
    if (det) {
      const b = det.box_metrics, g = det.kiln_level;
      h += `<h4>Detection: YOLO11-OBB on the spatially held-out test set ${prov("model")}</h4><table class="tbl"><tr><th></th><th>Precision</th><th>Recall</th><th>mAP50</th><th>mAP50-95</th></tr>`;
      if (b) {
        h += `<tr><td>Boxes, all classes</td><td class="n">${fmt(b.precision, 3)}</td><td class="n">${fmt(b.recall, 3)}</td><td class="n">${fmt(b.mAP50, 3)}</td><td class="n">${fmt(b.mAP50_95, 3)}</td></tr>`;
        Object.entries(b.per_class_mAP50_95 || {}).forEach(([cl, v]) => (h += `<tr><td class="muted">${cl}</td><td></td><td></td><td></td><td class="n">${fmt(v, 3)}</td></tr>`));
      }
      h += "</table>";
      if (g) h += `<p>Kiln level (match within ${g.radius_m} m, ${fmt(g.n_gt)} test kilns): precision <b class="num">${fmt(g.precision, 3)}</b>, recall <b class="num">${fmt(g.recall, 3)}</b>,
        F1 <b class="num">${fmt(g.f1, 3)}</b>, median location error <b class="num">${fmt(g.median_loc_error_m, 1)} m</b>, correct technology for <b class="num">${pct(g.class_accuracy_on_matched, 1)}</b> of matched kilns.</p>`;
    }
    const clf = M.models && M.models.classifier;
    if (clf && Object.keys(clf).length) {
      const order = ["cnn", "cnn_frozen", "cnn_temporal", "cnn_gat", "cnn_temporal_gat", "full_xattn"].filter((e) => clf[e] && clf[e].test);
      h += `<h4>Technology classifier: ablation on the test set ${prov("model")}</h4><table class="tbl"><tr><th>Experiment</th><th>Macro-F1</th><th>Accuracy</th>${TECH.map((t) => `<th>F1 ${t}</th>`).join("")}<th>ECE</th><th>Brier</th><th>NLL</th><th>AURC</th><th>Coverage @5% risk</th></tr>` +
        order.map((e) => { const t = clf[e].test; return `<tr class="${e === "full_xattn" ? "hl" : ""}"><td>${e}</td><td class="n">${fmt(t.macro_f1, 3)}</td><td class="n">${fmt(t.accuracy, 3)}</td>${TECH.map((c2) => `<td class="n">${fmt(t.per_class[c2].f1, 3)}</td>`).join("")}<td class="n">${fmt(t.ece, 3)}</td><td class="n">${fmt(t.brier, 3)}</td><td class="n">${fmt(t.nll, 3)}</td><td class="n">${fmt(t.aurc, 3)}</td><td class="n">${pct(t.selective && t.selective.coverage, 1)}</td></tr>`; }).join("") + "</table>";
      const att = clf.full_xattn && clf.full_xattn.mean_modality_attention_test;
      if (att) h += `<p>How much the fused model relied on each evidence type (mean cross-attention, test): ${Object.entries(att).map(([k, v]) => `${k} <b class="num">${pct(v)}</b>`).join(" · ")}</p>`;
    } else h += `<p class="muted">Classifier results will appear here after the classifier step has run.</p>`;
    const mc = M.monteCarlo;
    if (mc) h += `<h4>Ranking stability (Monte Carlo, ${fmt(mc.n_simulations || mc.n_sims)} simulations)</h4><p>Mean Spearman correlation with the deterministic ranking <b class="num">${fmt(mc.mean_spearman_vs_base, 3)}</b>
      (5th percentile ${fmt(mc.p05_spearman, 3)}); top-${fmt(mc.top_n)} overlap <b class="num">${pct(mc.mean_top_set_overlap, 1)}</b>.</p>`;
    $("#intel-models").innerHTML = h;
    const ts = M.dataTimestamps || {};
    $("#intel-sources").innerHTML = `<div class="srcs">
      <div class="src"><b>SentinelKilnDB ${prov("model")}</b><small>Sentinel-2 tiles + oriented boxes; detector training and kiln locations. ${esc(ts.sentinelkilndb || "")}</small></div>
      <div class="src"><b>APAD inventory ${prov("inventory")}</b><small>Kiln inventory + emission estimates (per technology, not per kiln). ${esc(ts.apad || "")}</small></div>
      <div class="src"><b>WorldPop ${prov("inventory")}</b><small>Gridded population, used as an exposure indicator, not dose. ${esc(ts.worldpop || "")}</small></div>
      <div class="src"><b>CPCB ${prov("observed")}</b><small>Ambient monitors, latest snapshot ${ts.cpcbLatestReading ? new Date(ts.cpcbLatestReading).toLocaleString() : "—"}. Never attributed to kilns.</small></div>
      <div class="src"><b>Simulator ${prov("scenario")}</b><small>Hypothetical what-if results from user assumptions. Not forecasts.</small></div>
      <div class="src"><b>Class probabilities</b><small>${Object.entries(M.classProbabilitySource || {}).map(([k, v]) => `${esc(k)}: ${fmt(v)}`).join(" · ")}</small></div></div>`;
    const ef = M.emissionFactors;
    $("#intel-ef").innerHTML = ef ? `<table class="tbl"><tr><th>Technology</th><th>PM2.5 t/yr per kiln</th><th>Uncertainty (CV)</th><th>Source</th></tr>${TECH.map((t) =>
      `<tr><td>${t}</td><td class="n">${fmt(ef.ef[t], 2)}</td><td class="n">${fmt(ef.cv[t], 2)}</td><td class="${/ASSUMPTION/.test(ef.notes[t]) ? "up" : "muted"}">${esc(ef.notes[t])}</td></tr>`).join("")}</table>
      <p class="muted">Fuel scenario: ${esc(ef.fuel_scenario)}. Weights: emissions ${pct(M.weights.emissions)} · exposure ${pct(M.weights.exposure)} · density ${pct(M.weights.density)}.</p>` : "";
    provTitles();
    if (!intelDone) { $("#intel-useLabel").onchange = renderIntel; intelDone = true; }
  }

  /* ------------------------------------------------------------------ live refresh */
  /** Ambient context per kiln from the current station list (nearest station with a PM2.5 reading). */
  function updateKilnContext() {
    const st = S.stations.filter((s) => s.readings && s.readings["PM2.5"] != null);
    if (!st.length) return;
    const la = st.map((s) => s.lat), lo = st.map((s) => s.lon), cl = st.map((s) => Math.cos((s.lat * Math.PI) / 180));
    for (const k of S.K) {
      let best = -1, bd = Infinity;
      const c = Math.cos((k.lat * Math.PI) / 180);
      for (let j = 0; j < st.length; j++) {
        const dy = k.lat - la[j], dx = (k.lon - lo[j]) * (c + cl[j]) / 2;
        const d = dy * dy + dx * dx;
        if (d < bd) { bd = d; best = j; }
      }
      k.stn = st[best].station; k.stnKm = GeoEngine.haversine(k.lat, k.lon, la[best], lo[best]) / 1000;
      k.stnPm25 = st[best].readings["PM2.5"];
    }
  }
  function toast(t) {
    const d = document.createElement("div"); d.className = "toast"; d.textContent = t; document.body.appendChild(d);
    setTimeout(() => d.remove(), 5000);
  }
  async function reloadStations(announce) {
    const old = new Map(S.stations.map((s) => [s.station, s.readings && s.readings["PM2.5"]]));
    const [st, meta] = await Promise.all([getJSON("stations.json", true), getJSON("meta.json", true)]);
    S.stations = st; S.meta.dataTimestamps = meta.dataTimestamps; S.meta.counts.stations = meta.counts.stations;
    const changed = st.filter((s) => old.has(s.station) && old.get(s.station) !== (s.readings && s.readings["PM2.5"])).length;
    updateKilnContext(); stamps(); refreshMainMap();
    const o = S.open;
    if (o && !$("#drawer").hidden) {
      if (o.kind === "kiln") openKiln(o.i, o.sv);
      else if (o.kind === "cell") openCell(o.i);
      else { const j = S.stations.findIndex((s) => s.station === o.name); if (j >= 0) openStation(j); }
    }
    if (announce) toast(`CPCB snapshot updated: ${st.length} stations, ${changed} with new PM2.5 readings`);
  }
  function liveText(s) {
    const t = (x) => (x ? new Date(x).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "—");
    const el = $("#live"), tx = $("#live-t");
    el.classList.toggle("on", !s.error); el.classList.toggle("err", !!s.error);
    tx.textContent = s.fetching ? "LIVE · fetching…" : `LIVE · fetched ${t(s.lastFetch)} · next ${t(s.nextFetch)}`;
    el.title = (s.error ? s.error + "\n" : "") + `Latest CPCB reading ${s.lastReading ? new Date(s.lastReading).toLocaleString() : "—"}. ` +
      `CPCB publishes hourly; the server fetches every ${s.everyMin} min. Kiln data change only when the pipeline is re-run.`;
  }
  async function pollLive() {
    try {
      const r = await fetch("api/status", { cache: "no-store" });
      if (!r.ok) throw 0;
      const s = await r.json();
      S.live = true; liveText(s);
      if (s.lastFetch && s.lastFetch !== S.lastFetch) { const first = S.lastFetch === undefined; S.lastFetch = s.lastFetch; await reloadStations(!first); }
    } catch {
      S.live = false; $("#live-t").textContent = "STATIC SNAPSHOT"; $("#live").className = "live";
      $("#live").title = "Started without the live server. Run: python scripts\\live_server.py";
    }
  }
  async function refreshLive() {
    const b = $("#btn-refresh");
    b.textContent = "⟳ Refreshing…"; b.disabled = true;
    try {
      if (S.live) {
        $("#live-t").textContent = "LIVE · fetching…";
        const s = await (await fetch("api/refresh", { method: "POST", cache: "no-store" })).json();
        liveText(s); S.lastFetch = s.lastFetch; await reloadStations(true);
        b.textContent = s.error ? "⟳ " + (s.hasKey ? "Fetch failed" : "No API key") : "⟳ Updated " + new Date().toLocaleTimeString();
      } else { await reloadStations(false); b.textContent = "⟳ Reloaded snapshot (static mode)"; }
    } catch (e) { b.textContent = "⟳ Refresh failed"; }
    b.disabled = false;
  }

  /* ------------------------------------------------------------------ 05 Live monitoring (simulated) */
  const LV_COL = ["#ef4444", "#f97316", "#eab308", "#475569", "#1e293b"];
  const LIVE = { sim: null, playing: true, timer: 0, last: null };
  const ambientOf = (i) => S.K[i].stnPm25 ?? null;
  function liveSim() {
    if (!LIVE.sim) {
      LIVE.sim = new LiveSimAPI.LiveSim(S.K, { start: Date.now() });
      for (let j = 0; j < 12; j++) LIVE.last = LIVE.sim.step(5, ambientOf); // one hour of warm-up
    }
    return LIVE.sim;
  }
  function liveTick() {
    if (!LIVE.playing) return;
    LIVE.last = liveSim().step(+$("#lv-speed").value, ambientOf);
    if (location.hash === "#live") renderLive();
    if (S.open && S.open.kind === "kiln" && !$("#drawer").hidden) drawKilnLive();
  }
  function lvl(l) { return `<span class="lvl" style="background:${LV_COL[l]};${l >= 3 ? "color:#e2e8f0" : ""}">${LiveSimAPI.LEVELS[l]}</span>`; }
  function drawKilnLive() {
    const el = $("#d-live"); if (!el || !S.open || S.open.kind !== "kiln") return;
    const sim = liveSim(), i = S.open.i, amb = ambientOf(i), b = sim.breakdown(i, amb);
    const h = sim.history(i).filter((v) => !Number.isNaN(v)), base = sim.base[i];
    const W = 330, H = 70, mx = Math.max(base * 2.2, ...h) || 1;
    const X = (j) => (j / Math.max(1, h.length - 1)) * W, Y = (v) => H - 4 - (v / mx) * (H - 10);
    const cols = ["#f472b6", "#c084fc", "#a78bfa", "#60a5fa", "#4ade80"];
    el.innerHTML = `<div class="d-kv">
        <span>Status</span><span>${esc(sim.status(i))}</span>
        <span>Emission rate now</span><span>${fmt(sim.rate[i], 2)} kg/h <span class="muted">(expected ${fmt(base, 2)})</span></span>
        <span>1-hour mean vs expected</span><span>${sim.ratio1h[i].toFixed(2)}×</span>
        <span>Monitoring urgency</span><span>${lvl(sim.level[i])} ${fmt(sim.U[i], 0)}/100</span></div>
      <div class="ubar">${Object.values(b).map((v, j) => `<div style="width:${v}%;background:${cols[j]}" title="${Object.keys(b)[j]} ${v.toFixed(1)}"></div>`).join("")}</div>
      <div class="cmp">${Object.entries(b).map(([k, v], j) => `<span style="color:${cols[j]}">■</span> ${k} ${v.toFixed(0)}`).join(" · ")}</div>
      <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:${H}px"><line x1="0" x2="${W}" y1="${Y(base)}" y2="${Y(base)}" stroke="#64748b" stroke-dasharray="4 3"/>
        <polyline fill="none" stroke="#f0abfc" stroke-width="1.8" points="${h.map((v, j) => X(j) + "," + Y(v)).join(" ")}"/></svg>
      <div class="muted" style="font-size:11px">Last ${h.length} simulated steps; dashed line = expected rate (annual estimate ÷ ${LiveSimAPI.OP_DAYS} firing days). Simulated stream for prototyping, not a measurement.</div>`;
  }
  function renderLive() {
    const sim = liveSim(), s = LIVE.last, m = S.maps["#map-live"];
    if (!s) return;
    $("#lv-clock").textContent = new Date(s.t).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    $("#lv-kpis").innerHTML = [
      ["Kilns firing", fmt(s.firing), `of ${fmt(S.K.length)}`],
      ["Live emission", fmt(s.tph, 2) + " t/h", "PM2.5, all kilns"],
      ["Combustion episodes", fmt(s.episodes), "running now"],
      ["Immediate", fmt(s.counts[0]), "urgency ≥ 70"], ["High", fmt(s.counts[1]), "urgency 50–69"], ["Elevated", fmt(s.counts[2]), "urgency 30–49"],
    ].map(([l, v, d], j) => `<div class="kpi"${j >= 3 ? ` style="border-color:${LV_COL[j - 3]}"` : ""}><div class="l">${l} ${prov("simulated")}</div><div class="v">${v}</div><div class="d">${d}</div></div>`).join("");
    // map
    const col = Int8Array.from(sim.level);
    if (!m.layers.points) m.setPoints("points", { lat: Float64Array.from(S.K, (k) => k.lat), lon: Float64Array.from(S.K, (k) => k.lon), color: col,
      palette: LV_COL, drawOrder: [4, 3, 2, 1, 0], outline: "rgba(10,18,32,.8)", radius: (z) => (z < 6 ? 1.8 : z < 8 ? 2.6 : z < 11 ? 3.8 : 6) });
    else m.updatePointStyle("points", col);
    $("#lv-legend").innerHTML = `<b>Monitoring urgency</b> ${prov("simulated")}` + LiveSimAPI.LEVELS.map((t, j) => `<div><i style="background:${LV_COL[j]}"></i>${t}</div>`).join("");
    // chart
    const ser = sim.series, W = 400, H = 110, ys = ser.map((x) => x.tph), mx = Math.max(...ys) * 1.1 || 1, mn = Math.min(...ys) * 0.9;
    const X = (j) => 34 + (j / Math.max(1, ser.length - 1)) * (W - 40), Y = (v) => H - 16 - ((v - mn) / (mx - mn || 1)) * (H - 26);
    $("#lv-chart").innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:${H}px"><polyline fill="none" stroke="#f0abfc" stroke-width="2" points="${ser.map((x, j) => X(j) + "," + Y(x.tph)).join(" ")}"/>
      <text x="0" y="12" fill="#94a3b8" font-size="10">${fmt(mx, 1)}</text><text x="0" y="${H - 16}" fill="#94a3b8" font-size="10">${fmt(mn, 1)}</text>
      <text x="34" y="${H - 2}" fill="#94a3b8" font-size="10">${new Date(ser[0].t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</text>
      <text x="${W}" y="${H - 2}" fill="#94a3b8" font-size="10" text-anchor="end">${new Date(s.t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</text></svg>`;
    // top table
    const top = [...sim.U.keys()].filter((i) => sim.level[i] < 4).sort((x, y) => sim.U[y] - sim.U[x]).slice(0, 15);
    $("#lv-top").innerHTML = `<tr><th>Kiln</th><th>Urgency</th><th>Now / expected</th><th>Status</th></tr>` + top.map((i) =>
      `<tr data-i="${i}" style="cursor:pointer"><td>${esc(S.K[i].id)}<br><small class="muted">${esc(S.K[i].state || "")}</small></td><td>${lvl(sim.level[i])} ${fmt(sim.U[i], 0)}</td><td>${sim.ratio1h[i].toFixed(1)}×</td><td>${esc(sim.status(i))}</td></tr>`).join("");
    $$("#lv-top tr[data-i]").forEach((tr) => (tr.onclick = () => liveOpen(+tr.dataset.i)));
    $("#lv-alerts").innerHTML = sim.alerts.slice(0, 40).map((x) => `<div class="a" data-i="${x.i}" style="border-color:${LV_COL[x.level]}">
      ${lvl(x.level)} <b>${esc(S.K[x.i].id)}</b> <small>${new Date(x.t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} · ${esc(S.K[x.i].state || "")}</small><br>${esc(x.reason)}</div>`).join("") || '<div class="muted">No alerts yet.</div>';
    $$("#lv-alerts .a").forEach((d) => (d.onclick = () => liveOpen(+d.dataset.i)));
  }
  function liveOpen(i) { S.maps["#map-live"].flyTo(S.K[i].lat, S.K[i].lon, 11.5); openKiln(i); }
  function initLive() {
    const m = makeMap("#map-live");
    m.onClick = (h) => { if (h && h.layer === "points") openKiln(h.index); };
    $("#lv-play").onclick = () => { LIVE.playing = !LIVE.playing; $("#lv-play").textContent = LIVE.playing ? "❚❚ Pause" : "▶ Play"; };
    $("#lv-reset").onclick = () => { LIVE.sim = null; liveSim(); renderLive(); };
    $("#lv-inject").onclick = () => {
      if (!S.open || S.open.kind !== "kiln") { toast("Open a kiln first (click one on the map), then inject."); return; }
      liveSim().inject(S.open.i); toast(`Combustion episode started at ${S.K[S.open.i].id}: watch its urgency climb.`);
    };
    liveSim();
    LIVE.timer = setInterval(liveTick, 1000);
  }

  /* ------------------------------------------------------------------ init */
  function init() {
    stamps();
    initMap();
    initSim();
    initCommand();
    initLive();
    setBasemap("sat");
    $("#drawer-x").onclick = () => { $("#drawer").hidden = true; Object.values(S.maps).forEach((m) => { m.setHighlight(null); m.setFocus(null); }); };
    $("#drawer-body").addEventListener("click", (e) => {
      const t = e.target.closest(".lnk"); if (!t) return;
      e.preventDefault();
      if (t.dataset.kiln != null) { const j = +t.dataset.kiln; openKiln(j); Object.values(S.maps).forEach((mm) => mm.zoom >= 9 && mm.flyTo(S.K[j].lat, S.K[j].lon)); }
      else if (t.dataset.st != null) { const j = +t.dataset.st; openStation(j); }
      else if (t.dataset.cell != null) openCell(+t.dataset.cell);
    });
    $("#modal-x").onclick = () => ($("#modal").hidden = true);
    $("#modal").onclick = (e) => { if (e.target.id === "modal") $("#modal").hidden = true; };
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") { $("#drawer").hidden = true; $("#modal").hidden = true; Object.values(S.maps).forEach((m) => m.setFocus(null)); } });
    $("#btn-refresh").onclick = refreshLive;
    updateKilnContext();
    pollLive(); setInterval(pollLive, 60 * 1000);
    window.addEventListener("hashchange", route);
    route();
    provTitles();
    if (location.search.includes("selftest")) selfTest();
  }

  /* exercised by headless tests: index.html?selftest */
  function selfTest() {
    const out = {};
    try {
      openKiln(0); out.drawer = !$("#drawer").hidden && $("#drawer-body").textContent.includes(S.K[0].id);
      $("#s-conv").value = 50; $("input[value=custom]").checked = true; runSim();
      out.conversionTotalE = [Math.round(S.base.totals.totalE), Math.round(S.scen.totals.totalE)];
      out.changed = S.simDiff.changed;
      SIM.region = { type: "states", states: [S.K.find((k) => k.state).state] }; runSim();
      out.regionKilns = S.scen.totals.inRegion;
      renderTable(); $("#c-addtop").click(); out.plan = S.plan.length;
      $("#c-cat").value = "1"; $("#c-cat").dispatchEvent(new Event("change")); out.filteredHigh = CMD.rows.length;
      out.engine = GeoEngine.selfTest(S.K, S.base).ok;
      const before = LIVE.sim.series.length; liveSim().inject(0); for (let j = 0; j < 12; j++) LIVE.last = LIVE.sim.step(10, ambientOf);
      out.live = { steps: LIVE.sim.series.length - before, kiln0: LiveSimAPI.LEVELS[LIVE.sim.level[0]], firing: LIVE.last.firing };
      out.ok = out.drawer && out.conversionTotalE[1] < out.conversionTotalE[0] && out.plan > 0 && out.engine && out.live.steps === 12;
    } catch (e) { out.error = String(e && e.stack || e); }
    const d = document.createElement("pre"); d.id = "selftest"; d.textContent = JSON.stringify(out); document.body.appendChild(d);
  }
  load();
})();
