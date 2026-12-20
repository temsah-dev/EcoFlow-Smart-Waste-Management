/**
 * ============================================================================
 *  ECOFLOW — 14-SLIDE ENGINEERING DECK & METRIC 3D CAMERA CHOREOGRAPHY
 * ============================================================================
 *  Scale: 1 unit = 1 meter.
 *  Honesty rule: zero unmeasured numbers. All Section 9 metrics pull from
 *  window.ECOFLOW_CONFIG.measurements (`null` -> "Pending Lab Test").
 *
 *  Real prototype photos & videos lead as heroes on Slides 3, 5, and 9;
 *  the 3D stage focuses on internal X-ray views, Pan-Tilt mechanics,
 *  the clearly labelled Phase 2 Concept, and p-median campus placement.
 */
(function () {
  const cfg = window.ECOFLOW_CONFIG;

  function badge(type, tip) {
    const map = {
      verified: { cls: "b-verified", label: "VERIFIED" },
      claim:    { cls: "b-claim",    label: "CLAIM" },
      est:      { cls: "b-est",      label: "EST." },
      actual:   { cls: "b-actual",   label: "AS BUILT" },
      pending:  { cls: "b-pending",  label: "PENDING TEST" }
    };
    const b = map[type] || map.est;
    return `<span class="src-badge ${b.cls}" title="${tip || ""}">${b.label}</span>`;
  }

  function metricVal(val, fallbackLabel = "Pending Lab Test") {
    if (val !== null && val !== undefined && String(val).trim() !== "") {
      return `<span class="val-measured">${val}</span> ${badge("actual", "Measured on prototype")}`;
    }
    return `<span class="val-pending">${fallbackLabel}</span> ${badge("pending", "Edit in config.js after Section 9 lab test")}`;
  }

  // Helper: 16:9 hero media container with blurred backdrop fill for portrait clips/photos
  function heroMediaHTML(id, items, activeIdx = 0) {
    const first = items[activeIdx] || items[0];
    const tabs = items.map((it, idx) =>
      `<button class="m-tab ${idx === activeIdx ? "active" : ""}" data-media="${it.src}" data-type="${it.type}">${it.label}</button>`
    ).join("");
    const inner = mediaElementHTML(first.src, first.type);
    return `
      <div class="media-showcase" data-showcase="${id}">
        <div class="media-tabs">${tabs}</div>
        <div class="media-stage">${inner}</div>
      </div>
    `;
  }

  function mediaElementHTML(file, type) {
    const src = `assets/${file}`;
    if (type === "video") {
      return `
        <video class="media-bg" src="${src}" muted loop playsinline autoplay aria-hidden="true"></video>
        <video class="media-fg" src="${src}" controls muted loop playsinline autoplay></video>
      `;
    }
    return `
      <img class="media-bg" src="${src}" alt="" aria-hidden="true" />
      <img class="media-fg" src="${src}" alt="EcoFlow physical prototype" />
    `;
  }
  window.__ecoflowMediaElementHTML = mediaElementHTML;

  window.ECOFLOW_SLIDES = [
    // =========================================================================
    // SLIDE 1 — COVER (Prototype as-built on desk)
    // =========================================================================
    {
      id: "cover",
      title: "Cover",
      rubric: "Presentation Quality · 10%",
      layout: "align-left",
      preset: {
        cam: [0.54, 0.50, 1.16],
        target: [0.11, 0.28, 0.0],
        shiftX: -0.23,
        explode: 0,
        phase: "poc",
        binRotY: -0.18,
        lcd: ["ECOFLOW READY", "ENTER PHONE NO."]
      },
      render: () => `
        <div class="slide-kicker">
          <span class="pill-org">KSIU</span>
          <span class="pill-org">Innovators Support Fund (ISF)</span>
        </div>
        <h1 class="hero-title">
          <span>${cfg.projectTitle}</span>
          <span class="hero-sub">Smart Source-Level Recycling</span>
        </h1>
        <p class="lead-text">${cfg.tagline}</p>

        <div class="cover-pillars">
          <div class="mini-pillar">
            <span class="mp-num">4 Streams</span>
            <span class="mp-lbl">Paper · Metal · Plastic · Other</span>
          </div>
          <div class="mini-pillar">
            <span class="mp-num">2-Stage Path</span>
            <span class="mp-lbl">Built PoC → Pi Extension Concept</span>
          </div>
          <div class="mini-pillar">
            <span class="mp-num">p-Median</span>
            <span class="mp-lbl">Campus Bin Placement</span>
          </div>
        </div>

        <div class="cover-meta">
          <div><strong>Team:</strong> ${cfg.teamName} — ${cfg.presenters}</div>
          <div><strong>Institution:</strong> ${cfg.university} · ${cfg.date}</div>
        </div>

        <div class="cta-row">
          <button class="btn-primary" data-action="next">Begin Presentation →</button>
          <button class="btn-ghost" data-action="explode">X-Ray Internals (X)</button>
          <button class="btn-ghost" data-action="sort">Simulate Sort (S)</button>
        </div>
      `
    },

    // =========================================================================
    // SLIDE 2 — THE PROBLEM & EGYPT CONTEXT (Environmental Impact 30%)
    // =========================================================================
    {
      id: "problem",
      title: "The Problem",
      rubric: "Environmental Impact · 30%",
      layout: "align-left",
      preset: {
        cam: [0.62, 0.56, 1.18],
        target: [0.06, 0.27, 0.0],
        shiftX: -0.23,
        explode: 0.30,
        phase: "poc",
        binRotY: -0.28,
        lcd: ["SOURCE SORTING", "PREVENT CONTAM."]
      },
      render: () => `
        <div class="slide-header">
          <span class="slide-num">02</span>
          <h2>The Problem: Source-Level Contamination</h2>
        </div>
        <p class="sub-lead">
          Manual multi-slot bins fail when one wrong item contaminates an entire recyclable bag.
          <strong>Sorting at the moment of disposal</strong> is the lowest-cost intervention point.
        </p>

        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-top">
              <span class="kpi-val">21–26M</span>
              <span class="kpi-unit">tonnes / yr</span>
            </div>
            <div class="kpi-label">Egypt Municipal Solid Waste (MSW)</div>
            <div class="kpi-meta">${badge("verified", "ITA/Zawya 21M, Eionet 22M, MDPI 26M")} Range across ITA · Eionet · MDPI</div>
          </div>

          <div class="kpi-card">
            <div class="kpi-top">
              <span class="kpi-val">&gt;100M</span>
              <span class="kpi-unit">tonnes / yr</span>
            </div>
            <div class="kpi-label">Total Solid Waste (All Sectors)</div>
            <div class="kpi-meta">${badge("verified", "ITA via Zawya + GIZ")} ITA / GIZ Egypt</div>
          </div>

          <div class="kpi-card">
            <div class="kpi-top">
              <span class="kpi-val">~5M t</span>
              <span class="kpi-unit">87% PET/PE/PP</span>
            </div>
            <div class="kpi-label">Annual Plastic Use (~2.9M t Waste)</div>
            <div class="kpi-meta">${badge("verified", "UNIDO via Nile University")} UNIDO / Nile University</div>
          </div>

          <div class="kpi-card kpi-caution">
            <div class="kpi-top">
              <span class="kpi-val">10% → 37%</span>
              <span class="kpi-unit">Target 60% (2027)</span>
            </div>
            <div class="kpi-label">Gov. Announced Rate vs. ≤11.5% Older Study</div>
            <div class="kpi-meta">${badge("claim", "Ministry statement vs. older World Bank/ESCWA estimate (>80% landfilled)")} Official Claim vs. World Bank</div>
          </div>
        </div>

        <div class="callout-strip">
          <strong>Municipal Composition (Alexandria, UN-Habitat ${badge("verified")}):</strong>
          Organic 50% · Paper 11% · Plastic 7% — isolating dry paper, plastic &amp; metal before mixing preserves material value.
        </div>
      `
    },

    // =========================================================================
    // SLIDE 3 — WORKING PROTOTYPE (HERO REAL PHOTOS & VIDEOS)
    // =========================================================================
    {
      id: "solution",
      title: "Built Prototype",
      rubric: "Feasibility & Scalability · 20%",
      layout: "align-right",
      preset: {
        cam: [-0.46, 0.50, 1.02],
        target: [0.0, 0.30, 0.0],
        shiftX: 0.24,
        explode: 0.85,
        phase: "poc",
        binRotY: 0.26,
        lcd: ["POC AS BUILT", "X-RAY INTERNALS"]
      },
      render: () => `
        <div class="slide-header">
          <span class="slide-num">03</span>
          <h2>As-Built Prototype (Proof of Concept)</h2>
        </div>
        <p class="sub-lead">
          Real physical prototype built at KSIU (right) paired with an X-ray view of its internal mechanism (left).
        </p>

        ${heroMediaHTML("s3", [
          { src: "proto_setup.jpg",   type: "image", label: "Full PoC Setup" },
          { src: "proto_front.jpg",   type: "image", label: "Front Enclosure" },
          { src: "demo_overview.mp4", type: "video", label: "▶ Hardware Walkaround" },
          { src: "demo_lcd.mp4",      type: "video", label: "▶ LCD1602 + Keypad" }
        ], 0)}

        <div class="callout-strip">
          <strong>Honest Scope ${badge("actual")}:</strong>
          This two-box corrugated enclosure proves the <em>sensing + classification + Pan-Tilt routing</em> loop.
          The campus bin top-extension is a separate Phase 2 mechanical concept (Slide 11).
        </div>
      `
    },

    // =========================================================================
    // SLIDE 4 — 4 STREAMS & CONFIDENCE SAFETY NET
    // =========================================================================
    {
      id: "categories",
      title: "4 Streams & Safety Net",
      rubric: "Environmental Impact · 30%",
      layout: "align-left",
      preset: {
        cam: [0.46, 0.52, 0.86],
        target: [0.0, 0.20, 0.0],
        shiftX: -0.23,
        explode: 0.92,
        phase: "poc",
        sonar: true,
        binRotY: -0.38,
        lcd: ["4 CLEAN STREAMS", "CONF THRESHOLD"]
      },
      render: () => `
        <div class="slide-header">
          <span class="slide-num">04</span>
          <h2>4 Target Streams &amp; Confidence Threshold</h2>
        </div>
        <p class="sub-lead">
          Four isolated compartments inside the lower box. Uncertain AI predictions route safely to <strong>Other</strong>.
        </p>

        <div class="cat-grid">
          <div class="cat-card cat-paper">
            <div class="cat-dot"></div>
            <div>
              <h4>Paper ${badge("actual")}</h4>
              <p>Cups, sheets, light cartons kept dry and isolated from liquid residue.</p>
            </div>
          </div>
          <div class="cat-card cat-metal">
            <div class="cat-dot"></div>
            <div>
              <h4>Metal ${badge("actual")}</h4>
              <p>Aluminum beverage cans &amp; tin containers.</p>
            </div>
          </div>
          <div class="cat-card cat-plastic">
            <div class="cat-dot"></div>
            <div>
              <h4>Plastic ${badge("actual")}</h4>
              <p>PET / PE / PP bottles — 87% of Egypt's plastic waste stream ${badge("verified")}.</p>
            </div>
          </div>
          <div class="cat-card cat-other">
            <div class="cat-dot"></div>
            <div>
              <h4>Other (Safety Fallback) ${badge("actual")}</h4>
              <p>Non-recyclables plus any item scoring below the confidence threshold.</p>
            </div>
          </div>
        </div>

        <div class="callout-strip">
          <strong>Why Thresholding Protects Purity:</strong>
          TrashNet's <code>other</code> class contains only <strong>137 / 2,527 images</strong> ${badge("verified")}.
          Treating low-confidence predictions as <code>other</code> turns a dataset weakness into contamination protection.
          <em>Glass is deferred due to drop-shatter risk.</em>
        </div>
      `
    },

    // =========================================================================
    // SLIDE 5 — LIVE SORTING VIDEO + X-RAY MECHANISM SIMULATION
    // =========================================================================
    {
      id: "session-flow",
      title: "Live Sorting & Cycle",
      rubric: "Presentation Quality · 10%",
      layout: "align-left",
      preset: {
        cam: [0.42, 0.50, 0.80],
        target: [0.0, 0.36, 0.0],
        shiftX: -0.23,
        explode: 0.86,
        phase: "poc",
        binRotY: -0.22,
        lcd: ["SESSION CYCLE", "READY"]
      },
      render: () => `
        <div class="slide-header">
          <span class="slide-num">05</span>
          <h2>Live Prototype Sorting &amp; 7-Step Session Flow</h2>
        </div>

        ${heroMediaHTML("s5", [
          { src: "demo_sorting.mp4", type: "video", label: "▶ Real Bottle Drop & Classification" },
          { src: "demo_keypad.mp4",  type: "video", label: "▶ Real Keypad Entry & Serial Link" }
        ], 0)}

        <div class="sim-controls">
          <span class="sim-lbl">3D X-Ray Mechanism (Simulated):</span>
          <button class="sim-btn sim-plastic" data-sort="plastic">Plastic</button>
          <button class="sim-btn sim-metal" data-sort="metal">Metal</button>
          <button class="sim-btn sim-paper" data-sort="paper">Paper</button>
          <button class="sim-btn sim-other" data-sort="other">Low-Conf → Other</button>
        </div>

        <ol class="flow-steps compact-steps" id="flowStepList">
          <li data-step="1"><strong>1. Auth:</strong> Phone number via 4×4 keypad → <strong>2. Intake:</strong> SG90 opens flap door</li>
          <li data-step="3"><strong>3. Capture:</strong> Item settles in plastic ladle; door closes; LED illuminates webcam</li>
          <li data-step="4"><strong>4. Classify:</strong> MobileNetV2 predicts class (or routes below threshold to <code>other</code>)</li>
          <li data-step="5"><strong>5. Pan → 6. Tilt:</strong> Sequential MG996R Pan then 90°+ Tilt into target liner</li>
          <li data-step="7"><strong>7. Log:</strong> Counter updates; on <code>OK</code>, session points log to CSV</li>
        </ol>
      `
    },

    // =========================================================================
    // SLIDE 6 — PHASE 1 ARCHITECTURE (ARDUINO UNO + LAPTOP)
    // =========================================================================
    {
      id: "arch-poc",
      title: "Phase 1 Architecture",
      rubric: "Feasibility & Scalability · 20%",
      layout: "align-left",
      preset: {
        cam: [0.58, 0.54, 1.12],
        target: [0.16, 0.30, -0.02],
        shiftX: -0.22,
        explode: 0.78,
        phase: "poc",
        binRotY: -0.10,
        lcd: ["ARDUINO + PC", "SERIAL LINK"]
      },
      render: () => `
        <div class="slide-header">
          <span class="slide-num">06</span>
          <h2>Phase 1 Architecture: Arduino Uno + Laptop</h2>
        </div>
        <p class="sub-lead">
          Clean split between <strong>vision inference</strong> on the host PC and <strong>deterministic I/O</strong> on Arduino Uno.
        </p>

        <div class="arch-diagram">
          <div class="arch-node">
            <strong>User Interface</strong>
            <span>4×4 Keypad + LCD1602 (I2C)</span>
          </div>
          <div class="arch-arrow">⇄</div>
          <div class="arch-node n-accent">
            <strong>Arduino Uno R3</strong>
            <span>2× MG996R · SG90 Door<br/>4× HC-SR04 · Interlock</span>
          </div>
          <div class="arch-arrow">⇄ <em>USB Serial</em></div>
          <div class="arch-node">
            <strong>Laptop Host</strong>
            <span>USB Webcam · OpenCV<br/>MobileNetV2 · CSV Log</span>
          </div>
        </div>

        <div class="two-col-cards">
          <div class="info-card">
            <h4>Why Arduino Cannot Run CNNs</h4>
            <p>
              ATmega328P has <strong>2 KB SRAM</strong> ${badge("verified")} — physically incapable of holding vision tensors.
              Dedicated MCU control guarantees jitter-free servo pulses and immediate safety interlock cutoff.
            </p>
          </div>
          <div class="info-card">
            <h4>Portable Software Boundary</h4>
            <p>
              The laptop executes only <strong>Python + MobileNetV2 + 1-byte Serial TX</strong>.
              Moving to Raspberry Pi 4B preserves the exact classification code.
            </p>
          </div>
        </div>
      `
    },

    // =========================================================================
    // SLIDE 7 — MECHANICAL ENGINEERING & TORQUE BUDGET
    // =========================================================================
    {
      id: "mechanical",
      title: "Mechanical & Safety",
      rubric: "Feasibility & Scalability · 20%",
      layout: "align-right",
      preset: {
        cam: [-0.30, 0.50, 0.58],
        target: [0.01, 0.39, 0.0],
        shiftX: 0.24,
        explode: 0.96,
        phase: "poc",
        interlock: true,
        binRotY: 0.42,
        lcd: ["MG996R PAN-TILT", "INTERLOCK ARMED"]
      },
      render: () => `
        <div class="slide-header">
          <span class="slide-num">07</span>
          <h2>Mechanical Design &amp; MG996R Torque Budget</h2>
        </div>
        <p class="sub-lead">
          Close-up X-ray of the 2× MG996R Pan-Tilt bracket, plastic ladle scoop, and rear safety microswitch.
        </p>

        <div class="mech-list">
          <div class="mech-item">
            <span class="mech-tag">01</span>
            <div>
              <strong>Sequential Pan → Then Tilt Actuation</strong>
              <p>Never moves both servos simultaneously, capping peak current draw. MG996R draws <strong>500–900 mA</strong> running and <strong>2.5 A worst-case stall</strong> @ 6V ${badge("verified")} (5V/6–8A supply prevents brownout).</p>
            </div>
          </div>

          <div class="mech-item">
            <span class="mech-tag">02</span>
            <div>
              <strong>Resting Capture Angle vs. 90°+ Discharge</strong>
              <p>Ladle rests near horizontal during camera capture so the Tilt gear train bears minimal static torque, then pitches <strong>90°+</strong> to clear cans cleanly.</p>
            </div>
          </div>

          <div class="mech-item">
            <span class="mech-tag">03</span>
            <div>
              <strong>Declared 300–500 g Item Limit</strong>
              <p>A full 1.5 L bottle demands <strong>~15 kg·cm</strong>, exceeding MG996R stall rating (<strong>9.4 kg·cm @ 4.8V / 11 kg·cm @ 6V</strong> ${badge("verified")}; dynamic torque lower ${badge("claim")}). Signage instructs emptying liquids first.</p>
            </div>
          </div>

          <div class="mech-item mech-warn">
            <span class="mech-tag">04</span>
            <div>
              <strong>Rear Access Interlock Switch</strong>
              <p>Snap-action microswitch halts all servo motion immediately if the service panel opens.</p>
            </div>
          </div>
        </div>
      `
    },

    // =========================================================================
    // SLIDE 8 — AI VISION CHAMBER & PUBLISHED PI 4 BENCHMARKS
    // =========================================================================
    {
      id: "ai-vision",
      title: "AI Vision & Edge",
      rubric: "Innovation & Originality · 25%",
      layout: "align-left",
      preset: {
        cam: [0.46, 0.56, 0.80],
        target: [0.02, 0.39, -0.02],
        shiftX: -0.24,
        explode: 0.94,
        phase: "poc",
        aiScan: true,
        binRotY: -0.44,
        lcd: ["MOBILENETV2", "CHAMBER OPTICS"]
      },
      render: () => `
        <div class="slide-header">
          <span class="slide-num">08</span>
          <h2>AI Vision Chamber &amp; Edge Inference</h2>
        </div>
        <p class="sub-lead">
          Enclosed overhead webcam + controlled LED illumination eliminates background clutter during MobileNetV2 inference.
        </p>

        <div class="two-col-cards">
          <div class="info-card">
            <h4>Domain Shift &amp; Fine-Tuning</h4>
            <p>
              Public TrashNet has <strong>2,527 white-background photos</strong> (2016 baseline CNN ~<strong>75%</strong> accuracy) ${badge("verified")}.
              Real ladle backgrounds and chamber lighting differ, so we adapt public samples and fine-tune on <strong>in-chamber webcam captures</strong>.
            </p>
          </div>
          <div class="info-card">
            <h4>Confidence-Gated Routing</h4>
            <p>
              Predictions below threshold route to <code>other</code> rather than risking false-positive contamination of Paper, Metal, or Plastic.
            </p>
          </div>
        </div>

        <table class="data-table">
          <thead>
            <tr>
              <th>Published Raspberry Pi 4 Benchmark (Literature)</th>
              <th>Latency</th>
              <th>Source</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>MobileNetV2 (TFLite FP32) on Pi 4</td>
              <td><strong>~0.19 s / img</strong></td>
              <td>${badge("verified")} DeepEdgeBench (arXiv)</td>
            </tr>
            <tr>
              <td>MobileNetV2 (INT8 Quantized) on Pi 4</td>
              <td><strong>~0.13 s / img</strong></td>
              <td>${badge("verified")} ${badge("est")} 640s / 5,000 imgs</td>
            </tr>
            <tr>
              <td>MobileNetV2 (TFLite + XNNPACK)</td>
              <td><strong>~23 ms</strong></td>
              <td>${badge("claim")} Single dev.to report</td>
            </tr>
          </tbody>
        </table>
        <div class="footnote-line">
          Literature latencies are sub-second, supporting Phase 2 feasibility — actual latency of our trained weights on Pi 4 remains to be measured (Slide 9).
        </div>
      `
    },

    // =========================================================================
    // SLIDE 9 — PROTOTYPE VALIDATION & HONEST TEST PROTOCOL (HERO REAL VIDEO)
    // =========================================================================
    {
      id: "validation",
      title: "Validation & Results",
      rubric: "Feasibility & Scalability · 20%",
      layout: "align-right",
      preset: {
        cam: [-0.44, 0.48, 0.92],
        target: [0.0, 0.27, 0.0],
        shiftX: 0.24,
        explode: 0.65,
        phase: "poc",
        sonar: true,
        binRotY: 0.25,
        lcd: ["TEST PROTOCOL", "CONFIG.JS LIVE"]
      },
      render: () => {
        const m = cfg.measurements;
        return `
        <div class="slide-header">
          <span class="slide-num">09</span>
          <h2>Prototype Validation &amp; Measurement Protocol</h2>
        </div>

        ${heroMediaHTML("s9", [
          { src: "demo_keypad.mp4", type: "video", label: "▶ Live System Run" },
          { src: "demo_lcd.mp4",    type: "video", label: "▶ LCD Feedback Test" },
          { src: "proto_front.jpg", type: "image", label: "As-Built Unit" }
        ], 0)}

        <table class="data-table compact-table">
          <thead>
            <tr>
              <th>Metric (Section 9 Protocol)</th>
              <th>Method</th>
              <th>Measured Value</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><strong>In-Chamber Accuracy</strong></td>
              <td>20–30 real items/class</td>
              <td>${metricVal(m.overallAccuracy)}</td>
            </tr>
            <tr>
              <td><strong>Full Cycle Time</strong></td>
              <td>Stopwatch, 20-cycle mean</td>
              <td>${metricVal(m.cycleTimeSeconds)}</td>
            </tr>
            <tr>
              <td><strong>Mechanical Routing</strong></td>
              <td>30 consecutive drops</td>
              <td>${metricVal(m.routingSuccessRate)}</td>
            </tr>
            <tr>
              <td><strong>Inference Time (PC / Pi)</strong></td>
              <td><code>time.time()</code> around predict</td>
              <td>${metricVal(m.laptopInferenceMs, "PC: Pending")} · ${metricVal(m.piInferenceMs, "Pi: Pending")}</td>
            </tr>
            <tr>
              <td><strong>Sonar &amp; Interlock Check</strong></td>
              <td>25–100% ruler + door open</td>
              <td>${metricVal(m.interlockTested)}</td>
            </tr>
          </tbody>
        </table>
        `;
      }
    },

    // =========================================================================
    // SLIDE 10 — COMPETITIVE BENCHMARK VS. CSIRO + CAMPUS p-MEDIAN
    // =========================================================================
    {
      id: "comparison",
      title: "CSIRO & p-Median Edge",
      rubric: "Innovation & Originality · 25%",
      layout: "align-left",
      preset: {
        cam: [0.58, 0.62, 1.08],
        target: [0.02, 0.22, 0.0],
        shiftX: -0.23,
        explode: 0.0,
        phase: "poc",
        campus: true,
        binRotY: -0.30,
        lcd: ["P-MEDIAN LOOP", "OPTIMAL SITING"]
      },
      render: () => `
        <div class="slide-header">
          <span class="slide-num">10</span>
          <h2>Benchmark vs. CSIRO SmartBin &amp; Our Moat</h2>
        </div>
        <p class="sub-lead">
          Reward points are not new (CSIRO includes an app). Our differentiation combines <strong>low-cost hardware</strong> with <strong>p-median spatial placement optimization</strong>.
        </p>

        <table class="data-table compact-table">
          <thead>
            <tr>
              <th>Aspect</th>
              <th>CSIRO SmartBin ${badge("verified")}</th>
              <th>EcoFlow</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><strong>Streams</strong></td>
              <td>Glass, Metal, Plastic (PET/HDPE)</td>
              <td>Paper, Metal, Plastic, Other ${badge("actual")}</td>
            </tr>
            <tr>
              <td><strong>Sensors</strong></td>
              <td>Camera + Metal + Weight + NIR</td>
              <td>Webcam + 4× HC-SR04 (Load cell next)</td>
            </tr>
            <tr>
              <td><strong>Planning Link</strong></td>
              <td>Standalone bin + rewards app</td>
              <td><strong>Coupled with p-Median Siting Tool</strong></td>
            </tr>
            <tr>
              <td><strong>Stage &amp; BOM</strong></td>
              <td>Prototype (undisclosed high BOM)</td>
              <td>Built PoC (~2.3–5.1k EGP ${badge("est")})</td>
            </tr>
          </tbody>
        </table>

        <div class="diff-pills">
          <div class="diff-pill">
            <strong>1. Retrofit Goal</strong>
            <span>Phase 2 targets existing campus bins rather than full custom kiosks</span>
          </div>
          <div class="diff-pill diff-highlight">
            <strong>2. p-Median Integration</strong>
            <span>Optimizes unit locations mathematically &amp; ingests real usage telemetry</span>
          </div>
          <div class="diff-pill">
            <strong>3. Local Packaging</strong>
            <span>Tailored to Egyptian campus beverage &amp; paper waste streams</span>
          </div>
        </div>
      `
    },

    // =========================================================================
    // SLIDE 11 — PHASE 2 PRODUCTION CONCEPT (CLEARLY LABELLED NOT BUILT)
    // =========================================================================
    {
      id: "future-pi",
      title: "Phase 2 Concept",
      rubric: "Feasibility & Scalability · 20%",
      layout: "align-right",
      preset: {
        cam: [-0.58, 0.56, 1.12],
        target: [0.0, 0.30, 0.0],
        shiftX: 0.24,
        explode: 0.78,
        phase: "pi",
        binRotY: 0.32,
        lcd: ["CONCEPT ONLY", "PI 4B + PCA9685"]
      },
      render: () => `
        <div class="slide-header">
          <span class="slide-num">11</span>
          <h2>Phase 2 Concept: Standalone Pi + Bin Extension</h2>
        </div>
        <p class="sub-lead">
          <strong>Design concept (not yet built):</strong> a standalone Raspberry Pi 4B sorting collar mounted onto a campus bin fitted with a 4-liner divider insert.
        </p>

        <table class="data-table compact-table">
          <thead>
            <tr>
              <th>Subsystem</th>
              <th>Phase 1 (Built PoC)</th>
              <th>Phase 2 (Target Concept)</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><strong>Controller</strong></td>
              <td>Arduino Uno + Laptop</td>
              <td><strong>Raspberry Pi 4B + PCA9685</strong></td>
            </tr>
            <tr>
              <td><strong>Inference</strong></td>
              <td>Laptop (Python / OpenCV)</td>
              <td>On-device <strong>TFLite MobileNetV2</strong></td>
            </tr>
            <tr>
              <td><strong>Enclosure</strong></td>
              <td>Two-box corrugated PoC</td>
              <td><strong>Top Extension + 4-Liner Insert</strong></td>
            </tr>
            <tr>
              <td><strong>Telemetry</strong></td>
              <td>USB Serial + Local CSV</td>
              <td><strong>Wi-Fi</strong> → Fill Dashboard &amp; SMS</td>
            </tr>
          </tbody>
        </table>

        <div class="elec-chips">
          <span>PCA9685 I2C PWM</span>
          <span>Star Power + Decoupling</span>
          <span>1kΩ+2kΩ Echo Divider (3.3V Pi)</span>
          <span>50ms Staggered Sonar</span>
          <span>PWM Fan (&lt;80°C throttle ${badge("verified")})</span>
          <span>Acoustic Foam</span>
        </div>
      `
    },

    // =========================================================================
    // SLIDE 12 — ECONOMICS, BOM RANGES & POWER ANALYSIS
    // =========================================================================
    {
      id: "economics",
      title: "Economics & Power",
      rubric: "Economic Viability · 15%",
      layout: "align-left",
      preset: {
        cam: [0.56, 0.52, 1.08],
        target: [0.0, 0.31, 0.0],
        shiftX: -0.23,
        explode: 0.25,
        phase: "pi",
        binRotY: -0.26,
        lcd: ["BOM ANALYSIS", "LOW IDLE POWER"]
      },
      render: () => `
        <div class="slide-header">
          <span class="slide-num">12</span>
          <h2>BOM Cost Ranges &amp; Operating Power</h2>
        </div>
        <p class="sub-lead">
          Ranged estimates based on Egyptian market quotes (Raspberry Pi represents ~50% of Phase 2 parts cost).
        </p>

        <div class="econ-grid">
          <div class="econ-card">
            <span class="econ-tag">Phase 1 Built PoC</span>
            <div class="econ-num">${cfg.costs.prototypeActualTotalEGP || "2,300 – 5,100 EGP"}</div>
            <p>2× MG996R: 360 EGP ${badge("actual")} · 4× HC-SR04: 220 EGP ${badge("verified")} · Balance ranged ${badge("est")}</p>
          </div>
          <div class="econ-card econ-accent">
            <span class="econ-tag">Phase 2 Pi Concept (1 Unit)</span>
            <div class="econ-num">${cfg.costs.piUnitActualTotalEGP || "5,600 – 12,200 EGP"}</div>
            <p>Pi 4B 4GB: 3,150–6,850 EGP ${badge("claim")} + PCA9685, PSU &amp; cooling ${badge("est")}</p>
          </div>
        </div>

        <table class="data-table compact-table">
          <thead>
            <tr>
              <th>Deployment Scale (Parts Only, No Bulk Discount)</th>
              <th>Hardware Range ${badge("est")}</th>
              <th>24h Electricity ${badge("est")}</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><strong>1 Unit</strong></td>
              <td>5,600 – 12,200 EGP</td>
              <td>Pi (~6.8 W): <strong>6.1 kWh/mo (6–15 EGP)</strong></td>
            </tr>
            <tr>
              <td><strong>10 Units</strong></td>
              <td>56,000 – 122,000 EGP</td>
              <td>PoC + Laptop (~18 W): 17–42 EGP/mo</td>
            </tr>
            <tr>
              <td><strong>50 Units</strong></td>
              <td>280,000 – 610,000 EGP</td>
              <td>Tariff: 1.0–2.5 EGP/kWh ${badge("claim")}</td>
            </tr>
          </tbody>
        </table>

        <div class="callout-strip">
          <strong>Key Takeaway:</strong> Electricity is a negligible cost item; moving to Pi buys <strong>standalone deployment</strong>, not utility savings.
        </div>
      `
    },

    // =========================================================================
    // SLIDE 13 — FOCUSED ROADMAP (TOP 3 UPGRADES)
    // =========================================================================
    {
      id: "roadmap",
      title: "Focused Roadmap",
      rubric: "Innovation 25% · Scalability 20%",
      layout: "align-left",
      preset: {
        cam: [0.58, 0.62, 1.08],
        target: [0.02, 0.22, 0.0],
        shiftX: -0.23,
        explode: 0.35,
        phase: "poc",
        campus: true,
        sonar: true,
        binRotY: -0.28,
        lcd: ["ROADMAP", "3 PRIORITIES"]
      },
      render: () => `
        <div class="slide-header">
          <span class="slide-num">13</span>
          <h2>Focused Roadmap: 3 Defensible Upgrades</h2>
        </div>
        <p class="sub-lead">
          Keeping scope disciplined: lock core sorting accuracy first, then ship three high-value integrations.
        </p>

        <div class="road-cards">
          <div class="road-card r-primary">
            <div class="road-badge">PRIORITY 1 · CORE DIFFERENTIATOR</div>
            <h4>Closed-Loop p-Median Campus Placement &amp; Telemetry</h4>
            <p>Uses our optimization model to site bins across KSIU, then feeds actual per-stream fill rates back into siting updates.</p>
          </div>

          <div class="road-card">
            <div class="road-badge">PRIORITY 2 · OPERATIONS</div>
            <h4>Custodial Fill-Level Dashboard (4× HC-SR04)</h4>
            <p>Alerts campus cleaning staff over Wi-Fi before liners reach capacity.</p>
          </div>

          <div class="road-card">
            <div class="road-badge">PRIORITY 3 · SENSING &amp; PRIVACY</div>
            <h4>Load Cell Disambiguation + Salted Phone Hashing</h4>
            <p>Adds weight sensing to separate visually similar cans vs. bottles, and stores SHA-256 phone hashes instead of plaintext numbers.</p>
          </div>
        </div>
      `
    },

    // =========================================================================
    // SLIDE 14 — OPEN ENGINEERING CHALLENGES & NEXT STEPS
    // =========================================================================
    {
      id: "closing",
      title: "Challenges & Q&A",
      rubric: "Engineering Rigor · All Criteria",
      layout: "align-left",
      preset: {
        cam: [0.54, 0.50, 1.14],
        target: [0.10, 0.28, 0.0],
        shiftX: -0.23,
        explode: 0,
        phase: "poc",
        binRotY: -0.18,
        lcd: ["THANK YOU", "QUESTIONS?"]
      },
      render: () => `
        <div class="slide-header">
          <span class="slide-num">14</span>
          <h2>Open Engineering Questions &amp; Next Steps</h2>
        </div>
        <p class="sub-lead">
          What is proven today vs. what must be validated before campus deployment.
        </p>

        <div class="risk-grid">
          <div class="risk-item">
            <strong>1. 4-Stream Output into Campus Bins</strong>
            <p>${cfg.decisions.extensionBinDesign}</p>
          </div>
          <div class="risk-item">
            <strong>2. Complete Section 9 Lab Benchmarks</strong>
            <p>Measure confusion matrix on 20–30 real items/class, 30-drop routing rate, and on-device Pi 4 latency.</p>
          </div>
          <div class="risk-item">
            <strong>3. Outdoor Mounting, Power &amp; IT Wi-Fi</strong>
            <p>Anti-tip fastening, 5V/6–8A power access near outdoor bins, campus Wi-Fi auth, and &lt;80°C summer thermal margin.</p>
          </div>
          <div class="risk-item">
            <strong>4. Supplier Invoices vs. 25k EGP Reference</strong>
            <p>Clarify enclosure fabrication &amp; labor assumptions behind the 25,000 EGP TA estimate.</p>
          </div>
        </div>

        <div class="closing-banner">
          <div>
            <h3>Thank You — Questions &amp; Live Inspection</h3>
            <span>${cfg.projectTitle} · ${cfg.university} · ${cfg.program}</span>
          </div>
          <div class="closing-actions">
            <button class="btn-primary" data-action="explode">X-Ray View (X)</button>
            <button class="btn-ghost" data-action="sort">Simulate Sort (S)</button>
            <button class="btn-ghost" data-action="qa">Q&amp;A Reference (Q)</button>
          </div>
        </div>
      `
    }
  ];

  // --- Jury Q&A Quick-Reference (Press 'Q') ---
  window.ECOFLOW_QA = [
    {
      q: "Why use a Laptop in the prototype instead of Raspberry Pi from Day 1?",
      a: "To prove the end-to-end camera + classification + Pan-Tilt routing loop quickly at minimal cost. The laptop only runs Python inference + Serial TX, which ports directly to Pi 4B in Phase 2."
    },
    {
      q: "Why can't Arduino Uno run the AI model itself?",
      a: "ATmega328P has 2 KB of SRAM — physically incapable of running MobileNetV2. Arduino handles deterministic servo timing, HC-SR04 pulses, keypad/LCD, and the safety interlock."
    },
    {
      q: "Standard campus bins have one chamber — where do the 4 sorted streams go?",
      a: cfg.decisions.extensionBinDesign + " — keeping the 4 streams separated underneath the extension collar."
    },
    {
      q: "What if the item is blurry, crushed, or unfamiliar?",
      a: "Predictions below our confidence threshold automatically route to 'Other', preventing false positives from contaminating clean Paper, Metal, or Plastic liners."
    },
    {
      q: "What stops a heavy liquid-filled bottle from stripping the servo?",
      a: "Declared 300–500 g limit + 'Empty liquids before disposal' label (a full 1.5 L bottle needs ~15 kg·cm vs. MG996R 11 kg·cm @ 6V stall), plus sequential Pan-then-Tilt actuation."
    },
    {
      q: "Why is Glass excluded?",
      a: "Glass shatters on drop impact and requires heavy-duty chutes; deferred intentionally for safety and cost."
    },
    {
      q: "How do you protect user phone numbers?",
      a: cfg.decisions.privacyApproach + " — avoiding plaintext personal data storage."
    },
    {
      q: "What is genuinely new compared to CSIRO SmartBin?",
      a: "Not reward points. Our real value is coupling low-cost retrofit hardware with our p-median campus bin placement optimization tool."
    }
  ];
})();
