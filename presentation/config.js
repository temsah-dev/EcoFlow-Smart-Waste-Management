/**
 * ============================================================================
 *  ECOFLOW — PRESENTATION CONFIGURATION & LAB MEASUREMENTS
 * ============================================================================
 *  Edit this file in ANY text editor before your presentation, then refresh
 *  index.html in Chrome/Edge (F5). No build step required!
 *
 *  Rule from ecoflow_presentation_data.md:
 *  Leave unmeasured fields as `null` to display an honest "Pending Lab Test"
 *  badge instead of fabricating numbers. Replace `null` with your real test
 *  values once measured!
 * ============================================================================
 */
window.ECOFLOW_CONFIG = {
  // --- Team & Event Metadata ---
  projectTitle: "EcoFlow",
  tagline: "AI-Powered Smart Waste Sorting & Campus Optimization",
  university: "King Salman International University (KSIU)",
  program: "Innovators Support Fund (ISF)",
  teamName: "EcoFlow Team",
  presenters: "Add Team Member Names in config.js",
  supervisor: "Faculty of Engineering / Computer Science — KSIU",
  date: "December 2026",

  // --- Physical Prototype Dimensions (1 unit = 1 meter) ---
  // Leave fields `null` until measured with a tape/caliper; scene3d.js will
  // fall back to photo-derived proportions (marked `approx.` from proto_front.jpg,
  // calibrated against the 80x36 mm LCD1602 and 69x77 mm 4x4 membrane keypad).
  realDims: {
    upperBox: { w: null, h: null, d: null, wall: null },   // approx. 0.360 x 0.305 x 0.320 m, wall 0.004 m
    lowerBox: { w: null, h: null, d: null, wall: null },   // approx. 0.352 x 0.285 x 0.312 m, wall 0.004 m
    door:     { w: null, h: null, x: null, y: null },      // approx. 0.165 x 0.112 m at (-0.010, -0.040) on upper front
    lcd:      { w: null, h: null, x: null, y: null },      // datasheet 0.080 x 0.036 m PCB (0.071 x 0.024 m bezel) at (-0.064, +0.082)
    keypad:   { w: null, h: null, x: null, y: null }       // standard 4x4 membrane 0.069 x 0.077 m at (+0.044, +0.062)
  },

  // --- Optional Authored 3D / IBL Assets (loaded offline if path is set) ---
  // Example: prototypeGlb: "assets/model/prototype.glb", studioHdr: "assets/studio.hdr"
  customAssets: {
    prototypeGlb: null,
    conceptGlb: null,
    studioHdr: null
  },

  // --- Section 9: Real Prototype Lab Measurements (Replace null after testing!) ---
  measurements: {
    overallAccuracy: null,          // e.g. "86.5%" (from 20-30 real items per class)
    accuracyByClass: {
      paper: null,                  // e.g. "90%"
      metal: null,                  // e.g. "82%"
      plastic: null,                // e.g. "88%"
      other: null                   // e.g. "85% (with threshold)"
    },
    topConfusionPair: null,         // e.g. "Metal can <-> Shiny plastic"
    cycleTimeSeconds: null,         // e.g. "4.2 s" (avg over 20 cycles)
    routingSuccessRate: null,       // e.g. "28 / 30 (93.3%)"
    laptopInferenceMs: null,        // e.g. "42 ms"
    piInferenceMs: null,            // e.g. "185 ms" (keep null if not yet run on Pi)
    measuredWattageIdle: null,      // e.g. "16.4 W" (from watt-meter)
    measuredWattageActive: null,    // e.g. "19.8 W"
    hcSr04ErrorCm: null,            // e.g. "±1.2 cm at 25/50/75/100%"
    maxWeightTestedGrams: null,     // e.g. "450 g passed"
    scoopJamRate: null,             // e.g. "1 / 20 empty cans"
    interlockTested: null           // e.g. "Verified (instant halt)"
  },

  // --- Section 6: Optional Invoice Cost Overrides (Leave null to show verified ranges) ---
  costs: {
    prototypeActualTotalEGP: null,  // e.g. "3,420 EGP (invoiced)"
    piUnitActualTotalEGP: null,     // e.g. "8,950 EGP (quoted)"
    taEstimateNote: "25,000 EGP (initial TA reference — includes potential enclosure/labor/8GB Pi)"
  },

  // --- Section 13: Open Design Decisions (Update once finalized) ---
  decisions: {
    panServoType: "Confirm: 180° Positional vs. 360° Continuous + Limit Switch",
    extensionBinDesign: "Modular 4-liner insert / retrofit divider frame for single-chamber campus bins",
    privacyApproach: "SHA-256 salted hash of phone number (no plaintext storage)"
  }
};
