/* Minimal canvas web-map: Web Mercator, pan/zoom, optional XYZ tiles with automatic fallback, vector
   polygons, fast point layer (tens of thousands of points), click/hover hit-testing. No dependencies. */
(function () {
  "use strict";
  const TILE = 256;
  const toMx = (lon) => (lon + 180) / 360;
  const toMy = (lat) => {
    const s = Math.sin((Math.max(-85, Math.min(85, lat)) * Math.PI) / 180);
    return 0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI);
  };
  const fromMx = (x) => x * 360 - 180;
  const fromMy = (y) => (Math.atan(Math.sinh(Math.PI * (1 - 2 * y))) * 180) / Math.PI;

  class MapView {
    constructor(el, opts = {}) {
      this.el = el;
      this.opts = opts;
      el.classList.add("gm-map");
      this.canvas = document.createElement("canvas");
      el.appendChild(this.canvas);
      this.ctx = this.canvas.getContext("2d");
      this.center = { lat: 26.5, lon: 82 };
      this.zoom = 5.3;
      this.layers = { states: null, polys: null, clusters: null, points: null, stations: null, region: null, highlight: null };
      this.tileUrl = null;
      this.tiles = new Map();
      this.tileErrors = 0;
      this.tileOk = 0;
      this._raf = 0;
      this._anim = null;
      this._bind();
      this._controls();
      new ResizeObserver(() => this.resize()).observe(el);
      this.resize();
    }

    /* ---------- projection */
    get scale() { return TILE * Math.pow(2, this.zoom); }
    worldTopLeft() {
      const s = this.scale;
      return { x: toMx(this.center.lon) * s - this.w / 2, y: toMy(this.center.lat) * s - this.h / 2 };
    }
    toScreen(mx, my) {
      const s = this.scale, tl = this._tl;
      return [mx * s - tl.x, my * s - tl.y];
    }
    toLatLon(px, py) {
      const s = this.scale, tl = this.worldTopLeft();
      return { lat: fromMy((py + tl.y) / s), lon: fromMx((px + tl.x) / s) };
    }
    bounds() {
      const a = this.toLatLon(0, 0), b = this.toLatLon(this.w, this.h);
      return { n: a.lat, w: a.lon, s: b.lat, e: b.lon };
    }

    resize() {
      const r = this.el.getBoundingClientRect();
      this.w = Math.max(10, r.width); this.h = Math.max(10, r.height);
      this.dpr = window.devicePixelRatio || 1;
      this.canvas.width = this.w * this.dpr; this.canvas.height = this.h * this.dpr;
      this.canvas.style.width = this.w + "px"; this.canvas.style.height = this.h + "px";
      this.redraw();
    }

    /* ---------- interaction */
    _bind() {
      const c = this.canvas;
      let drag = null, moved = false;
      c.addEventListener("pointerdown", (e) => {
        drag = { x: e.clientX, y: e.clientY, c: { ...this.center } }; moved = false;
        c.setPointerCapture(e.pointerId);
        if (this.onPointerDown && this.onPointerDown(this._evt(e))) drag = null;
      });
      c.addEventListener("pointermove", (e) => {
        if (drag) {
          const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
          if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
          const s = this.scale;
          this.center = { lon: fromMx(toMx(drag.c.lon) - dx / s), lat: fromMy(toMy(drag.c.lat) - dy / s) };
          this.redraw();
        } else if (this.onHover) this.onHover(this.hit(this._evt(e)), this._evt(e));
      });
      c.addEventListener("pointerup", (e) => {
        if (drag && !moved && this.onClick) this.onClick(this.hit(this._evt(e)), this._evt(e));
        drag = null;
      });
      c.addEventListener("wheel", (e) => {
        e.preventDefault();
        this.zoomAround(this._evt(e), e.deltaY < 0 ? 0.5 : -0.5);
      }, { passive: false });
      c.addEventListener("dblclick", (e) => this.zoomAround(this._evt(e), 1));
    }
    _evt(e) {
      const r = this.canvas.getBoundingClientRect();
      const x = e.clientX - r.left, y = e.clientY - r.top;
      return { x, y, ...this.toLatLon(x, y) };
    }
    zoomAround(p, dz) {
      const z = Math.max(3, Math.min(17, this.zoom + dz));
      const before = this.toLatLon(p.x, p.y);
      this.zoom = z;
      const s = this.scale, tl = this.worldTopLeft();
      const ax = toMx(before.lon) * s - tl.x, ay = toMy(before.lat) * s - tl.y;
      this.center = { lon: fromMx((toMx(this.center.lon) * s + ax - p.x) / s), lat: fromMy((toMy(this.center.lat) * s + ay - p.y) / s) };
      this.redraw();
    }
    flyTo(lat, lon, zoom, ms = 700) {
      const a = { ...this.center, z: this.zoom }, b = { lat, lon, z: zoom ?? this.zoom };
      const t0 = performance.now();
      cancelAnimationFrame(this._anim);
      const step = (t) => {
        const k = Math.min(1, (t - t0) / ms), e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
        this.center = { lat: a.lat + (b.lat - a.lat) * e, lon: a.lon + (b.lon - a.lon) * e };
        this.zoom = a.z + (b.z - a.z) * e;
        this.redraw();
        if (k < 1) this._anim = requestAnimationFrame(step);
      };
      this._anim = requestAnimationFrame(step);
    }
    _controls() {
      const box = document.createElement("div");
      box.className = "gm-zoom";
      box.innerHTML = '<button title="Zoom in">+</button><button title="Zoom out">&minus;</button><button title="Reset view">&#8962;</button>';
      const [zin, zout, home] = box.querySelectorAll("button");
      zin.onclick = () => this.zoomAround({ x: this.w / 2, y: this.h / 2 }, 1);
      zout.onclick = () => this.zoomAround({ x: this.w / 2, y: this.h / 2 }, -1);
      home.onclick = () => this.flyTo(26.5, 82, 5.3);
      this.el.appendChild(box);
      this.attr = document.createElement("div");
      this.attr.className = "gm-attr";
      this.el.appendChild(this.attr);
    }

    /* ---------- layers */
    setTiles(url, attribution) {
      this.tileUrl = url; this.tiles.clear(); this.tileErrors = 0; this.tileOk = 0;
      this.attr.textContent = url ? attribution || "" : "Boundaries: geoBoundaries (CC BY 4.0)";
      this.redraw();
    }
    /** polygons: [{rings:[[lon,lat],...]..., fill, stroke, data}] */
    setPolygons(name, feats) {
      this.layers[name] = feats ? feats.map((f) => ({
        ...f,
        mrings: f.rings.map((r) => r.map(([lon, lat]) => [toMx(lon), toMy(lat)])),
        bbox: (() => { let a = 1, b = 1, c = 0, d = 0; for (const r of f.rings) for (const [lon, lat] of r) {
          const x = toMx(lon), y = toMy(lat); a = Math.min(a, x); b = Math.min(b, y); c = Math.max(c, x); d = Math.max(d, y); }
          return [a, b, c, d]; })(),
      })) : null;
      this.redraw();
    }
    /** points: {lat:Float64Array, lon:Float64Array, color: index array, palette: [css], radius, shape, visible: Uint8Array} */
    setPoints(name, pts) {
      if (pts) { pts.mx = Float64Array.from(pts.lon, toMx); pts.my = Float64Array.from(pts.lat, toMy); }
      this.layers[name] = pts;
      this.redraw();
    }
    updatePointStyle(name, color, visible) {
      const L = this.layers[name]; if (!L) return;
      if (color) L.color = color; if (visible) L.visible = visible;
      this.redraw();
    }
    setHighlight(lat, lon) { this.layers.highlight = lat == null ? null : { mx: toMx(lon), my: toMy(lat) }; this.redraw(); }
    setRegionShape(shape) { this.layers.region = shape; this.redraw(); }
    /** linked-context overlay: {center:{lat,lon}, rings:[{km,label}], links:[{lat,lon,color,label}], marks:[{lat,lon}], cell:{s,w,n,e,label}} */
    setFocus(f) { this.layers.focus = f || null; this.redraw(); }

    hit(p, layerOrder = ["stations", "points", "clusters"]) {
      this._tl = this.worldTopLeft();
      for (const name of layerOrder) {
        const L = this.layers[name]; if (!L) continue;
        let best = -1, bd = (L.hitRadius || 8) ** 2;
        for (let i = 0; i < L.mx.length; i++) {
          if (L.visible && !L.visible[i]) continue;
          const [x, y] = this.toScreen(L.mx[i], L.my[i]);
          const d = (x - p.x) ** 2 + (y - p.y) ** 2;
          if (d < bd) { bd = d; best = i; }
        }
        if (best >= 0) return { layer: name, index: best };
      }
      if (this.layers.polys) {
        const mx = toMx(p.lon), my = toMy(p.lat);
        for (let i = this.layers.polys.length - 1; i >= 0; i--) {
          const f = this.layers.polys[i];
          if (mx < f.bbox[0] || mx > f.bbox[2] || my < f.bbox[1] || my > f.bbox[3]) continue;
          if (f.mrings.some((r) => inside(mx, my, r))) return { layer: "polys", index: i };
        }
      }
      return null;
    }

    /* ---------- drawing */
    redraw() {
      if (this._raf) return;
      this._raf = requestAnimationFrame(() => { this._raf = 0; this.draw(); });
    }
    draw() {
      const ctx = this.ctx, dpr = this.dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = this.opts.background || "#0a1020";
      ctx.fillRect(0, 0, this.w, this.h);
      this._tl = this.worldTopLeft();
      if (this.tileUrl) this.drawTiles();
      this.drawPolys(this.layers.states, true);
      this.drawPolys(this.layers.polys, false);
      this.drawRegion();
      this.drawPoints(this.layers.zones);
      this.drawPoints(this.layers.clusters);
      this.drawPoints(this.layers.points);
      this.drawPoints(this.layers.stations);
      this.drawFocus();
      const h = this.layers.highlight;
      if (h) {
        const [x, y] = this.toScreen(h.mx, h.my);
        ctx.strokeStyle = "#fff"; ctx.lineWidth = 2.5;
        ctx.beginPath(); ctx.arc(x, y, 11, 0, 7); ctx.stroke();
        ctx.strokeStyle = "#22d3ee"; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(x, y, 16, 0, 7); ctx.stroke();
      }
      if (this.onDraw) this.onDraw();
    }
    drawTiles() {
      const z = Math.max(0, Math.min(18, Math.round(this.zoom)));
      const f = Math.pow(2, this.zoom - z), ts = TILE * f, n = Math.pow(2, z);
      const tl = this._tl;
      const x0 = Math.floor(tl.x / ts), y0 = Math.floor(tl.y / ts);
      const x1 = Math.floor((tl.x + this.w) / ts), y1 = Math.floor((tl.y + this.h) / ts);
      for (let ty = y0; ty <= y1; ty++) for (let tx = x0; tx <= x1; tx++) {
        if (ty < 0 || ty >= n) continue;
        const wx = ((tx % n) + n) % n, key = `${z}/${wx}/${ty}`;
        let img = this.tiles.get(key);
        if (!img) {
          img = new Image(); img.crossOrigin = "anonymous";
          img.onload = () => { this.tileOk++; this.redraw(); };
          img.onerror = () => {
            this.tileErrors++;
            if (this.tileErrors > 6 && this.tileOk === 0) { this.tileUrl = null; if (this.onTilesFailed) this.onTilesFailed(); }
          };
          img.src = this.tileUrl.replace("{z}", z).replace("{x}", wx).replace("{y}", ty);
          this.tiles.set(key, img);
          if (this.tiles.size > 600) this.tiles.delete(this.tiles.keys().next().value);
        }
        if (img.complete && img.naturalWidth) this.ctx.drawImage(img, tx * ts - tl.x, ty * ts - tl.y, ts + 0.5, ts + 0.5);
      }
    }
    drawPolys(L, isBase) {
      if (!L) return;
      const ctx = this.ctx, s = this.scale, tl = this._tl;
      const vb = [tl.x / s, tl.y / s, (tl.x + this.w) / s, (tl.y + this.h) / s];
      for (const f of L) {
        if (f.bbox[2] < vb[0] || f.bbox[0] > vb[2] || f.bbox[3] < vb[1] || f.bbox[1] > vb[3]) continue;
        if (f.hidden) continue;
        ctx.beginPath();
        for (const r of f.mrings) {
          r.forEach(([x, y], j) => { const px = x * s - tl.x, py = y * s - tl.y; j ? ctx.lineTo(px, py) : ctx.moveTo(px, py); });
          ctx.closePath();
        }
        if (f.fill) { ctx.fillStyle = f.fill; ctx.fill(isBase ? "nonzero" : "evenodd"); }
        if (f.stroke) { ctx.strokeStyle = f.stroke; ctx.lineWidth = f.lineWidth || 1; ctx.stroke(); }
      }
      if (isBase && this.zoom >= 5.5) {
        ctx.font = "11px Inter, sans-serif"; ctx.fillStyle = "rgba(148,163,184,.75)"; ctx.textAlign = "center";
        for (const f of L) {
          if (!f.label || f.bbox[2] < vb[0] || f.bbox[0] > vb[2] || f.bbox[3] < vb[1] || f.bbox[1] > vb[3]) continue;
          const area = (f.bbox[2] - f.bbox[0]) * s;
          if (area < 60) continue;
          ctx.fillText(f.label, ((f.bbox[0] + f.bbox[2]) / 2) * s - tl.x, ((f.bbox[1] + f.bbox[3]) / 2) * s - tl.y);
        }
      }
    }
    drawRegion() {
      const R = this.layers.region; if (!R) return;
      const ctx = this.ctx;
      ctx.save(); ctx.setLineDash([6, 4]); ctx.strokeStyle = "#f59e0b"; ctx.lineWidth = 2; ctx.fillStyle = "rgba(245,158,11,.08)";
      if (R.type === "rect") {
        const [x0, y0] = this.toScreen(toMx(R.w), toMy(R.n)), [x1, y1] = this.toScreen(toMx(R.e), toMy(R.s));
        ctx.fillRect(x0, y0, x1 - x0, y1 - y0); ctx.strokeRect(x0, y0, x1 - x0, y1 - y0);
      } else if (R.type === "circle") {
        const [x, y] = this.toScreen(toMx(R.lon), toMy(R.lat));
        const [, y2] = this.toScreen(toMx(R.lon), toMy(R.lat + R.km / 111));
        ctx.beginPath(); ctx.arc(x, y, Math.abs(y - y2), 0, 7); ctx.fill(); ctx.stroke();
      }
      ctx.restore();
    }
    drawFocus() {
      const F = this.layers.focus; if (!F) return;
      const ctx = this.ctx, P = (lat, lon) => this.toScreen(toMx(lon), toMy(lat));
      ctx.save(); ctx.font = "600 11px Inter, sans-serif";
      const label = (t, x, y, col) => {
        const w = ctx.measureText(t).width + 8;
        ctx.fillStyle = "rgba(10,16,32,.85)"; ctx.fillRect(x - w / 2, y - 8, w, 16);
        ctx.fillStyle = col; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(t, x, y);
      };
      if (F.cell) {
        const [x0, y0] = P(F.cell.n, F.cell.w), [x1, y1] = P(F.cell.s, F.cell.e);
        ctx.fillStyle = "rgba(34,211,238,.10)"; ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
        ctx.strokeStyle = "#22d3ee"; ctx.lineWidth = 2; ctx.strokeRect(x0, y0, x1 - x0, y1 - y0);
        if (F.cell.label && x1 - x0 > 60) label(F.cell.label, (x0 + x1) / 2, y0 + 12, "#67e8f9");
      }
      for (const l of F.links || []) {
        const [a, b] = P(F.center.lat, F.center.lon), [c, d] = P(l.lat, l.lon);
        ctx.setLineDash([5, 4]); ctx.strokeStyle = l.color || "#a3e635"; ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.moveTo(a, b); ctx.lineTo(c, d); ctx.stroke(); ctx.setLineDash([]);
        if (l.label && Math.hypot(c - a, d - b) > 70) label(l.label, (a + c) / 2, (b + d) / 2, l.color || "#a3e635");
      }
      if (F.center) {
        const [x, y] = P(F.center.lat, F.center.lon);
        for (const r of F.rings || []) {
          const [, y2] = P(F.center.lat + r.km / 111.32, F.center.lon), rad = Math.abs(y - y2);
          if (rad < 6) continue;
          ctx.setLineDash([3, 4]); ctx.strokeStyle = "rgba(250,204,21,.85)"; ctx.lineWidth = 1.4;
          ctx.beginPath(); ctx.arc(x, y, rad, 0, 7); ctx.stroke(); ctx.setLineDash([]);
          if (rad > 28 && r.label) label(r.label, x, y - rad, "#fde68a");
        }
      }
      ctx.strokeStyle = "#f472b6"; ctx.lineWidth = 1.8;
      for (const k of F.marks || []) { const [x, y] = P(k.lat, k.lon); ctx.beginPath(); ctx.arc(x, y, 7, 0, 7); ctx.stroke(); }
      ctx.restore();
    }
    drawPoints(L) {
      if (!L) return;
      const ctx = this.ctx, s = this.scale, tl = this._tl, W = this.w, H = this.h;
      const r = typeof L.radius === "function" ? L.radius(this.zoom) : L.radius || 3;
      const groups = L.palette.map(() => []);
      for (let i = 0; i < L.mx.length; i++) {
        if (L.visible && !L.visible[i]) continue;
        const x = L.mx[i] * s - tl.x, y = L.my[i] * s - tl.y;
        if (x < -r || y < -r || x > W + r || y > H + r) continue;
        const c = L.color[i];
        if (c >= 0) groups[c].push(x, y);
      }
      const order = L.drawOrder || L.palette.map((_, i) => i);
      for (const g of order) {
        const a = groups[g]; if (!a || !a.length) continue;
        ctx.fillStyle = L.palette[g];
        ctx.beginPath();
        if (L.shape === "square" || r <= 2) {
          for (let j = 0; j < a.length; j += 2) ctx.rect(a[j] - r, a[j + 1] - r, 2 * r, 2 * r);
        } else {
          for (let j = 0; j < a.length; j += 2) { ctx.moveTo(a[j] + r, a[j + 1]); ctx.arc(a[j], a[j + 1], r, 0, 6.2832); }
        }
        ctx.fill();
        if (L.outline && r > 2.5) { ctx.strokeStyle = L.outline; ctx.lineWidth = 0.8; ctx.stroke(); }
      }
    }
  }

  function inside(x, y, ring) {
    let c = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [xi, yi] = ring[i], [xj, yj] = ring[j];
      if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) c = !c;
    }
    return c;
  }

  window.MapView = MapView;
})();
