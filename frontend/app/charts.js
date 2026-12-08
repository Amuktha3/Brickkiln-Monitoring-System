/* Tiny dependency-free SVG charts. */
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const el = (tag, attrs = {}, parent) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (parent) parent.appendChild(e);
    return e;
  };
  const fmt = (v) => (Math.abs(v) >= 1000 ? (v / 1000).toFixed(v >= 10000 ? 0 : 1) + "k" : +v.toFixed(2) + "");
  function svg(host, w, h) {
    host.innerHTML = "";
    const s = el("svg", { viewBox: `0 0 ${w} ${h}`, width: "100%", class: "gm-chart" }, host);
    return s;
  }
  function tip(node, text) { const t = el("title", {}, node); t.textContent = text; }

  /** Grouped bars: labels[], series [{name, color, values[]}] */
  function bars(host, labels, series, opt = {}) {
    const W = 520, H = opt.height || 230, m = { l: 44, r: 10, t: 24, b: opt.rotate ? 78 : 38 };
    const s = svg(host, W, H);
    const max = Math.max(1, ...series.flatMap((x) => x.values)) * 1.08;
    const iw = W - m.l - m.r, ih = H - m.t - m.b, gw = iw / labels.length, bw = (gw * 0.78) / series.length;
    for (let k = 0; k <= 4; k++) {
      const y = m.t + ih - (ih * k) / 4;
      el("line", { x1: m.l, x2: W - m.r, y1: y, y2: y, class: "grid" }, s);
      el("text", { x: m.l - 6, y: y + 4, class: "axis", "text-anchor": "end" }, s).textContent = fmt((max * k) / 4);
    }
    labels.forEach((lab, i) => {
      series.forEach((ser, j) => {
        const v = ser.values[i], bh = (ih * v) / max;
        const r = el("rect", { x: m.l + i * gw + gw * 0.11 + j * bw, y: m.t + ih - bh, width: bw - 1, height: bh, fill: ser.color, rx: 2 }, s);
        tip(r, `${ser.name}: ${lab} = ${v.toLocaleString()}`);
        if (opt.onClick) { r.style.cursor = "pointer"; r.addEventListener("click", () => opt.onClick(lab)); }
      });
      const tx = m.l + i * gw + gw / 2, ty = H - m.b + 14;
      const t = el("text", { x: tx, y: ty, class: "axis", "text-anchor": opt.rotate ? "end" : "middle",
                             transform: opt.rotate ? `rotate(-35 ${tx} ${ty})` : "" }, s);
      t.textContent = lab.length > 18 ? lab.slice(0, 17) + "…" : lab;
    });
    let lx = m.l;
    series.forEach((ser) => {
      el("rect", { x: lx, y: 6, width: 10, height: 10, fill: ser.color, rx: 2 }, s);
      el("text", { x: lx + 14, y: 15, class: "legend" }, s).textContent = ser.name;
      lx += 22 + ser.name.length * 7;
    });
  }

  /** Donut: items [{label, value, color}] */
  function donut(host, items, opt = {}) {
    const W = 520, H = 220, cx = 110, cy = 110, R = 92, r = 56;
    const s = svg(host, W, H);
    const tot = items.reduce((a, b) => a + b.value, 0) || 1;
    let a0 = -Math.PI / 2;
    items.forEach((it, i) => {
      const a1 = a0 + (2 * Math.PI * it.value) / tot, big = a1 - a0 > Math.PI ? 1 : 0;
      const p = (rad, a) => `${cx + rad * Math.cos(a)} ${cy + rad * Math.sin(a)}`;
      if (it.value > 0) {
        const d = it.value === tot
          ? `M ${p(R, 0)} A ${R} ${R} 0 1 1 ${p(R, Math.PI)} A ${R} ${R} 0 1 1 ${p(R, 0)} M ${p(r, 0)} A ${r} ${r} 0 1 0 ${p(r, Math.PI)} A ${r} ${r} 0 1 0 ${p(r, 0)}`
          : `M ${p(R, a0)} A ${R} ${R} 0 ${big} 1 ${p(R, a1)} L ${p(r, a1)} A ${r} ${r} 0 ${big} 0 ${p(r, a0)} Z`;
        tip(el("path", { d, fill: it.color, "fill-rule": "evenodd" }, s), `${it.label}: ${it.value.toLocaleString()} (${((100 * it.value) / tot).toFixed(1)}%)`);
      }
      el("rect", { x: 240, y: 40 + i * 30, width: 12, height: 12, fill: it.color, rx: 2 }, s);
      el("text", { x: 260, y: 51 + i * 30, class: "legend" }, s).textContent =
        `${it.label}  ${it.value.toLocaleString()}  (${((100 * it.value) / tot).toFixed(1)}%)`;
      a0 = a1;
    });
    el("text", { x: cx, y: cy + 5, class: "donut-c", "text-anchor": "middle" }, s).textContent = opt.center || tot.toLocaleString();
  }

  /** Histogram of values in [lo, hi] */
  function histogram(host, values, opt = {}) {
    const lo = opt.lo ?? 0, hi = opt.hi ?? 1, nb = opt.bins || 20;
    const c = new Array(nb).fill(0);
    for (const v of values) if (v != null && !Number.isNaN(v)) c[Math.min(nb - 1, Math.max(0, Math.floor(((v - lo) / (hi - lo)) * nb)))]++;
    const labels = c.map((_, i) => (lo + ((hi - lo) * i) / nb).toFixed(2));
    bars(host, labels, [{ name: opt.name || "count", color: opt.color || "#22d3ee", values: c }], { height: 220 });
  }

  /** Scatter: points [{x, y, color, i}], log-x optional */
  function scatter(host, pts, opt = {}) {
    const W = 520, H = 260, m = { l: 44, r: 10, t: 12, b: 36 };
    const s = svg(host, W, H);
    const fx = opt.logx ? (v) => Math.log10(Math.max(1, v)) : (v) => v;
    const xs = pts.map((p) => fx(p.x)), ys = pts.map((p) => p.y);
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = opt.ylo ?? Math.min(...ys), y1 = opt.yhi ?? Math.max(...ys);
    const X = (v) => m.l + ((fx(v) - x0) / (x1 - x0 || 1)) * (W - m.l - m.r);
    const Y = (v) => m.t + (1 - (v - y0) / (y1 - y0 || 1)) * (H - m.t - m.b);
    for (let k = 0; k <= 4; k++) {
      const y = m.t + ((H - m.t - m.b) * k) / 4;
      el("line", { x1: m.l, x2: W - m.r, y1: y, y2: y, class: "grid" }, s);
      el("text", { x: m.l - 6, y: y + 4, class: "axis", "text-anchor": "end" }, s).textContent = (y1 - ((y1 - y0) * k) / 4).toFixed(2);
    }
    for (let k = Math.ceil(x0); k <= x1; k++) {
      const x = m.l + ((k - x0) / (x1 - x0 || 1)) * (W - m.l - m.r);
      el("text", { x, y: H - 18, class: "axis", "text-anchor": "middle" }, s).textContent = opt.logx ? fmt(Math.pow(10, k)) : k;
    }
    el("text", { x: W / 2, y: H - 3, class: "axis", "text-anchor": "middle" }, s).textContent = opt.xlabel || "";
    const g = el("g", {}, s);
    for (const p of pts) {
      const c = el("circle", { cx: X(p.x), cy: Y(p.y), r: 2.2, fill: p.color, "fill-opacity": 0.7 }, g);
      if (opt.onClick) { c.style.cursor = "pointer"; c.addEventListener("click", () => opt.onClick(p)); }
    }
  }

  window.Charts = { bars, donut, histogram, scatter };
})();
