/* GeoM-KIN live emission simulator (SIMULATED data, not measurements).
 *
 * Every kiln gets a synthetic real-time PM2.5 emission rate built from its own annual estimate E (t/yr):
 *   expected rate  r0 = E * 1000 / (OP_DAYS * 24)               kg/h while the kiln is firing
 *   live rate      r  = r0 * diurnal(hour) * noise(AR1) * episode
 * Episodes (poor combustion / black smoke) start at a technology-dependent rate and last 30-240 min.
 * Kilns follow the brick season (fire Nov-Jun, mostly idle in the monsoon) and have random maintenance stops.
 *
 * Monitoring urgency (0-100) combines what is happening now with who would be affected:
 *   45 * live excess   (1-h mean rate / expected, 1.2x -> 0, 3.2x+ -> 1)
 *   10 * persistence   (minutes the excess has lasted, saturates at 2 h)
 *   20 * static risk   (pipeline baseline risk score R)
 *   15 * exposure      (percentile of people within 2 km)
 *   10 * ambient       (nearest CPCB station PM2.5 / 150)
 * Levels: Immediate >= 70, High >= 50, Elevated >= 30, Normal; idle kilns are capped at Normal.
 */
(function (root) {
  "use strict";
  const OP_DAYS = 180;
  const EPISODE_PER_HOUR = { CFCBK: 0.004, FCBK: 0.02, Zigzag: 0.008 };
  const LEVELS = ["Immediate", "High", "Elevated", "Normal", "Idle"];
  const HIST = 72;

  function rng(seed) {
    let a = seed >>> 0;
    return () => { a = (a + 0x6d2b79f5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  }
  const clamp = (x, a, b) => (x < a ? a : x > b ? b : x);
  const inSeason = (d) => { const m = d.getMonth(); return m >= 10 || m <= 5; }; // Nov..Jun

  class LiveSim {
    constructor(K, opts = {}) {
      const n = (this.n = K.length);
      this.K = K;
      this.rand = rng(opts.seed || 20261208);
      this.t = new Date(opts.start || Date.now());
      this.base = new Float32Array(n);
      this.epRate = new Float32Array(n);
      this.on = new Uint8Array(n);
      this.stopLeft = new Float32Array(n);   // maintenance minutes left
      this.epLeft = new Float32Array(n);     // episode minutes left
      this.epSev = new Float32Array(n);
      this.z = new Float32Array(n);          // AR(1) noise state
      this.rate = new Float32Array(n);       // kg/h now
      this.ratio1h = new Float32Array(n);    // EWMA of rate / expected
      this.excessMin = new Float32Array(n);  // minutes with ratio1h > 1.5
      this.U = new Float32Array(n);
      this.level = new Uint8Array(n);
      this.hist = new Float32Array(n * HIST).fill(NaN);
      this.histPos = 0;
      this.static = new Float32Array(n);
      this.expo = new Float32Array(n);
      this.alerts = [];
      this.series = [];
      // exposure percentile (people within 2 km)
      const idx = [...K.keys()].filter((i) => K[i].pop2 != null).sort((a, b) => K[a].pop2 - K[b].pop2);
      idx.forEach((i, r) => (this.expo[i] = (r + 1) / idx.length));
      for (let i = 0; i < n; i++) {
        const k = K[i];
        this.base[i] = ((k.E || 0) * 1000) / (OP_DAYS * 24);
        this.epRate[i] = (EPISODE_PER_HOUR[k.pred] ?? 0.01) * (k.unc === "high" ? 1.4 : 1);
        this.static[i] = clamp(k.Rbase ?? k.Rmean ?? 0.5, 0, 1);
        this.on[i] = 1; this.ratio1h[i] = 1;
      }
      this.season = inSeason(this.t);
      if (!this.season) for (let i = 0; i < n; i++) this.on[i] = this.rand() < 0.05 ? 1 : 0;
    }

    /** gauss via Box-Muller */
    g() { const u = this.rand() || 1e-9, v = this.rand(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(6.2832 * v); }

    /** Advance the simulation by dtMin simulated minutes. ambient(i) -> PM2.5 near kiln i (or null). */
    step(dtMin, ambient) {
      const n = this.n, h = dtMin / 60, R = this.rand;
      this.t = new Date(this.t.getTime() + dtMin * 60000);
      const hour = this.t.getHours() + this.t.getMinutes() / 60;
      const diurnal = 1 + 0.12 * Math.sin((2 * Math.PI * (hour - 9)) / 24);
      const season = inSeason(this.t);
      if (season !== this.season) { this.season = season; for (let i = 0; i < n; i++) this.on[i] = season ? 1 : R() < 0.05 ? 1 : 0; }
      const a = 1 - Math.exp(-dtMin / 60), rho = Math.exp(-dtMin / 30);
      let firing = 0, episodes = 0, total = 0;
      const counts = [0, 0, 0, 0, 0];
      for (let i = 0; i < n; i++) {
        const prev = this.level[i];
        // maintenance stops
        if (this.stopLeft[i] > 0) { this.stopLeft[i] -= dtMin; if (this.stopLeft[i] <= 0 && (season || R() < 0.05)) this.on[i] = 1; }
        else if (this.on[i] && R() < 0.0015 * h) { this.on[i] = 0; this.stopLeft[i] = 360 + R() * 2520; this.epLeft[i] = 0; }
        // combustion episodes
        if (this.epLeft[i] > 0) this.epLeft[i] -= dtMin;
        else if (this.on[i] && R() < this.epRate[i] * h) { this.epLeft[i] = 30 + R() * 210; this.epSev[i] = clamp(Math.exp(0.9 + 0.35 * this.g()), 1.6, 6); }
        const ep = this.epLeft[i] > 0;
        this.z[i] = rho * this.z[i] + Math.sqrt(1 - rho * rho) * this.g();
        const r = this.on[i] ? this.base[i] * diurnal * Math.exp(0.15 * this.z[i]) * (ep ? this.epSev[i] : 1) : 0;
        this.rate[i] = r;
        const ratio = this.base[i] > 0 ? r / this.base[i] : 0;
        this.ratio1h[i] += a * (ratio - this.ratio1h[i]);
        this.excessMin[i] = this.on[i] && this.ratio1h[i] > 1.5 ? this.excessMin[i] + dtMin : 0;
        this.hist[i * HIST + this.histPos] = r;
        // urgency
        const amb = ambient ? ambient(i) : null;
        const excess = this.on[i] ? clamp((this.ratio1h[i] - 1.2) / 2, 0, 1) : 0;
        const pers = clamp(this.excessMin[i] / 120, 0, 1);
        const ctx = 20 * this.static[i] + 15 * this.expo[i] + 10 * (amb == null ? 0.3 : clamp(amb / 150, 0, 1));
        const U = this.on[i] ? 45 * excess + 10 * pers + ctx : 0.4 * ctx;
        this.U[i] = U;
        const lv = !this.on[i] ? 4 : U >= 70 ? 0 : U >= 50 ? 1 : U >= 30 ? 2 : 3;
        this.level[i] = lv; counts[lv]++;
        firing += this.on[i]; episodes += ep ? 1 : 0; total += r;
        if (lv <= 1 && lv < prev) this.alerts.unshift({ t: this.t.getTime(), i, level: lv, U, ratio: this.ratio1h[i], reason: this.reason(i, amb) });
      }
      this.histPos = (this.histPos + 1) % HIST;
      if (this.alerts.length > 200) this.alerts.length = 200;
      const snap = { t: this.t.getTime(), firing, episodes, tph: total / 1000, counts };
      this.series.push(snap); if (this.series.length > 240) this.series.shift();
      return snap;
    }

    reason(i, amb) {
      const k = this.K[i], p = [];
      p.push(`emitting ${this.ratio1h[i].toFixed(1)}× its expected rate (1-h mean)`);
      if (this.excessMin[i] >= 60) p.push(`for ${Math.round(this.excessMin[i])} min`);
      if (this.expo[i] >= 0.8) p.push(`top ${Math.round(100 - 100 * this.expo[i]) || 1}% for nearby population`);
      if (this.static[i] >= 0.8) p.push("already a high-risk kiln");
      if (amb != null && amb >= 90) p.push(`nearby air already at PM2.5 ${Math.round(amb)}`);
      return p.join(", ");
    }

    /** Start a combustion episode at kiln i (demo / what-if). */
    inject(i, sev = 3.5, minutes = 120) { this.on[i] = 1; this.stopLeft[i] = 0; this.epLeft[i] = minutes; this.epSev[i] = sev; }

    history(i) {
      const out = [];
      for (let j = 1; j <= HIST; j++) out.push(this.hist[i * HIST + ((this.histPos + j - 1) % HIST)]);
      return out;
    }
    breakdown(i, amb) {
      const on = !!this.on[i];
      const ex = on ? 45 * clamp((this.ratio1h[i] - 1.2) / 2, 0, 1) : 0, pe = on ? 10 * clamp(this.excessMin[i] / 120, 0, 1) : 0;
      const f = on ? 1 : 0.4;
      return { "Live excess": ex, Persistence: pe, "Static risk": f * 20 * this.static[i], Exposure: f * 15 * this.expo[i],
               Ambient: f * 10 * (amb == null ? 0.3 : clamp(amb / 150, 0, 1)) };
    }
    status(i) { return !this.on[i] ? (this.stopLeft[i] > 0 ? "stopped (maintenance)" : "idle (off-season)") : this.epLeft[i] > 0 ? "combustion episode" : "firing normally"; }
  }

  const api = { LiveSim, LEVELS, HIST, OP_DAYS, EPISODE_PER_HOUR };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.LiveSimAPI = api;
})(typeof window !== "undefined" ? window : globalThis);
