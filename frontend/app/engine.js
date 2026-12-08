/* GeoM-KIN data + scenario engine. Pure functions, no DOM - also runs in Node for tests. */
(function (root) {
  "use strict";
  const CLASSES = ["CFCBK", "FCBK", "Zigzag"];

  /** Columnar kilns.json -> array of objects. */
  function rowsFromColumns(cols) {
    const keys = Object.keys(cols);
    const n = cols[keys[0]].length;
    const out = new Array(n);
    for (let i = 0; i < n; i++) {
      const o = { _i: i };
      for (const k of keys) o[k] = cols[k][i];
      out[i] = o;
    }
    return out;
  }

  /** Percentile rank exactly as the Python pipeline: (#values <= x)/N, null/NaN -> -Infinity. */
  function prank(values) {
    const n = values.length;
    const v = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      const x = values[i];
      v[i] = x === null || x === undefined || Number.isNaN(x) ? -Infinity : x;
    }
    const s = Float64Array.from(v).sort();
    const out = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      let lo = 0, hi = n; // upper bound
      const x = v[i];
      while (lo < hi) { const m = (lo + hi) >> 1; if (s[m] <= x) lo = m + 1; else hi = m; }
      out[i] = lo / n;
    }
    return out;
  }

  function normWeights(w) {
    const t = (w.emissions || 0) + (w.exposure || 0) + (w.density || 0) || 1;
    return { emissions: w.emissions / t, exposure: w.exposure / t, density: w.density / t };
  }

  const R_EARTH = 6371000;
  function haversine(a, b, c, d) {
    const r = Math.PI / 180, dl = (c - a) * r, dn = (d - b) * r;
    const h = Math.sin(dl / 2) ** 2 + Math.cos(a * r) * Math.cos(c * r) * Math.sin(dn / 2) ** 2;
    return 2 * R_EARTH * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  /** Kilns within radiusKm of each kiln among the kept ones (grid index). */
  function densityCounts(K, keep, radiusKm) {
    const cell = radiusKm / 111;
    const grid = new Map();
    const key = (a, b) => a * 100000 + b;
    K.forEach((k, i) => {
      if (!keep[i]) return;
      const gk = key(Math.floor(k.lat / cell), Math.floor(k.lon / cell));
      if (!grid.has(gk)) grid.set(gk, []);
      grid.get(gk).push(i);
    });
    const out = new Float64Array(K.length);
    const rm = radiusKm * 1000;
    K.forEach((k, i) => {
      if (!keep[i]) { out[i] = NaN; return; }
      const gy = Math.floor(k.lat / cell), gx = Math.floor(k.lon / cell);
      let c = 0;
      for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) {
        const arr = grid.get(key(gy + dy, gx + dx));
        if (!arr) continue;
        for (const j of arr) if (j !== i && haversine(k.lat, k.lon, K[j].lat, K[j].lon) <= rm) c++;
      }
      out[i] = c;
    });
    return out;
  }

  const DEFAULTS = { conversionShare: 0, activityFactor: 1, emissionFactorScale: 1, populationFactor: 1,
                     weights: null, removed: null, region: null };

  /** Region test: {type:'all'} | {type:'states', states:[...]} | {type:'cluster', id} | {type:'rect', s,w,n,e} | {type:'circle', lat, lon, km} */
  function inRegion(k, region) {
    if (!region || region.type === "all") return true;
    if (region.type === "states") return region.states.includes(k.state);
    if (region.type === "cluster") return k.cluster === region.id;
    if (region.type === "rect") return k.lat >= region.s && k.lat <= region.n && k.lon >= region.w && k.lon <= region.e;
    if (region.type === "circle") return haversine(k.lat, k.lon, region.lat, region.lon) <= region.km * 1000;
    return true;
  }

  /**
   * Deterministic risk under a scenario. With default params this reproduces the pipeline's R_base.
   * Returns per-kiln arrays and totals.
   */
  function run(K, meta, params) {
    const p = Object.assign({}, DEFAULTS, params || {});
    const ef = meta.emissionFactors.ef;
    const w = normWeights(p.weights || meta.weights);
    const n = K.length;
    const keep = new Uint8Array(n).fill(1);
    if (p.removed) for (let i = 0; i < n; i++) if (p.removed.has(K[i].id)) keep[i] = 0;
    const E = new Float64Array(n), P = new Float64Array(n), inR = new Uint8Array(n);
    const pF2 = new Float64Array(n), pZ2 = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      const k = K[i];
      const r = inRegion(k, p.region);
      inR[i] = r ? 1 : 0;
      let pC = k.pCFCBK || 0, pF = k.pFCBK || 0, pZ = k.pZigzag || 0;
      if (r && p.conversionShare) { pZ += p.conversionShare * pF; pF *= 1 - p.conversionShare; }
      pF2[i] = pF; pZ2[i] = pZ;
      let e = (pC * ef.CFCBK + pF * ef.FCBK + pZ * ef.Zigzag) * p.emissionFactorScale;
      if (r) e *= p.activityFactor;
      E[i] = keep[i] ? e : NaN;
      const pop = k.pop2 == null ? 0 : k.pop2;
      P[i] = keep[i] ? pop * (r ? p.populationFactor : 1) : NaN;
    }
    let D;
    if (p.removed && p.removed.size) D = densityCounts(K, keep, meta.densityRadiusKm || 2);
    else { D = new Float64Array(n); for (let i = 0; i < n; i++) D[i] = K[i].D == null ? NaN : K[i].D; }
    // ranks only among kept kilns
    const idx = []; for (let i = 0; i < n; i++) if (keep[i]) idx.push(i);
    const pick = (arr) => idx.map((i) => arr[i]);
    const rE = prank(pick(E)), rP = prank(pick(P)), rD = prank(pick(D));
    const R = new Float64Array(n).fill(NaN);
    idx.forEach((i, j) => { R[i] = w.emissions * rE[j] + w.exposure * rP[j] + w.density * rD[j]; });
    // scenario classification (deterministic)
    const order = idx.slice().sort((a, b) => R[b] - R[a]);
    const rank = new Int32Array(n).fill(0);
    order.forEach((i, r) => { rank[i] = r + 1; });
    const m = idx.length;
    const top = Math.max(1, Math.round((meta.topFraction || 0.1) * m));
    const mod = Math.max(top, Math.round(0.3 * m));
    const risk = new Array(n), cat = new Int8Array(n).fill(-1);
    const CATMAP = { "high,high": 0, "high,low": 1, "moderate,high": 2, "moderate,low": 3, "low,high": 4, "low,low": 5 };
    for (const i of idx) {
      risk[i] = rank[i] <= top ? "high" : rank[i] <= mod ? "moderate" : "low";
      cat[i] = CATMAP[risk[i] + "," + (K[i].unc === "high" ? "high" : "low")];
    }
    let totE = 0; for (const i of idx) totE += E[i];
    const counts = [0, 0, 0, 0, 0, 0]; for (const i of idx) counts[cat[i]]++;
    let popHigh = 0; for (const i of idx) if (risk[i] === "high") popHigh += P[i];
    return { E, P, D, R, rank, risk, cat, inRegion: inR, keep, pFCBK: pF2, pZigzag: pZ2,
             totals: { kilns: m, inRegion: inR.reduce((a, b) => a + b, 0), totalE: totE, counts, popNearHigh: popHigh } };
  }

  /** Compare scenario to baseline run. */
  function diff(base, scen, K) {
    const out = [];
    let changed = 0;
    for (let i = 0; i < K.length; i++) {
      if (!scen.keep[i]) continue;
      const dR = scen.R[i] - base.R[i], dRank = base.rank[i] - scen.rank[i];
      if (scen.cat[i] !== base.cat[i]) changed++;
      out.push({ i, dR, dRank });
    }
    out.sort((a, b) => b.dR - a.dR);
    return { changed, up: out.slice(0, 10), down: out.slice(-10).reverse(), all: out };
  }

  /** Self-test: baseline engine vs exported Rbase. */
  function selfTest(K, base) {
    let maxErr = 0, n = 0;
    for (let i = 0; i < K.length; i++) {
      if (K[i].Rbase == null || Number.isNaN(base.R[i])) continue;
      maxErr = Math.max(maxErr, Math.abs(base.R[i] - K[i].Rbase)); n++;
    }
    return { ok: maxErr < 0.002, maxErr, n };
  }

  const api = { CLASSES, rowsFromColumns, prank, run, diff, selfTest, haversine, inRegion, densityCounts };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.GeoEngine = api;
})(typeof window !== "undefined" ? window : globalThis);
