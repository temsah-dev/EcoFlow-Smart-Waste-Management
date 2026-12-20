/**
 * ============================================================================
 *  ECOFLOW — PROCEDURAL TEXTURE LIBRARY (offline, canvas-generated)
 * ============================================================================
 *  Every surface gets subtle variation: nothing is perfectly smooth or clean.
 *  All textures are generated once at startup and cached. Resolution scales
 *  with the quality tier (see EcoTex.setResolutionScale).
 */
(function () {
  const THREE = window.THREE;
  const cache = new Map();
  let resScale = 1;

  // ---------- deterministic value noise / fBm ----------
  function hash(x, y, seed) {
    let h = (x * 374761393 + y * 668265263 + seed * 2147483647) | 0;
    h = (h ^ (h >>> 13)) * 1274126177;
    return ((h ^ (h >>> 16)) >>> 0) / 4294967295;
  }
  function vnoise(x, y, seed, period) {
    const xi = Math.floor(x), yi = Math.floor(y);
    const xf = x - xi, yf = y - yi;
    const u = xf * xf * (3 - 2 * xf), v = yf * yf * (3 - 2 * yf);
    const p = period || 1e9;
    const a = hash(((xi % p) + p) % p, ((yi % p) + p) % p, seed);
    const b = hash((((xi + 1) % p) + p) % p, ((yi % p) + p) % p, seed);
    const c = hash(((xi % p) + p) % p, (((yi + 1) % p) + p) % p, seed);
    const d = hash((((xi + 1) % p) + p) % p, (((yi + 1) % p) + p) % p, seed);
    return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v;
  }
  // tileable fBm over [0,size)
  function fbm(x, y, size, baseFreq, octaves, seed) {
    let amp = 0.5, sum = 0, norm = 0, f = baseFreq;
    for (let o = 0; o < octaves; o++) {
      sum += amp * vnoise((x / size) * f, (y / size) * f, seed + o * 17, f);
      norm += amp; amp *= 0.5; f *= 2;
    }
    return sum / norm;
  }

  function makeCanvas(w, h) {
    const c = document.createElement("canvas");
    c.width = Math.max(4, Math.round(w)); c.height = Math.max(4, Math.round(h));
    return c;
  }
  function toTexture(canvas, { srgb = true, repeat = null, aniso = 4 } = {}) {
    const t = new THREE.CanvasTexture(canvas);
    if (srgb) t.colorSpace = THREE.SRGBColorSpace;
    t.anisotropy = aniso;
    if (repeat) { t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(repeat[0], repeat[1]); }
    t.needsUpdate = true;
    return t;
  }
  function memo(key, fn) {
    const k = key + "@" + resScale;
    if (!cache.has(k)) cache.set(k, fn());
    return cache.get(k);
  }

  // Height field -> tangent-space normal map
  function heightToNormal(heights, w, h, strength) {
    const c = makeCanvas(w, h);
    const ctx = c.getContext("2d");
    const img = ctx.createImageData(w, h);
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const l = heights[y * w + ((x - 1 + w) % w)], r = heights[y * w + ((x + 1) % w)];
        const u = heights[((y - 1 + h) % h) * w + x], d = heights[((y + 1) % h) * w + x];
        let nx = (l - r) * strength, ny = (u - d) * strength, nz = 1;
        const len = Math.hypot(nx, ny, nz);
        nx /= len; ny /= len; nz /= len;
        const i = (y * w + x) * 4;
        img.data[i] = (nx * 0.5 + 0.5) * 255;
        img.data[i + 1] = (ny * 0.5 + 0.5) * 255;
        img.data[i + 2] = (nz * 0.5 + 0.5) * 255;
        img.data[i + 3] = 255;
      }
    }
    ctx.putImageData(img, 0, 0);
    return c;
  }

  // ==========================================================================
  //  CARDBOARD (matte black painted corrugated board, as in proto_front.jpg)
  //  UVs: one face = 0..1. Flutes run vertically (photo shows vertical ridges).
  // ==========================================================================
  function cardboard(kind = "black") {
    return memo("cardboard-" + kind, () => {
      const S = Math.round(512 * resScale);
      const flutes = 46; // ~8 mm pitch on a 0.38 m face (approx. from photo)
      const heights = new Float32Array(S * S);
      const col = makeCanvas(S, S), rough = makeCanvas(S, S);
      const cctx = col.getContext("2d"), rctx = rough.getContext("2d");
      const cimg = cctx.createImageData(S, S), rimg = rctx.createImageData(S, S);
      const base = kind === "kraft" ? [150, 108, 66] : [20, 20, 21];
      for (let y = 0; y < S; y++) {
        for (let x = 0; x < S; x++) {
          const n = fbm(x, y, S, 6, 4, kind === "kraft" ? 11 : 3);
          const fine = fbm(x, y, S, 48, 2, 7);
          const wobble = (fbm(x, y, S, 3, 2, 21) - 0.5) * 0.9;
          const ridge = Math.pow(0.5 + 0.5 * Math.sin(((x / S) * flutes + wobble) * Math.PI * 2), 1.6);
          heights[y * S + x] = ridge * 0.85 + n * 0.35 + fine * 0.15;
          // edge wear: borders of each face are scuffed lighter
          const ex = Math.min(x, S - 1 - x) / S, ey = Math.min(y, S - 1 - y) / S;
          const edge = Math.min(ex, ey);
          const wearNoise = fbm(x, y, S, 24, 3, 31);
          const wear = Math.max(0, 1 - edge / 0.018) * (wearNoise > 0.42 ? 1 : 0.25);
          const i = (y * S + x) * 4;
          const tone = (n - 0.5) * (kind === "kraft" ? 26 : 9) + (ridge - 0.5) * (kind === "kraft" ? 10 : 4) + (fine - 0.5) * 5;
          const wl = kind === "kraft" ? wear * 30 : wear * 34;
          cimg.data[i] = Math.max(0, Math.min(255, base[0] + tone + wl));
          cimg.data[i + 1] = Math.max(0, Math.min(255, base[1] + tone + wl * 0.98));
          cimg.data[i + 2] = Math.max(0, Math.min(255, base[2] + tone + wl * 0.95));
          cimg.data[i + 3] = 255;
          // roughness 0.85 - 0.95 (G channel), worn edges slightly rougher
          const r = 0.86 + n * 0.07 + wear * 0.03;
          rimg.data[i] = 0; rimg.data[i + 1] = r * 255; rimg.data[i + 2] = 0; rimg.data[i + 3] = 255;
        }
      }
      cctx.putImageData(cimg, 0, 0);
      rctx.putImageData(rimg, 0, 0);
      return {
        map: toTexture(col),
        roughnessMap: toTexture(rough, { srgb: false }),
        normalMap: toTexture(heightToNormal(heights, S, S, 2.2), { srgb: false })
      };
    });
  }

  // Black PVC tape (seams): low-ish roughness, slight wrinkles
  function tape() {
    return memo("tape", () => {
      const W = Math.round(256 * resScale), H = Math.round(64 * resScale);
      const heights = new Float32Array(W * H);
      const rough = makeCanvas(W, H), rctx = rough.getContext("2d"), rimg = rctx.createImageData(W, H);
      for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
        const n = fbm(x, y, W, 10, 3, 41);
        const wr = Math.pow(Math.abs(Math.sin((x / W) * 9 + n * 4)), 8);
        heights[y * W + x] = n * 0.5 + wr * 0.4;
        const i = (y * W + x) * 4;
        rimg.data[i + 1] = (0.42 + n * 0.12) * 255; rimg.data[i + 3] = 255;
      }
      rctx.putImageData(rimg, 0, 0);
      return { roughnessMap: toTexture(rough, { srgb: false }), normalMap: toTexture(heightToNormal(heights, W, H, 1.5), { srgb: false }) };
    });
  }

  // ==========================================================================
  //  LIGHT WOOD DESK (matches the pale laminate desk in the photos)
  // ==========================================================================
  function woodDesk() {
    return memo("wood", () => {
      const S = Math.round(1024 * resScale);
      const col = makeCanvas(S, S), rough = makeCanvas(S, S);
      const cctx = col.getContext("2d"), rctx = rough.getContext("2d");
      const cimg = cctx.createImageData(S, S), rimg = rctx.createImageData(S, S);
      const heights = new Float32Array(S * S);
      for (let y = 0; y < S; y++) {
        for (let x = 0; x < S; x++) {
          const warp = fbm(x, y, S, 3, 3, 5) * 6;
          const grain = 0.5 + 0.5 * Math.sin((y / S) * 140 + warp * 2.2 + fbm(x, y, S, 24, 2, 9) * 1.5);
          const fine = fbm(x, y, S, 96, 2, 13);
          const blotch = fbm(x, y, S, 4, 3, 17);
          const g = Math.pow(grain, 3);
          const i = (y * S + x) * 4;
          // pale oak/birch laminate (~#d9cbb2)
          cimg.data[i] = 216 - g * 20 - (blotch - 0.5) * 16 - fine * 6;
          cimg.data[i + 1] = 202 - g * 22 - (blotch - 0.5) * 14 - fine * 6;
          cimg.data[i + 2] = 176 - g * 26 - (blotch - 0.5) * 10 - fine * 6;
          cimg.data[i + 3] = 255;
          const r = 0.5 + g * 0.08 + fine * 0.1 + (blotch - 0.5) * 0.08;
          rimg.data[i + 1] = r * 255; rimg.data[i + 3] = 255;
          heights[y * S + x] = g * 0.3 + fine * 0.2;
        }
      }
      cctx.putImageData(cimg, 0, 0); rctx.putImageData(rimg, 0, 0);
      return {
        map: toTexture(col, { repeat: [1, 1], aniso: 8 }),
        roughnessMap: toTexture(rough, { srgb: false, repeat: [1, 1], aniso: 8 }),
        normalMap: toTexture(heightToNormal(heights, S, S, 0.6), { srgb: false, repeat: [1, 1], aniso: 8 })
      };
    });
  }

  // Soft contact-shadow blob (baked, cheap; used on every tier)
  function contactShadow() {
    return memo("contact", () => {
      const S = 256, c = makeCanvas(S, S), ctx = c.getContext("2d");
      const g = ctx.createRadialGradient(S / 2, S / 2, S * 0.08, S / 2, S / 2, S * 0.5);
      g.addColorStop(0, "rgba(0,0,0,0.85)");
      g.addColorStop(0.45, "rgba(0,0,0,0.45)");
      g.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = g; ctx.fillRect(0, 0, S, S);
      return toTexture(c, { srgb: false });
    });
  }

  // Generic micro-variation roughness map for plastics / metals
  function microRoughness(seed, base, range, stretch = 1) {
    return memo(`micro-${seed}-${base}-${range}-${stretch}`, () => {
      const S = Math.round(256 * resScale), c = makeCanvas(S, S), ctx = c.getContext("2d"), img = ctx.createImageData(S, S);
      for (let y = 0; y < S; y++) for (let x = 0; x < S; x++) {
        const n = stretch > 1
          ? fbm(x, y * stretch, S, 64, 2, seed) * 0.7 + fbm(x, y, S, 8, 2, seed + 3) * 0.3 // brushed
          : fbm(x, y, S, 16, 3, seed);
        const i = (y * S + x) * 4;
        img.data[i + 1] = Math.max(0, Math.min(1, base + (n - 0.5) * range)) * 255; img.data[i + 3] = 255;
      }
      ctx.putImageData(img, 0, 0);
      return toTexture(c, { srgb: false, repeat: [1, 1] });
    });
  }

  // ==========================================================================
  //  PCBs: color + ORM (G = roughness, B = metalness) so copper pads glint
  // ==========================================================================
  function pcb(kind) {
    return memo("pcb-" + kind, () => {
      const spec = {
        uno:    { w: 686, h: 534, mask: "#0e7f8c", silk: "#f2f6f6", title: "UNO", sub: "ARDUINO" },
        hcsr04: { w: 450, h: 200, mask: "#1f5aa6", silk: "#eef3fa", title: "HC-SR04", sub: "" },
        lcd:    { w: 800, h: 360, mask: "#1d6b33", silk: "#e9f2ea", title: "1602A", sub: "" },
        i2c:    { w: 420, h: 190, mask: "#14161a", silk: "#d9dde3", title: "I2C", sub: "PCF8574" },
        pi:     { w: 850, h: 560, mask: "#127a3a", silk: "#f1f5f1", title: "Raspberry Pi 4 Model B", sub: "" },
        pca:    { w: 620, h: 250, mask: "#1f4fa0", silk: "#eef3fa", title: "PCA9685 16-CH PWM", sub: "" }
      }[kind];
      const k = resScale < 1 ? 0.6 : 1;
      const W = Math.round(spec.w * k), H = Math.round(spec.h * k);
      const col = makeCanvas(W, H), orm = makeCanvas(W, H);
      const c = col.getContext("2d"), o = orm.getContext("2d");
      c.scale(k, k); o.scale(k, k);
      c.fillStyle = spec.mask; c.fillRect(0, 0, spec.w, spec.h);
      o.fillStyle = "rgb(0,115,0)"; o.fillRect(0, 0, spec.w, spec.h); // soldermask rough ~0.45, non-metal
      // traces (slightly lighter mask over copper)
      c.strokeStyle = "rgba(255,255,255,0.10)"; c.lineWidth = 3;
      let s = 7;
      const rnd = () => (s = (s * 16807) % 2147483647) / 2147483647;
      for (let i = 0; i < 70; i++) {
        c.beginPath();
        let x = rnd() * spec.w, y = rnd() * spec.h; c.moveTo(x, y);
        for (let j = 0; j < 3; j++) { if (rnd() > 0.5) x += (rnd() - 0.5) * 220; else y += (rnd() - 0.5) * 160; c.lineTo(x, y); }
        c.stroke();
      }
      // copper/gold pads & vias
      const pad = (x, y, r) => {
        c.fillStyle = "#c9a35a"; c.beginPath(); c.arc(x, y, r, 0, Math.PI * 2); c.fill();
        o.fillStyle = "rgb(0,60,255)"; o.beginPath(); o.arc(x, y, r, 0, Math.PI * 2); o.fill();
      };
      for (let i = 0; i < 90; i++) pad(rnd() * spec.w, rnd() * spec.h, 3 + rnd() * 2);
      // mounting holes
      [[0.06, 0.08], [0.94, 0.1], [0.06, 0.9], [0.92, 0.9]].forEach(([u, v]) => pad(u * spec.w, v * spec.h, 14));
      // silkscreen
      c.fillStyle = spec.silk; c.strokeStyle = spec.silk;
      c.font = `700 ${Math.round(spec.h * 0.16)}px system-ui, sans-serif`;
      c.textAlign = "center";
      c.fillText(spec.title, spec.w * 0.55, spec.h * 0.56);
      if (spec.sub) { c.font = `600 ${Math.round(spec.h * 0.07)}px system-ui, sans-serif`; c.fillText(spec.sub, spec.w * 0.55, spec.h * 0.66); }
      c.lineWidth = 2; c.strokeRect(spec.w * 0.3, spec.h * 0.38, spec.w * 0.5, spec.h * 0.34);
      if (kind === "uno") {
        c.font = "600 18px monospace"; c.textAlign = "left";
        "AREF GND 13 12 ~11 ~10 ~9 8".split(" ").forEach((t, i) => c.fillText(t, 170 + i * 52, 70));
        "7 ~6 ~5 4 ~3 2 TX RX".split(" ").forEach((t, i) => c.fillText(t, 360 + i * 38, 100));
        "IOREF RESET 3.3V 5V GND GND VIN".split(" ").forEach((t, i) => c.fillText(t, 180 + i * 46, 470));
        "A0 A1 A2 A3 A4 A5".split(" ").forEach((t, i) => c.fillText(t, 520 + i * 26, 470));
        c.fillText("ON", 600, 200); c.fillText("L", 230, 150); c.fillText("TX", 230, 180); c.fillText("RX", 230, 205);
      }
      if (kind === "hcsr04") {
        c.font = "700 22px monospace"; c.fillText("T", spec.w * 0.22, spec.h * 0.92); c.fillText("R", spec.w * 0.78, spec.h * 0.92);
        c.font = "600 16px monospace"; c.fillText("Vcc Trig Echo Gnd", spec.w * 0.5, spec.h * 0.2);
      }
      return { map: toTexture(col), orm: toTexture(orm, { srgb: false }) };
    });
  }

  // Printed component label (servo stickers etc.)
  function label(text, sub, bg, fg, w = 512, h = 160) {
    return memo(`label-${text}-${sub}-${bg}`, () => {
      const c = makeCanvas(w, h), ctx = c.getContext("2d");
      ctx.fillStyle = bg; ctx.fillRect(0, 0, w, h);
      ctx.fillStyle = fg; ctx.textAlign = "center";
      ctx.font = `800 ${Math.round(h * 0.38)}px system-ui, sans-serif`;
      ctx.fillText(text, w / 2, h * 0.52);
      if (sub) { ctx.font = `600 ${Math.round(h * 0.18)}px system-ui, sans-serif`; ctx.fillText(sub, w / 2, h * 0.82); }
      return toTexture(c);
    });
  }

  // ==========================================================================
  //  LCD 1602 — dot-matrix emissive texture (16x2 cells of 5x8 dots)
  // ==========================================================================
  function createLCD() {
    const COLS = 16, ROWS = 2, CW = 6, CH = 9;          // cell incl. 1-dot gap
    const DOT = 8;                                        // px per dot in final texture
    const W = COLS * CW * DOT + DOT * 2, H = ROWS * CH * DOT + DOT * 2;
    const canvas = makeCanvas(W, H), ctx = canvas.getContext("2d");
    const glyph = makeCanvas(CW * COLS, CH * ROWS), gctx = glyph.getContext("2d", { willReadFrequently: true });
    const tex = toTexture(canvas);
    tex.magFilter = THREE.LinearFilter;
    function draw(line1, line2) {
      // glyph raster (1 px = 1 LCD dot)
      gctx.clearRect(0, 0, glyph.width, glyph.height);
      gctx.fillStyle = "#fff"; gctx.textBaseline = "top"; gctx.font = "bold 8px monospace";
      [line1, line2].forEach((ln, r) => {
        const s = (ln || "").toUpperCase().padEnd(COLS).slice(0, COLS);
        for (let i = 0; i < COLS; i++) gctx.fillText(s[i], i * CW, r * CH);
      });
      const px = gctx.getImageData(0, 0, glyph.width, glyph.height).data;
      // backlight
      const g = ctx.createLinearGradient(0, 0, 0, H);
      g.addColorStop(0, "#2a6cf0"); g.addColorStop(1, "#1d56d6");
      ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
      for (let r = 0; r < ROWS; r++) for (let cI = 0; cI < COLS; cI++) {
        for (let dy = 0; dy < 8; dy++) for (let dx = 0; dx < 5; dx++) {
          const gx = cI * CW + dx, gy = r * CH + dy;
          const on = px[(gy * glyph.width + gx) * 4 + 3] > 110;
          ctx.fillStyle = on ? "rgba(236,244,255,0.98)" : "rgba(60,120,255,0.55)"; // unlit dots faintly visible
          ctx.fillRect(DOT + gx * DOT + 1, DOT + gy * DOT + 1, DOT - 2, DOT - 2);
        }
      }
      // faint scanlines / pixel grid
      ctx.fillStyle = "rgba(0,0,40,0.10)";
      for (let y = 0; y < H; y += 2) ctx.fillRect(0, y, W, 1);
      tex.needsUpdate = true;
    }
    draw("ECOFLOW READY", "ENTER PHONE NO.");
    return { texture: tex, draw };
  }

  // 3.5" colour display for the CONCEPT head (illustrative UI, no numbers)
  function createConceptDisplay() {
    const W = 480, H = 320, canvas = makeCanvas(W, H), ctx = canvas.getContext("2d");
    const tex = toTexture(canvas);
    function draw(title, sub) {
      ctx.fillStyle = "#0e1714"; ctx.fillRect(0, 0, W, H);
      ctx.fillStyle = "#1f9d6a"; ctx.fillRect(0, 0, W, 46);
      ctx.fillStyle = "#fff"; ctx.font = "700 24px system-ui, sans-serif"; ctx.fillText("EcoFlow", 18, 32);
      ctx.font = "600 15px system-ui, sans-serif"; ctx.textAlign = "right"; ctx.fillText("CONCEPT UI", W - 16, 30); ctx.textAlign = "left";
      ctx.fillStyle = "#e8f5ef"; ctx.font = "700 34px system-ui, sans-serif"; ctx.fillText((title || "").slice(0, 18), 22, 130);
      ctx.fillStyle = "#9cc9b6"; ctx.font = "500 22px system-ui, sans-serif"; ctx.fillText((sub || "").slice(0, 28), 22, 172);
      const cols = ["#2f7fc1", "#c98a1b", "#2e9e6a", "#8a5cc7"], names = ["PAPER", "METAL", "PLASTIC", "OTHER"];
      cols.forEach((cc, i) => {
        ctx.fillStyle = cc; ctx.fillRect(22 + i * 112, 222, 100, 56);
        ctx.fillStyle = "#fff"; ctx.font = "700 15px system-ui"; ctx.fillText(names[i], 30 + i * 112, 256);
      });
      tex.needsUpdate = true;
    }
    draw("READY", "Enter phone number");
    return { texture: tex, draw };
  }

  // 4x4 membrane keypad (printed keys, layout as in proto_front.jpg)
  function keypad() {
    return memo("keypad", () => {
      const W = 345, H = 380, c = makeCanvas(W * 2, H * 2), ctx = c.getContext("2d");
      ctx.scale(2, 2);
      ctx.fillStyle = "#16181c"; ctx.fillRect(0, 0, W, H);
      ctx.strokeStyle = "#e6e8ec"; ctx.lineWidth = 3; ctx.strokeRect(14, 14, W - 28, H - 28);
      const keys = ["1", "2", "3", "A", "4", "5", "6", "B", "7", "8", "9", "C", "*", "0", "#", "D"];
      keys.forEach((k, i) => {
        const r = Math.floor(i / 4), cc = i % 4;
        const red = cc === 3 || (r === 3 && cc !== 1);
        const x = 32 + cc * 74, y = 34 + r * 80;
        ctx.fillStyle = red ? "#d23a3a" : "#2b7de0";
        ctx.beginPath(); ctx.roundRect(x, y, 60, 62, 8); ctx.fill();
        ctx.fillStyle = "rgba(255,255,255,0.18)"; ctx.fillRect(x + 4, y + 4, 52, 10);
        ctx.fillStyle = "#fff"; ctx.font = "700 30px system-ui, sans-serif"; ctx.textAlign = "center";
        ctx.fillText(k, x + 30, y + 43);
      });
      return toTexture(c);
    });
  }

  // Laptop terminal (no fabricated numbers — shows pipeline stages only)
  function laptopScreen() {
    return memo("laptop", () => {
      const W = 1024, H = 640, c = makeCanvas(W, H), ctx = c.getContext("2d");
      ctx.fillStyle = "#0b0f14"; ctx.fillRect(0, 0, W, H);
      ctx.fillStyle = "#161d26"; ctx.fillRect(0, 0, W, 44);
      ctx.fillStyle = "#cfd8e3"; ctx.font = "600 20px monospace"; ctx.fillText("ecoflow_main.py — terminal", 20, 29);
      ctx.fillStyle = "#121a24"; ctx.fillRect(28, 70, 430, 330);
      ctx.strokeStyle = "#3a4656"; ctx.lineWidth = 2; ctx.strokeRect(28, 70, 430, 330);
      ctx.fillStyle = "#5c6b7d"; ctx.font = "600 18px monospace"; ctx.fillText("webcam preview", 160, 245);
      const lines = ["$ python ecoflow_main.py", "[serial] connected to Arduino", "[model ] MobileNetV2 loaded", "[cam   ] frame captured", "[ai    ] class -> PLASTIC", "[serial] sent class byte", "[csv   ] session logged", "", "waiting for next item_"];
      ctx.font = "500 21px monospace";
      lines.forEach((l, i) => { ctx.fillStyle = i === 4 ? "#7ee2b0" : "#b9c4d0"; ctx.fillText(l, 490, 100 + i * 34); });
      ctx.fillStyle = "#1c2a22"; ctx.fillRect(28, 430, 968, 170);
      ctx.fillStyle = "#7ee2b0"; ctx.font = "600 20px monospace";
      ctx.fillText("PHASE 1 PoC — laptop runs vision, Arduino drives hardware", 48, 480);
      ctx.fillStyle = "#8aa096"; ctx.fillText("illustrative screen content", 48, 520);
      return toTexture(c);
    });
  }

  // Load a data-URI (or same-origin) image as texture
  function imageTexture(src) {
    return memo("img-" + (src || "").slice(0, 64) + src.length, () => {
      const t = new THREE.TextureLoader().load(src);
      t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4;
      return t;
    });
  }

  window.EcoTex = {
    setResolutionScale(s) { resScale = s; },
    cardboard, tape, woodDesk, contactShadow, microRoughness, pcb, label,
    createLCD, createConceptDisplay, keypad, laptopScreen, imageTexture
  };
})();
