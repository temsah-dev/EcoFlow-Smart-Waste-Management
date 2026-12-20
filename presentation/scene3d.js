/**
 * ============================================================================
 *  ECOFLOW — REAL-TIME 3D ENGINEERING STAGE (Three.js r187 + Post-Processing)
 * ============================================================================
 *  Scale: 1 scene unit = 1.000 meter.
 *  Two explicit model modes:
 *    - "poc" -> PROTOTYPE (as built): two stacked matte-black corrugated
 *               cardboard boxes on a light-wood desk, taped seams, real
 *               cropped stickers, LCD1602, 4x4 keypad, SG90 flap door,
 *               Arduino Uno (68.6x53.4 mm), 2x MG996R + plastic ladle scoop,
 *               4x HC-SR04, microswitch, routed wire harness, laptop on kraft box.
 *    - "pi"  -> PRODUCTION CONCEPT (not built): standalone Raspberry Pi 4B +
 *               PCA9685 top-extension collar over a campus bin with 4-liner insert.
 *
 *  Honesty rule: simulation never shows unmeasured confidence % or points.
 */
(function () {
  const THREE = window.THREE;
  const RoundedBoxGeometry = window.RoundedBoxGeometry;
  const RoomEnvironment = window.RoomEnvironment;
  const ADDONS = window.THREE_ADDONS || {};
  const EcoTex = window.EcoTex;
  const gsap = window.gsap;

  // --- Shared Category Definitions (NO fabricated confidence %!) ---
  const CATEGORIES = {
    paper:   { label: "PAPER",   color: 0x2f7fc1, hex: "#2f7fc1", panAngle: -Math.PI * 0.75, binIdx: 0 },
    metal:   { label: "METAL",   color: 0xc98a1b, hex: "#c98a1b", panAngle: -Math.PI * 0.25, binIdx: 1 },
    plastic: { label: "PLASTIC", color: 0x2e9e6a, hex: "#2e9e6a", panAngle:  Math.PI * 0.25, binIdx: 2 },
    other:   { label: "OTHER",   color: 0x8a5cc7, hex: "#8a5cc7", panAngle:  Math.PI * 0.75, binIdx: 3 }
  };

  const QUALITY_TIERS = ["high", "medium", "low"];
  window.ECOFLOW_QUALITY_TIERS = QUALITY_TIERS;

  // Resolve real dimensions from config.js, falling back to photo-calibrated meters (approx.)
  function resolveDims() {
    const rd = (window.ECOFLOW_CONFIG && window.ECOFLOW_CONFIG.realDims) || {};
    const u = rd.upperBox || {}, l = rd.lowerBox || {}, d = rd.door || {}, lcd = rd.lcd || {}, kp = rd.keypad || {};
    return {
      // approx. derived from assets/proto_front.jpg using 80x36 mm LCD1602 & 69x77 mm keypad scale
      upW:   u.w    || 0.360,
      upH:   u.h    || 0.305,
      upD:   u.d    || 0.320,
      upWall:u.wall || 0.0045,
      loW:   l.w    || 0.352,
      loH:   l.h    || 0.285,
      loD:   l.d    || 0.312,
      loWall:l.wall || 0.0045,
      doorW: d.w    || 0.165,
      doorH: d.h    || 0.112,
      doorX: d.x !== null && d.x !== undefined ? d.x : -0.008,
      doorY: d.y !== null && d.y !== undefined ? d.y : -0.042,
      lcdW:  lcd.w  || 0.080,
      lcdH:  lcd.h  || 0.036,
      lcdX:  lcd.x !== null && lcd.x !== undefined ? lcd.x : -0.062,
      lcdY:  lcd.y !== null && lcd.y !== undefined ? lcd.y :  0.080,
      kpW:   kp.w   || 0.069,
      kpH:   kp.h   || 0.077,
      kpX:   kp.x !== null && kp.x !== undefined ? kp.x :  0.042,
      kpY:   kp.y !== null && kp.y !== undefined ? kp.y :  0.060
    };
  }

  class EcoFlow3DScene {
    constructor(canvas, opts = {}) {
      this.canvas = canvas;
      this.onModeChange = opts.onModeChange || null;
      this.onQualityChange = opts.onQualityChange || null;

      this.dims = resolveDims();
      this.timer = THREE.Timer ? new THREE.Timer() : null;
      this.lastTime = performance.now() * 0.001;
      this.elapsed = 0;
      this.isDisposed = false;
      this.isPaused = false;
      this.webGLFailed = false;

      // Scene & model state
      this.quality = "high";
      this.explodeAmount = 0;
      this.phaseMode = "poc";      // "poc" = PROTOTYPE (as built), "pi" = PRODUCTION CONCEPT (not built)
      this.campusVisible = false;
      this.freeOrbit = false;
      this.isSorting = false;
      this.sortStepIndex = 0;
      this.sortSequenceOrder = ["plastic", "metal", "paper", "other"];
      this.autoCycleSort = false;
      this.sonarActive = false;
      this.aiScanActive = false;
      this.interlockHighlight = false;
      this.dimmedBackdrop = false;

      // Camera rig (metric meters: 0,0.30,0 is center of stacked device)
      this.baseCamPos = new THREE.Vector3(0.62, 0.52, 1.12);
      this.baseTarget = new THREE.Vector3(0.04, 0.29, 0.0);
      this.viewShiftX = -0.22; // shifts model to open half of 16:9 viewport via projection offset
      this.targetViewShiftX = -0.22;
      this.userYaw = 0;
      this.userPitch = 0;
      this.userZoom = 1.0;
      this.targetYaw = 0;
      this.targetPitch = 0;
      this.targetZoom = 1.0;
      this.isDragging = false;
      this.lastPointer = { x: 0, y: 0 };

      try {
        this._initRenderer();
        this._initScene();
        this._initLights();
        this._initMaterials();
        this._initEnvironment();
        this._initPrototypeModel();
        this._initConceptModel();
        this._initWasteProps();
        this._initCampusNetwork();
        this._loadOptionalAssets();
        this._initPostProcessing();
        this._initInteraction();

        this.updateLCD("ECOFLOW READY", "ENTER PHONE NO.");
        window.__ecoflowSetQuality = (t) => this.setQuality(t, true);

        this._animate();
        this._runStartupBenchmark();
      } catch (err) {
        console.error("[EcoFlow3D] Falling back due to WebGL/init error:", err);
        this.webGLFailed = true;
      }
    }

    // ========================================================================
    //  P1: RENDERER, POST-PROCESSING & QUALITY TIERS
    // ========================================================================
    _maxDprForTier(tier) {
      const raw = window.devicePixelRatio || 1;
      if (tier === "high") return Math.min(raw, 1.5);
      if (tier === "medium") return Math.min(raw, 1.25);
      return 1.0;
    }

    _initRenderer() {
      this.renderer = new THREE.WebGLRenderer({
        canvas: this.canvas,
        antialias: false, // handled cleanly by SMAAPass on High/Medium
        alpha: false,
        powerPreference: "high-performance"
      });
      this.renderer.setClearColor(0x11151a, 1);
      this.renderer.setPixelRatio(this._maxDprForTier(this.quality));
      this.renderer.setSize(window.innerWidth, window.innerHeight);
      this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
      this.renderer.toneMappingExposure = 1.04;
      this.renderer.shadowMap.enabled = true;
      this.renderer.shadowMap.type = THREE.PCFShadowMap; // r187 standard filtered PCF

      this.canvas.addEventListener("webglcontextlost", (e) => {
        e.preventDefault();
        this.isPaused = true;
      });
      this.canvas.addEventListener("webglcontextrestored", () => {
        this.isPaused = false;
      });
    }

    _initScene() {
      this.scene = new THREE.Scene();
      this.scene.background = new THREE.Color(0x12161c);
      this.scene.fog = new THREE.Fog(0x12161c, 3.2, 8.5);

      this.camera = new THREE.PerspectiveCamera(
        40,
        window.innerWidth / window.innerHeight,
        0.04,
        16
      );
      this._applyViewOffset();
      this.camera.position.copy(this.baseCamPos);
      this.camera.lookAt(this.baseTarget);

      if (RoomEnvironment) {
        const pmrem = new THREE.PMREMGenerator(this.renderer);
        this.envRT = pmrem.fromScene(new RoomEnvironment(), 0.045);
        this.scene.environment = this.envRT.texture;
        this.scene.environmentIntensity = 0.36;
        pmrem.dispose();
      }
    }

    _applyViewOffset() {
      const w = window.innerWidth, h = window.innerHeight;
      this.camera.aspect = w / h;
      // Shift principal point horizontally so the 3D subject sits centered in the open half
      const pxOffset = Math.round(this.viewShiftX * w);
      if (Math.abs(pxOffset) > 2) {
        this.camera.setViewOffset(w, h, pxOffset, 0, w, h);
      } else {
        this.camera.clearViewOffset();
      }
      this.camera.updateProjectionMatrix();
    }

    _initLights() {
      // Soft ambient room bounce
      const hemi = new THREE.HemisphereLight(0xf3f5f8, 0x2b2620, 0.45);
      this.scene.add(hemi);

      // 1. Key Light: large soft overhead-right laboratory fixture
      this.keyLight = new THREE.DirectionalLight(0xfff9f0, 2.15);
      this.keyLight.position.set(1.05, 1.85, 1.25);
      this.keyLight.castShadow = true;
      this.keyLight.shadow.mapSize.set(1024, 1024);
      this.keyLight.shadow.camera.near = 0.4;
      this.keyLight.shadow.camera.far = 4.2;
      const fr = 0.68;
      this.keyLight.shadow.camera.left = -fr;
      this.keyLight.shadow.camera.right = fr;
      this.keyLight.shadow.camera.top = fr;
      this.keyLight.shadow.camera.bottom = -fr;
      this.keyLight.shadow.bias = -0.00035;
      this.keyLight.shadow.normalBias = 0.012;
      this.keyLight.shadow.radius = 3.2;
      this.keyLight.target.position.set(0.08, 0.24, 0);
      this.scene.add(this.keyLight, this.keyLight.target);

      // 2. Fill Light: cool low-intensity left bounce
      const fill = new THREE.DirectionalLight(0xd4e4f7, 0.55);
      fill.position.set(-1.3, 0.9, 0.8);
      this.scene.add(fill);

      // 3. Rim Light: weak neutral edge separation for matte-black cardboard
      const rim = new THREE.DirectionalLight(0xe2e8f0, 0.48);
      rim.position.set(-0.7, 1.2, -1.35);
      this.scene.add(rim);
    }

    _initPostProcessing() {
      this._disposeComposer();
      if (this.quality === "low" || !ADDONS.EffectComposer) {
        this.composer = null;
        return;
      }

      try {
        const w = window.innerWidth, h = window.innerHeight;
        const dpr = this.renderer.getPixelRatio();
        const composer = new ADDONS.EffectComposer(this.renderer);
        composer.setPixelRatio(dpr);
        composer.setSize(w, h);

        const renderPass = new ADDONS.RenderPass(this.scene, this.camera);
        composer.addPass(renderPass);

        // Half-res GTAO on High tier (skipped on Medium to guarantee >=45 fps on iGPUs)
        if (this.quality === "high" && ADDONS.GTAOPass) {
          const hw = Math.max(2, Math.round((w * dpr) * 0.5));
          const hh = Math.max(2, Math.round((h * dpr) * 0.5));
          const gtao = new ADDONS.GTAOPass(
            this.scene,
            this.camera,
            hw,
            hh,
            undefined,
            { radius: 0.085, distanceExponent: 1.4, thickness: 0.28, scale: 1.0, samples: 8, distanceFallOff: 1.0, screenSpaceRadius: false },
            { lumaPhi: 10, depthPhi: 2, normalPhi: 3, radius: 3, radiusExponent: 1.5, rings: 2, samples: 8 }
          );
          gtao.blendIntensity = 0.72;
          const origSetSize = gtao.setSize.bind(gtao);
          gtao.setSize = (sw, sh) => origSetSize(Math.max(2, Math.round(sw * 0.5)), Math.max(2, Math.round(sh * 0.5)));
          composer.addPass(gtao);
          this.gtaoPass = gtao;
        }

        // Subtle high-threshold bloom: ONLY HDR emissives (LCD1602 & LEDs, intensity > 1.15) glow
        if (ADDONS.UnrealBloomPass) {
          const bw = Math.max(2, Math.round(w * 0.5)), bh = Math.max(2, Math.round(h * 0.5));
          const bloom = new ADDONS.UnrealBloomPass(new THREE.Vector2(bw, bh), 0.18, 0.32, 1.15);
          composer.addPass(bloom);
          this.bloomPass = bloom;
        }

        if (ADDONS.OutputPass) {
          composer.addPass(new ADDONS.OutputPass());
        }

        if (ADDONS.SMAAPass) {
          composer.addPass(new ADDONS.SMAAPass());
        }

        this.composer = composer;
      } catch (e) {
        console.warn("[EcoFlow3D] Post-processing disabled, using standard renderer:", e);
        this.composer = null;
      }
    }

    _disposeComposer() {
      if (!this.composer) return;
      try {
        this.composer.passes.forEach(p => { if (p.dispose) p.dispose(); });
        if (this.composer.renderTarget1) this.composer.renderTarget1.dispose();
        if (this.composer.renderTarget2) this.composer.renderTarget2.dispose();
      } catch (_) {}
      this.composer = null;
      this.gtaoPass = null;
      this.bloomPass = null;
    }

    setQuality(tier, manual = false) {
      if (!QUALITY_TIERS.includes(tier)) return;
      this.quality = tier;
      EcoTex.setResolutionScale(tier === "high" ? 1 : tier === "medium" ? 0.75 : 0.5);
      this.renderer.setPixelRatio(this._maxDprForTier(tier));
      this.renderer.setSize(window.innerWidth, window.innerHeight);

      const shadowRes = tier === "low" ? 512 : 1024;
      if (this.keyLight && this.keyLight.shadow.mapSize.x !== shadowRes) {
        this.keyLight.shadow.mapSize.set(shadowRes, shadowRes);
        if (this.keyLight.shadow.map) {
          this.keyLight.shadow.map.dispose();
          this.keyLight.shadow.map = null;
        }
      }
      this._initPostProcessing();
      if (this.onQualityChange) this.onQualityChange(tier, manual);
    }

    cycleQuality() {
      const idx = (QUALITY_TIERS.indexOf(this.quality) + 1) % QUALITY_TIERS.length;
      this.setQuality(QUALITY_TIERS[idx], true);
      return this.quality;
    }

    _runStartupBenchmark() {
      // Sample 18 rendered frames after 450 ms warm-up and pick High / Medium / Low
      let count = 0, start = 0, active = false;
      setTimeout(() => { active = true; start = performance.now(); }, 450);
      const probe = () => {
        if (this.isDisposed) return;
        if (active) {
          count++;
          if (count >= 18) {
            const avgMs = (performance.now() - start) / count;
            if (avgMs > 24) this.setQuality("low", false);
            else if (avgMs > 18.5) this.setQuality("medium", false);
            else if (this.onQualityChange) this.onQualityChange(this.quality, false);
            return;
          }
        }
        requestAnimationFrame(probe);
      };
      requestAnimationFrame(probe);
    }

    // ========================================================================
    //  P3: REALISTIC PBR MATERIALS (NO PERFECTLY SMOOTH / GLOSSY PRIMITIVES)
    // ========================================================================
    _initMaterials() {
      const cbBlack = EcoTex.cardboard("black");
      const cbKraft = EcoTex.cardboard("kraft");
      const tapeMaps = EcoTex.tape();
      const brushedMap = EcoTex.microRoughness(19, 0.42, 0.14, 7);
      const plasticRough = EcoTex.microRoughness(31, 0.68, 0.14, 1);
      const rubberRough = EcoTex.microRoughness(47, 0.78, 0.12, 1);

      this.mats = {
        // Matte black painted corrugated cardboard: roughness ~0.90, metalness 0
        cardboardBlack: new THREE.MeshStandardMaterial({
          map: cbBlack.map,
          roughnessMap: cbBlack.roughnessMap,
          normalMap: cbBlack.normalMap,
          normalScale: new THREE.Vector2(0.55, 0.55),
          roughness: 1.0,
          metalness: 0.0,
          transparent: true,
          opacity: 1.0
        }),
        cardboardKraft: new THREE.MeshStandardMaterial({
          map: cbKraft.map,
          roughnessMap: cbKraft.roughnessMap,
          normalMap: cbKraft.normalMap,
          normalScale: new THREE.Vector2(0.5, 0.5),
          roughness: 1.0,
          metalness: 0.0
        }),
        tapeBlack: new THREE.MeshStandardMaterial({
          color: 0x141518,
          roughnessMap: tapeMaps.roughnessMap,
          normalMap: tapeMaps.normalMap,
          normalScale: new THREE.Vector2(0.35, 0.35),
          roughness: 0.95,
          metalness: 0.0,
          transparent: true,
          opacity: 1.0
        }),
        brushedAlu: new THREE.MeshStandardMaterial({
          color: 0xc8cfd6,
          roughnessMap: brushedMap,
          roughness: 0.95,
          metalness: 0.85
        }),
        darkAnodized: new THREE.MeshStandardMaterial({
          color: 0x23272e,
          roughnessMap: brushedMap,
          roughness: 0.95,
          metalness: 0.72
        }),
        brass: new THREE.MeshStandardMaterial({
          color: 0xc59b45,
          roughnessMap: brushedMap,
          roughness: 0.9,
          metalness: 0.88
        }),
        nylonBlack: new THREE.MeshStandardMaterial({
          color: 0x1a1d22,
          roughnessMap: plasticRough,
          roughness: 1.0,
          metalness: 0.04
        }),
        ladlePlastic: new THREE.MeshStandardMaterial({
          color: 0xd8dee4,
          roughnessMap: plasticRough,
          roughness: 0.96,
          metalness: 0.02
        }),
        sg90Blue: new THREE.MeshStandardMaterial({
          color: 0x1d63b8,
          roughnessMap: plasticRough,
          roughness: 0.85,
          metalness: 0.05,
          transparent: true,
          opacity: 0.88
        }),
        rubberCord: new THREE.MeshStandardMaterial({
          color: 0x15171a,
          roughnessMap: rubberRough,
          roughness: 1.0,
          metalness: 0.0
        }),
        conceptShell: new THREE.MeshStandardMaterial({
          color: 0x222830,
          roughnessMap: plasticRough,
          roughness: 0.92,
          metalness: 0.12,
          transparent: true,
          opacity: 1.0
        }),
        conceptCollar: new THREE.MeshStandardMaterial({
          color: 0x1f6f50,
          roughnessMap: plasticRough,
          roughness: 0.88,
          metalness: 0.18
        })
      };
    }

    // ========================================================================
    //  P1: LIGHT WOOD DESK SURFACE + CONTACT SHADOW CATCHER
    // ========================================================================
    _initEnvironment() {
      this.envGroup = new THREE.Group();
      this.scene.add(this.envGroup);

      const wood = EcoTex.woodDesk();
      const deskMat = new THREE.MeshStandardMaterial({
        map: wood.map,
        roughnessMap: wood.roughnessMap,
        normalMap: wood.normalMap,
        normalScale: new THREE.Vector2(0.35, 0.35),
        roughness: 1.0,
        metalness: 0.0
      });

      // Main laboratory/classroom laminate desk (y = 0 is tabletop surface)
      const deskSlab = new THREE.Mesh(
        new RoundedBoxGeometry(1.65, 0.032, 0.92, 3, 0.003),
        deskMat
      );
      deskSlab.position.set(0.14, -0.016, -0.02);
      deskSlab.receiveShadow = true;
      this.envGroup.add(deskSlab);
      this.deskSlab = deskSlab;

      // Subtle PVC desk edge-banding lip
      const deskFrontLip = new THREE.Mesh(
        new THREE.BoxGeometry(1.652, 0.030, 0.004),
        new THREE.MeshStandardMaterial({ color: 0xc2b299, roughness: 0.65, metalness: 0 })
      );
      deskFrontLip.position.set(0.14, -0.016, 0.44);
      this.envGroup.add(deskFrontLip);

      // Soft ambient contact-shadow decals under lower box & laptop riser
      const contactTex = EcoTex.contactShadow();
      const makeContact = (w, d, x, z, op) => {
        const m = new THREE.Mesh(
          new THREE.PlaneGeometry(w, d),
          new THREE.MeshBasicMaterial({ map: contactTex, transparent: true, opacity: op, depthWrite: false })
        );
        m.rotation.x = -Math.PI / 2;
        m.position.set(x, 0.0006, z);
        this.envGroup.add(m);
        return m;
      };
      this.boxContactShadow = makeContact(0.48, 0.44, 0, 0, 0.62);
      this.riserContactShadow = makeContact(0.48, 0.40, 0.42, -0.03, 0.52);
    }

    // ========================================================================
    //  P2: PROTOTYPE (AS BUILT) — REAL-PROPORTION CARDBOARD + HARDWARE + WIRES
    // ========================================================================
    _initPrototypeModel() {
      const D = this.dims;
      const logos = window.ECOFLOW_LOGOS || {};
      this.protoRoot = new THREE.Group();
      this.scene.add(this.protoRoot);

      // Collect M3 screw matrices for single-draw-call InstancedMesh
      this._screwTransforms = [];
      const addScrew = (parentMatrix, x, y, z, rx = 0, ry = 0, rz = 0) => {
        this._screwTransforms.push({ parentMatrix, pos: new THREE.Vector3(x, y, z), rot: new THREE.Euler(rx, ry, rz) });
      };

      // ----------------------------------------------------------------------
      // 1. LOWER CORRUGATED CARDBOARD BOX (Bin Compartment)
      // ----------------------------------------------------------------------
      this.lowerGroup = new THREE.Group();
      this.lowerGroup.position.set(0, D.loH / 2, 0);
      this.protoRoot.add(this.lowerGroup);

      const bevel = 0.0018; // ~1.8 mm chamfered cardboard fold
      const loShellMat = () => this.mats.cardboardBlack.clone();

      this.loFront = new THREE.Mesh(new RoundedBoxGeometry(D.loW, D.loH, D.loWall, 2, bevel), loShellMat());
      this.loFront.position.set(0, 0, D.loD / 2);
      this.loFront.castShadow = true; this.loFront.receiveShadow = true;

      // Real stickers on lower front panel (cropped from proto_front.jpg)
      if (logos.lower_label) {
        const lbl = this._makeSticker(logos.lower_label, 0.215, 0.104);
        lbl.position.set(0.004, 0.018, D.loWall / 2 + 0.0006);
        this.loFront.add(lbl);
      }
      if (logos.recycle) {
        [-0.122, 0.124].forEach(rx => {
          const rc = this._makeSticker(logos.recycle, 0.058, 0.054);
          rc.position.set(rx, -D.loH / 2 + 0.036, D.loWall / 2 + 0.0006);
          this.loFront.add(rc);
        });
      }
      this.lowerGroup.add(this.loFront);

      this.loBack = new THREE.Mesh(new RoundedBoxGeometry(D.loW, D.loH, D.loWall, 2, bevel), loShellMat());
      this.loBack.position.set(0, 0, -D.loD / 2);
      this.loBack.castShadow = true;
      this.lowerGroup.add(this.loBack);

      this.loLeft = new THREE.Mesh(new RoundedBoxGeometry(D.loWall, D.loH, D.loD, 2, bevel), loShellMat());
      this.loLeft.position.set(-D.loW / 2, 0, 0);
      this.loLeft.castShadow = true;
      this.lowerGroup.add(this.loLeft);

      this.loRight = new THREE.Mesh(new RoundedBoxGeometry(D.loWall, D.loH, D.loD, 2, bevel), loShellMat());
      this.loRight.position.set(D.loW / 2, 0, 0);
      this.loRight.castShadow = true;
      this.lowerGroup.add(this.loRight);

      const loBottom = new THREE.Mesh(new RoundedBoxGeometry(D.loW, D.loWall, D.loD, 2, bevel), this.mats.cardboardKraft);
      loBottom.position.set(0, -D.loH / 2 + D.loWall / 2, 0);
      loBottom.receiveShadow = true;
      this.lowerGroup.add(loBottom);

      // Internal kraft cardboard cross-divider + 4 matte color-coded liner rims
      this.innerBins = [];
      const crossA = new THREE.Mesh(new THREE.BoxGeometry(D.loW - 0.016, D.loH - 0.025, 0.004), this.mats.cardboardKraft);
      const crossB = new THREE.Mesh(new THREE.BoxGeometry(0.004, D.loH - 0.025, D.loD - 0.016), this.mats.cardboardKraft);
      this.lowerGroup.add(crossA, crossB);

      const catArr = [CATEGORIES.paper, CATEGORIES.metal, CATEGORIES.plastic, CATEGORIES.other];
      const qx = D.loW * 0.235, qz = D.loD * 0.235;
      const quadCoords = [[-qx, -qz], [qx, -qz], [qx, qz], [-qx, qz]];
      const linerRough = EcoTex.microRoughness(61, 0.72, 0.12, 1);

      quadCoords.forEach(([bx, bz], i) => {
        const cat = catArr[i];
        const g = new THREE.Group();
        g.position.set(bx, -0.012, bz);
        const bw = D.loW * 0.44, bh = D.loH * 0.84, bd = D.loD * 0.44;
        const linerMat = new THREE.MeshStandardMaterial({
          color: cat.color,
          roughnessMap: linerRough,
          roughness: 0.95,
          metalness: 0.0,
          side: THREE.DoubleSide
        });
        // Open-top thin liner walls (4 sides + bottom)
        const wT = 0.003;
        const f1 = new THREE.Mesh(new THREE.BoxGeometry(bw, bh, wT), linerMat); f1.position.z = bd / 2;
        const f2 = new THREE.Mesh(new THREE.BoxGeometry(bw, bh, wT), linerMat); f2.position.z = -bd / 2;
        const s1 = new THREE.Mesh(new THREE.BoxGeometry(wT, bh, bd), linerMat); s1.position.x = -bw / 2;
        const s2 = new THREE.Mesh(new THREE.BoxGeometry(wT, bh, bd), linerMat); s2.position.x = bw / 2;
        const bt = new THREE.Mesh(new THREE.BoxGeometry(bw, wT, bd), linerMat); bt.position.y = -bh / 2;
        g.add(f1, f2, s1, s2, bt);

        this.lowerGroup.add(g);
        this.innerBins.push({ group: g, homeX: bx, homeZ: bz, cat });
      });

      // ----------------------------------------------------------------------
      // 2. UPPER CORRUGATED CARDBOARD BOX (Sorting Head, stacked on Lower Box)
      // ----------------------------------------------------------------------
      this.upperGroup = new THREE.Group();
      this.upperGroup.position.set(0, D.loH + D.upH / 2, 0.002);
      this.upperGroup.rotation.y = 0.009; // subtle real-world hand-stacked alignment
      this.protoRoot.add(this.upperGroup);

      // Front panel assembly (with physical openings for LCD1602 and Flap Door)
      this.upperFrontGroup = new THREE.Group();
      this.upperFrontGroup.position.set(0, 0, D.upD / 2);
      this.upperGroup.add(this.upperFrontGroup);

      this.upFrontMat = loShellMat();
      this._buildFrontFaceWithCutouts(this.upperFrontGroup, D, this.upFrontMat);

      // Tape seams along front edges (subtle shiny black PVC tape)
      this._addTapeStrip(this.upperFrontGroup, D.upW + 0.002, 0.022, 0.001, 0, D.upH / 2 - 0.008, D.upWall / 2 + 0.0005);
      this._addTapeStrip(this.upperFrontGroup, D.upW + 0.002, 0.020, 0.001, 0, -D.upH / 2 + 0.008, D.upWall / 2 + 0.0005);

      // Real cropped stickers on Upper Front
      if (logos.badge_left) {
        const bl = this._makeSticker(logos.badge_left, 0.058, 0.058, true);
        bl.position.set(-D.upW / 2 + 0.042, D.upH / 2 - 0.046, D.upWall / 2 + 0.0007);
        this.upperFrontGroup.add(bl);
      }
      if (logos.ksiu) {
        const ks = this._makeSticker(logos.ksiu, 0.060, 0.060, true);
        ks.position.set(D.upW / 2 - 0.044, D.upH / 2 - 0.042, D.upWall / 2 + 0.0007);
        this.upperFrontGroup.add(ks);
      }
      if (logos.isf) {
        const isf = this._makeSticker(logos.isf, 0.086, 0.054, false);
        isf.position.set(D.upW / 2 - 0.054, -D.upH / 2 + 0.036, D.upWall / 2 + 0.0007);
        this.upperFrontGroup.add(isf);
      }

      // LCD1602 Module (80 x 36 mm green PCB behind opening + black metal bezel + dot-matrix glass)
      this.lcdHelper = EcoTex.createLCD();
      const lcdGroup = new THREE.Group();
      lcdGroup.position.set(D.lcdX, D.lcdY, -0.004);
      const lcdPcbMaps = EcoTex.pcb("lcd");
      const lcdPcb = new THREE.Mesh(
        new THREE.BoxGeometry(D.lcdW, D.lcdH, 0.0016),
        new THREE.MeshStandardMaterial({ map: lcdPcbMaps.map, roughnessMap: lcdPcbMaps.orm, metalnessMap: lcdPcbMaps.orm, roughness: 1, metalness: 1 })
      );
      lcdGroup.add(lcdPcb);
      // I2C PCF8574 backpack PCB on rear of LCD
      const i2cMaps = EcoTex.pcb("i2c");
      const i2cBoard = new THREE.Mesh(
        new THREE.BoxGeometry(0.042, 0.019, 0.0016),
        new THREE.MeshStandardMaterial({ map: i2cMaps.map, roughnessMap: i2cMaps.orm, metalnessMap: i2cMaps.orm, roughness: 1, metalness: 1 })
      );
      i2cBoard.position.set(-0.012, 0, -0.006);
      lcdGroup.add(i2cBoard);
      // Black metal bezel & emissive dot-matrix screen (emissiveIntensity > 1.15 triggers gentle bloom)
      const lcdBezel = new THREE.Mesh(new RoundedBoxGeometry(0.072, 0.025, 0.007, 2, 0.001), this.mats.darkAnodized);
      lcdBezel.position.z = 0.0045;
      lcdGroup.add(lcdBezel);
      this.lcdScreenMat = new THREE.MeshStandardMaterial({
        map: this.lcdHelper.texture,
        emissiveMap: this.lcdHelper.texture,
        emissive: new THREE.Color(0xffffff),
        emissiveIntensity: 1.45,
        roughness: 0.25,
        metalness: 0.0
      });
      const lcdGlass = new THREE.Mesh(new THREE.PlaneGeometry(0.0645, 0.0175), this.lcdScreenMat);
      lcdGlass.position.z = 0.0082;
      lcdGroup.add(lcdGlass);
      this.upperFrontGroup.add(lcdGroup);

      // 4x4 Membrane Keypad (69 x 77 x 1.2 mm) + ribbon tail entering slot
      const kpTex = logos.keypad ? EcoTex.imageTexture(logos.keypad) : EcoTex.keypad();
      const kpGroup = new THREE.Group();
      kpGroup.position.set(D.kpX, D.kpY, D.upWall / 2 + 0.001);
      const kpOverlay = new THREE.Mesh(
        new RoundedBoxGeometry(D.kpW, D.kpH, 0.0015, 2, 0.0006),
        [this.mats.nylonBlack, this.mats.nylonBlack, this.mats.nylonBlack, this.mats.nylonBlack,
         new THREE.MeshStandardMaterial({ map: kpTex, roughness: 0.52, metalness: 0.02 }),
         this.mats.nylonBlack]
      );
      kpGroup.add(kpOverlay);
      // Subtle highlight overlay for simulated keypresses
      this.kpPulseMesh = new THREE.Mesh(
        new THREE.PlaneGeometry(0.014, 0.014),
        new THREE.MeshBasicMaterial({ color: 0x93c5fd, transparent: true, opacity: 0 })
      );
      this.kpPulseMesh.position.set(0, 0.012, 0.0012);
      kpGroup.add(this.kpPulseMesh);
      // Flat 8-wire ribbon tail tucked behind bottom of keypad into cardboard slot
      const ribbon = new THREE.Mesh(
        new THREE.BoxGeometry(0.018, 0.012, 0.010),
        new THREE.MeshStandardMaterial({ color: 0x22262d, roughness: 0.7, metalness: 0.05 })
      );
      ribbon.position.set(0, -D.kpH / 2 + 0.008, -0.006);
      kpGroup.add(ribbon);
      this.upperFrontGroup.add(kpGroup);

      // Hinged Cardboard Flap Door + Brass Hinges + EcoFlow Sticker
      this.doorPivot = new THREE.Group();
      this.doorPivot.position.set(D.doorX, D.doorY + D.doorH / 2, 0);
      this.upperFrontGroup.add(this.doorPivot);

      const flapDoor = new THREE.Mesh(
        new RoundedBoxGeometry(D.doorW - 0.003, D.doorH - 0.003, D.upWall, 2, 0.0012),
        loShellMat()
      );
      flapDoor.position.set(0, -D.doorH / 2, 0);
      flapDoor.castShadow = true;
      this.doorPivot.add(flapDoor);
      // Top tape reinforcement along flap hinge
      this._addTapeStrip(this.doorPivot, D.doorW + 0.012, 0.014, 0.001, 0, 0.001, D.upWall / 2 + 0.0006);
      // Two small brass hinges on inside/top edge
      [-0.052, 0.052].forEach(hx => {
        const leaf = new THREE.Mesh(new THREE.BoxGeometry(0.018, 0.012, 0.0015), this.mats.brass);
        leaf.position.set(hx, -0.002, D.upWall / 2 + 0.0009);
        this.doorPivot.add(leaf);
      });
      if (logos.door_label) {
        const dl = this._makeSticker(logos.door_label, 0.088, 0.058, false);
        dl.position.set(0, -D.doorH / 2, D.upWall / 2 + 0.0008);
        this.doorPivot.add(dl);
      }

      // Upper Back, Left, Right, and Folded Top Flaps + Carry Handle Cord
      this.upBack = new THREE.Mesh(new RoundedBoxGeometry(D.upW, D.upH, D.upWall, 2, bevel), loShellMat());
      this.upBack.position.set(0, 0, -D.upD / 2);
      this.upBack.castShadow = true;
      this.upperGroup.add(this.upBack);

      this.upLeft = new THREE.Mesh(new RoundedBoxGeometry(D.upWall, D.upH, D.upD, 2, bevel), loShellMat());
      this.upLeft.position.set(-D.upW / 2, 0, 0);
      this.upLeft.castShadow = true;
      this.upperGroup.add(this.upLeft);

      this.upRight = new THREE.Mesh(new RoundedBoxGeometry(D.upWall, D.upH, D.upD, 2, bevel), loShellMat());
      this.upRight.position.set(D.upW / 2, 0, 0);
      this.upRight.castShadow = true;
      this.upperGroup.add(this.upRight);

      // Top lid with two meeting cardboard flaps + center PVC tape seam + arched black carry cord
      this.upTopGroup = new THREE.Group();
      this.upTopGroup.position.set(0, D.upH / 2 - 0.001, 0);
      const flapHalfW = D.upW / 2;
      this.upTopFlapL = new THREE.Mesh(new RoundedBoxGeometry(flapHalfW, D.upWall, D.upD, 2, bevel), loShellMat());
      this.upTopFlapL.position.set(-flapHalfW / 2, 0, 0);
      this.upTopFlapL.castShadow = true;
      this.upTopFlapR = new THREE.Mesh(new RoundedBoxGeometry(flapHalfW, D.upWall, D.upD, 2, bevel), loShellMat());
      this.upTopFlapR.position.set(flapHalfW / 2, 0.0002, 0);
      this.upTopFlapR.castShadow = true;
      this.upTopTape = new THREE.Mesh(new THREE.BoxGeometry(0.036, 0.0008, D.upD + 0.002), this.mats.tapeBlack.clone());
      this.upTopTape.position.y = D.upWall / 2 + 0.0005;
      // Carry cord loop (visible on top center of upper box in proto_front.jpg)
      const handleCurve = new THREE.CatmullRomCurve3([
        new THREE.Vector3(-0.038, 0, 0.01),
        new THREE.Vector3(-0.026, 0.026, 0.004),
        new THREE.Vector3( 0.000, 0.034, 0.000),
        new THREE.Vector3( 0.026, 0.026, -0.004),
        new THREE.Vector3( 0.038, 0, -0.01)
      ]);
      const handleCord = new THREE.Mesh(new THREE.TubeGeometry(handleCurve, 20, 0.0026, 8, false), this.mats.rubberCord);
      handleCord.castShadow = true;
      this.upTopGroup.add(this.upTopFlapL, this.upTopFlapR, this.upTopTape, handleCord);
      this.upperGroup.add(this.upTopGroup);

      // ----------------------------------------------------------------------
      // 3. INTERNAL HARDWARE (Arduino Uno, MG996R Pan-Tilt + Ladle, SG90, 4x HC-SR04)
      // ----------------------------------------------------------------------
      this.internalsGroup = new THREE.Group();
      this.upperGroup.add(this.internalsGroup);

      // SG90 Micro-Servo (22.2 x 11.8 x 31 mm) actuating the front flap door
      const sg90 = new THREE.Group();
      sg90.position.set(D.doorX + D.doorW / 2 - 0.015, D.doorY + 0.032, D.upD / 2 - 0.032);
      const sgBody = new THREE.Mesh(new RoundedBoxGeometry(0.012, 0.023, 0.031, 2, 0.001), this.mats.sg90Blue);
      const sgEars = new THREE.Mesh(new THREE.BoxGeometry(0.012, 0.0025, 0.038), this.mats.sg90Blue);
      sgEars.position.y = 0.006;
      const sgHorn = new THREE.Mesh(new THREE.BoxGeometry(0.004, 0.022, 0.006), this.mats.ladlePlastic);
      sgHorn.position.set(-0.008, 0.010, 0.008);
      sg90.add(sgBody, sgEars, sgHorn);
      this.internalsGroup.add(sg90);

      // Overhead USB Webcam + White Inspection LED Bar
      const camGroup = new THREE.Group();
      camGroup.position.set(0, D.upH / 2 - 0.028, 0.012);
      const camBody = new THREE.Mesh(new RoundedBoxGeometry(0.072, 0.026, 0.030, 2, 0.003), this.mats.nylonBlack);
      const camBarrel = new THREE.Mesh(new THREE.CylinderGeometry(0.011, 0.012, 0.012, 20), this.mats.darkAnodized);
      camBarrel.position.y = -0.015;
      const camGlass = new THREE.Mesh(
        new THREE.CylinderGeometry(0.007, 0.007, 0.002, 16),
        new THREE.MeshStandardMaterial({ color: 0x0b192c, roughness: 0.12, metalness: 0.9 })
      );
      camGlass.position.y = -0.021;
      this.ledStripMat = new THREE.MeshStandardMaterial({
        color: 0xe2e8f0,
        emissive: 0xdbeafe,
        emissiveIntensity: 0.35,
        roughness: 0.45
      });
      const ledBar = new THREE.Mesh(new RoundedBoxGeometry(0.110, 0.005, 0.014, 2, 0.001), this.ledStripMat);
      ledBar.position.set(0, -0.013, 0.026);
      this.chamberLight = new THREE.PointLight(0xf0f7ff, 0.08, 0.42);
      this.chamberLight.position.set(0, -0.03, 0.02);
      camGroup.add(camBody, camBarrel, camGlass, ledBar, this.chamberLight);
      this.internalsGroup.add(camGroup);

      // Subtle framing reticle when inspecting AI Vision slide (no sci-fi laser sheet)
      this.aiScanGroup = new THREE.Group();
      this.aiScanGroup.position.set(0, -0.015, 0.005);
      this.aiScanGroup.visible = false;
      const reticle = new THREE.LineSegments(
        new THREE.EdgesGeometry(new THREE.BoxGeometry(0.13, 0.09, 0.13)),
        new THREE.LineBasicMaterial({ color: 0x5eead4, transparent: true, opacity: 0.65 })
      );
      this.aiScanGroup.add(reticle);
      this.internalsGroup.add(this.aiScanGroup);

      // Pan-Tilt Mechanism: Base Bridge + 2x MG996R (40.7 x 19.7 x 42.9 mm) + Plastic Ladle Scoop
      const bridge = new THREE.Mesh(new THREE.BoxGeometry(D.upW - 0.02, 0.006, 0.068), this.mats.brushedAlu);
      bridge.position.set(0, -D.upH / 2 + 0.022, 0);
      this.internalsGroup.add(bridge);

      const panServo = this._createMG996R();
      panServo.position.set(0, -D.upH / 2 + 0.046, 0);
      this.internalsGroup.add(panServo);

      this.panPivot = new THREE.Group();
      this.panPivot.position.set(0, -D.upH / 2 + 0.072, 0);
      this.internalsGroup.add(this.panPivot);

      // Brushed-aluminum U-bracket
      const uBase = new THREE.Mesh(new RoundedBoxGeometry(0.058, 0.003, 0.032, 2, 0.0005), this.mats.brushedAlu);
      this.panPivot.add(uBase);
      [-0.0275, 0.0275].forEach(sx => {
        const arm = new THREE.Mesh(new RoundedBoxGeometry(0.003, 0.048, 0.028, 2, 0.0005), this.mats.brushedAlu);
        arm.position.set(sx, 0.024, 0);
        this.panPivot.add(arm);
      });

      const tiltServo = this._createMG996R();
      tiltServo.rotation.z = Math.PI / 2;
      tiltServo.position.set(0.049, 0.036, 0);
      this.panPivot.add(tiltServo);

      this.tiltPivot = new THREE.Group();
      this.tiltPivot.position.set(0, 0.040, 0);
      this.panPivot.add(this.tiltPivot);

      // Plastic Ladle Scoop (hemispherical molded cup + handle clamped with black zip-ties)
      const ladleGroup = new THREE.Group();
      const bowlGeo = new THREE.SphereGeometry(0.058, 28, 16, 0, Math.PI * 2, Math.PI * 0.48, Math.PI * 0.52);
      const ladleMat = this.mats.ladlePlastic.clone();
      ladleMat.side = THREE.DoubleSide;
      const bowl = new THREE.Mesh(bowlGeo, ladleMat);
      bowl.scale.set(1.0, 0.72, 1.12);
      bowl.position.set(0, 0.018, 0.012);
      bowl.castShadow = true;
      const rimTorus = new THREE.Mesh(new THREE.TorusGeometry(0.057, 0.0028, 10, 28), this.mats.ladlePlastic);
      rimTorus.rotation.x = Math.PI / 2;
      rimTorus.scale.set(1.0, 1.12, 1.0);
      rimTorus.position.set(0, 0.019, 0.012);
      const handleStem = new THREE.Mesh(new RoundedBoxGeometry(0.016, 0.005, 0.095, 2, 0.0015), this.mats.ladlePlastic);
      handleStem.position.set(0, 0.006, -0.048);
      // Two black nylon zip-ties clamping ladle handle to servo cradle
      [-0.022, -0.052].forEach(tz => {
        const tie = new THREE.Mesh(new THREE.BoxGeometry(0.021, 0.009, 0.004), this.mats.nylonBlack);
        tie.position.set(0, 0.006, tz);
        ladleGroup.add(tie);
      });
      ladleGroup.add(bowl, rimTorus, handleStem);
      this.tiltPivot.add(ladleGroup);

      // Arduino Uno R3 (68.6 x 53.4 mm) mounted flush on inner right cardboard wall
      this.arduinoGroup = this._createArduinoUno();
      this.arduinoGroup.position.set(D.upW / 2 - 0.015, -0.015, -0.038);
      this.arduinoGroup.rotation.z = Math.PI / 2;
      this.internalsGroup.add(this.arduinoGroup);

      // Rear-door Safety Interlock Microswitch (20 x 10 x 6 mm)
      this.interlockGroup = new THREE.Group();
      this.interlockGroup.position.set(D.upW / 2 - 0.036, -0.075, -D.upD / 2 + 0.012);
      const swBody = new THREE.Mesh(new RoundedBoxGeometry(0.020, 0.010, 0.006, 2, 0.0008), this.mats.nylonBlack);
      const swLever = new THREE.Mesh(new THREE.BoxGeometry(0.022, 0.0012, 0.004), this.mats.brushedAlu);
      swLever.position.set(0.002, 0.007, 0);
      swLever.rotation.z = 0.18;
      this.interlockIndicatorMat = new THREE.MeshStandardMaterial({
        color: 0xdc2626,
        emissive: 0xef4444,
        emissiveIntensity: 0.4,
        roughness: 0.4
      });
      const swCap = new THREE.Mesh(new THREE.BoxGeometry(0.004, 0.003, 0.004), this.interlockIndicatorMat);
      swCap.position.set(-0.006, 0.006, 0);
      this.interlockGroup.add(swBody, swLever, swCap);
      this.internalsGroup.add(this.interlockGroup);

      // 4x HC-SR04 Ultrasonic Sensors (45 x 20 mm blue PCB + instanced 16 mm cans)
      this.sonarWaves = [];
      this._hcsr04Group = new THREE.Group();
      this._hcsr04Group.position.set(0, -D.upH / 2 + 0.008, 0);
      this.internalsGroup.add(this._hcsr04Group);
      this._buildHCSR04Array(quadCoords);

      // Color-coded Wire Harness + Zip-Ties (5V red, GND black, PWM yellow/orange, Trig/Echo blue/green)
      this._buildWireHarness(D, quadCoords);

      // ----------------------------------------------------------------------
      // 4. BESIDE THE PROTOTYPE: KRAFT CARDBOARD RISER + MATTE 15.6" LAPTOP
      // ----------------------------------------------------------------------
      this.laptopRig = new THREE.Group();
      this.laptopRig.position.set(0.42, 0, -0.03);
      this.laptopRig.rotation.y = -0.18;
      this.protoRoot.add(this.laptopRig);

      // Kraft riser box (matches the Dasani carton under the laptop in proto_front.jpg)
      const riserW = 0.36, riserH = 0.235, riserD = 0.27;
      const riserBox = new THREE.Mesh(new RoundedBoxGeometry(riserW, riserH, riserD, 2, 0.0025), this.mats.cardboardKraft);
      riserBox.position.y = riserH / 2;
      riserBox.castShadow = true; riserBox.receiveShadow = true;
      this.laptopRig.add(riserBox);

      // 15.6" Matte-Black Laptop (0.358 x 0.245 m)
      const lapBase = new THREE.Mesh(new RoundedBoxGeometry(0.358, 0.014, 0.245, 2, 0.002), this.mats.nylonBlack);
      lapBase.position.set(0, riserH + 0.007, 0.01);
      lapBase.castShadow = true;
      const lapDeck = new THREE.Mesh(
        new THREE.PlaneGeometry(0.31, 0.115),
        new THREE.MeshStandardMaterial({ color: 0x111419, roughness: 0.75, metalness: 0.1 })
      );
      lapDeck.rotation.x = -Math.PI / 2;
      lapDeck.position.set(0, riserH + 0.0145, -0.015);

      const lidPivot = new THREE.Group();
      lidPivot.position.set(0, riserH + 0.014, -0.11);
      lidPivot.rotation.x = -0.20;
      const lidShell = new THREE.Mesh(new RoundedBoxGeometry(0.358, 0.232, 0.007, 2, 0.002), this.mats.nylonBlack);
      lidShell.position.y = 0.116;
      lidShell.castShadow = true;
      const lidScreen = new THREE.Mesh(
        new THREE.PlaneGeometry(0.340, 0.208),
        new THREE.MeshStandardMaterial({
          map: EcoTex.laptopScreen(),
          emissiveMap: EcoTex.laptopScreen(),
          emissive: new THREE.Color(0xffffff),
          emissiveIntensity: 0.55,
          roughness: 0.38
        })
      );
      lidScreen.position.set(0, 0.118, 0.0038);
      lidPivot.add(lidShell, lidScreen);
      this.laptopRig.add(lapBase, lapDeck, lidPivot);

      // Matte-black USB-A -> USB-B serial cable from Laptop to Arduino Uno
      const usbCurve = new THREE.CatmullRomCurve3([
        new THREE.Vector3(0.24, 0.245, -0.02),
        new THREE.Vector3(0.21, 0.20, -0.12),
        new THREE.Vector3(0.195, 0.34, -0.11),
        new THREE.Vector3(D.upW / 2 - 0.005, D.loH + D.upH / 2 + 0.005, -0.055)
      ]);
      this.usbCable = new THREE.Mesh(new THREE.TubeGeometry(usbCurve, 28, 0.0024, 8, false), this.mats.rubberCord);
      this.usbCable.castShadow = true;
      this.protoRoot.add(this.usbCable);

      // Finalize single-draw-call InstancedMesh for M3 Phillips screws
      this._buildInstancedScrews();
    }

    _buildFrontFaceWithCutouts(group, D, mat) {
      // Build front panel from 5 edge-matched strips leaving true physical openings for LCD & Door
      const w = D.upW, h = D.upH, t = D.upWall;
      const doorTop = D.doorY + D.doorH / 2, doorBot = D.doorY - D.doorH / 2;
      const doorL = D.doorX - D.doorW / 2, doorR = D.doorX + D.doorW / 2;
      const lcdTop = D.lcdY + 0.013, lcdBot = D.lcdY - 0.013;
      const lcdL = D.lcdX - 0.036, lcdR = D.lcdX + 0.036;

      const addRect = (x0, x1, y0, y1) => {
        const rw = x1 - x0, rh = y1 - y0;
        if (rw <= 0.002 || rh <= 0.002) return;
        const m = new THREE.Mesh(new RoundedBoxGeometry(rw, rh, t, 1, 0.001), mat);
        m.position.set((x0 + x1) / 2, (y0 + y1) / 2, 0);
        m.castShadow = true; m.receiveShadow = true;
        group.add(m);
      };

      // Top strip above LCD
      addRect(-w / 2, w / 2, lcdTop, h / 2);
      // LCD band: left & right of LCD opening
      addRect(-w / 2, lcdL, lcdBot, lcdTop);
      addRect(lcdR, w / 2, lcdBot, lcdTop);
      // Middle band between LCD bottom and Door top
      addRect(-w / 2, w / 2, doorTop, lcdBot);
      // Door band: left & right of Door opening
      addRect(-w / 2, doorL, doorBot, doorTop);
      addRect(doorR, w / 2, doorBot, doorTop);
      // Bottom band below Door
      addRect(-w / 2, w / 2, -h / 2, doorBot);
    }

    _makeSticker(dataUri, w, h, round = false) {
      const tex = EcoTex.imageTexture(dataUri);
      const mat = new THREE.MeshStandardMaterial({
        map: tex,
        roughness: 0.55,
        metalness: 0.0,
        transparent: round,
        alphaTest: round ? 0.08 : 0
      });
      return new THREE.Mesh(round ? new THREE.CircleGeometry(w / 2, 32) : new THREE.PlaneGeometry(w, h), mat);
    }

    _addTapeStrip(parent, w, h, d, x, y, z) {
      const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), this.mats.tapeBlack.clone());
      m.position.set(x, y, z);
      parent.add(m);
    }

    _createMG996R() {
      // Datasheet MG996R: 40.7 x 19.7 x 42.9 mm
      const g = new THREE.Group();
      const body = new THREE.Mesh(new RoundedBoxGeometry(0.0407, 0.037, 0.0197, 2, 0.0012), this.mats.nylonBlack);
      const ears = new THREE.Mesh(new RoundedBoxGeometry(0.054, 0.0028, 0.0197, 1, 0.0005), this.mats.nylonBlack);
      ears.position.y = 0.009;
      const topCap = new THREE.Mesh(new RoundedBoxGeometry(0.0405, 0.006, 0.0195, 2, 0.001), this.mats.nylonBlack);
      topCap.position.y = 0.020;
      const spline = new THREE.Mesh(new THREE.CylinderGeometry(0.003, 0.003, 0.005, 14), this.mats.brass);
      spline.position.set(0.010, 0.0245, 0);
      const horn = new THREE.Mesh(new THREE.CylinderGeometry(0.010, 0.010, 0.0022, 18), this.mats.brushedAlu);
      horn.position.set(0.010, 0.026, 0);
      const lblTex = EcoTex.label("MG996R", "TowerPro Metal Gear", "#11161d", "#7dd3fc");
      const sticker = new THREE.Mesh(
        new THREE.PlaneGeometry(0.034, 0.016),
        new THREE.MeshStandardMaterial({ map: lblTex, roughness: 0.5 })
      );
      sticker.position.set(0, 0, 0.010);
      g.add(body, ears, topCap, spline, horn, sticker);
      return g;
    }

    _createArduinoUno() {
      // Arduino Uno R3: 68.6 x 53.4 mm
      const g = new THREE.Group();
      const maps = EcoTex.pcb("uno");
      const pcb = new THREE.Mesh(
        new RoundedBoxGeometry(0.0686, 0.0016, 0.0534, 1, 0.0004),
        new THREE.MeshStandardMaterial({ map: maps.map, roughnessMap: maps.orm, metalnessMap: maps.orm, roughness: 1, metalness: 1 })
      );
      g.add(pcb);
      // USB-B connector (12 x 11 x 16 mm)
      const usb = new THREE.Mesh(new RoundedBoxGeometry(0.016, 0.011, 0.012, 1, 0.0006), this.mats.brushedAlu);
      usb.position.set(-0.029, 0.006, -0.014);
      // DC Barrel Jack (14 x 11 x 9 mm)
      const dc = new THREE.Mesh(new RoundedBoxGeometry(0.014, 0.011, 0.009, 1, 0.0006), this.mats.nylonBlack);
      dc.position.set(-0.028, 0.006, 0.018);
      // ATmega328P 28-pin DIP IC
      const dip = new THREE.Mesh(new THREE.BoxGeometry(0.035, 0.004, 0.008), this.mats.nylonBlack);
      dip.position.set(0.010, 0.003, 0.008);
      // Pin headers
      const hdrA = new THREE.Mesh(new THREE.BoxGeometry(0.046, 0.0085, 0.0025), this.mats.nylonBlack);
      hdrA.position.set(0.008, 0.005, -0.024);
      const hdrB = new THREE.Mesh(new THREE.BoxGeometry(0.038, 0.0085, 0.0025), this.mats.nylonBlack);
      hdrB.position.set(0.012, 0.005, 0.024);
      // SMD status LEDs (ON green + TX amber — subtle HDR emissive)
      this.ardOnLed = new THREE.Mesh(
        new THREE.BoxGeometry(0.0022, 0.0012, 0.0016),
        new THREE.MeshStandardMaterial({ color: 0x22c55e, emissive: 0x22c55e, emissiveIntensity: 1.6 })
      );
      this.ardOnLed.position.set(0.024, 0.0016, -0.008);
      this.ardTxLedMat = new THREE.MeshStandardMaterial({ color: 0xf59e0b, emissive: 0xf59e0b, emissiveIntensity: 0.2 });
      const txLed = new THREE.Mesh(new THREE.BoxGeometry(0.0022, 0.0012, 0.0016), this.ardTxLedMat);
      txLed.position.set(-0.008, 0.0016, -0.010);
      g.add(usb, dc, dip, hdrA, hdrB, this.ardOnLed, txLed);
      return g;
    }

    _buildHCSR04Array(quadCoords) {
      // 4x HC-SR04: 45 x 20 mm PCB + 8 instanced 16 mm ultrasonic cans
      const maps = EcoTex.pcb("hcsr04");
      const pcbMat = new THREE.MeshStandardMaterial({ map: maps.map, roughnessMap: maps.orm, metalnessMap: maps.orm, roughness: 1, metalness: 1 });
      const pcbGeo = new THREE.BoxGeometry(0.045, 0.0016, 0.020);
      const canGeo = new THREE.CylinderGeometry(0.008, 0.008, 0.012, 20);
      const canInst = new THREE.InstancedMesh(canGeo, this.mats.brushedAlu, 8);
      const dummy = new THREE.Object3D();

      quadCoords.forEach(([qx, qz], i) => {
        const pcb = new THREE.Mesh(pcbGeo, pcbMat);
        pcb.position.set(qx, 0, qz);
        this._hcsr04Group.add(pcb);
        [-0.013, 0.013].forEach((ox, j) => {
          dummy.position.set(qx + ox, -0.0065, qz);
          dummy.updateMatrix();
          canInst.setMatrixAt(i * 2 + j, dummy.matrix);
        });
        // Subtle ultrasonic measurement ring (only shown when sonarActive)
        const wave = new THREE.Mesh(
          new THREE.RingGeometry(0.016, 0.020, 24),
          new THREE.MeshBasicMaterial({ color: 0x7dd3fc, side: THREE.DoubleSide, transparent: true, opacity: 0 })
        );
        wave.rotation.x = -Math.PI / 2;
        wave.position.set(qx, -0.015, qz);
        this._hcsr04Group.add(wave);
        this.sonarWaves.push(wave);
      });
      canInst.instanceMatrix.needsUpdate = true;
      this._hcsr04Group.add(canInst);
    }

    _buildWireHarness(D, quadCoords) {
      const harness = new THREE.Group();
      this.internalsGroup.add(harness);
      const ardPos = new THREE.Vector3(D.upW / 2 - 0.022, -0.015, -0.025);
      const trunk = new THREE.Vector3(0.095, -D.upH / 2 + 0.032, -0.035);

      const addWire = (pts, hex, r = 0.0012) => {
        const curve = new THREE.CatmullRomCurve3(pts);
        const m = new THREE.Mesh(
          new THREE.TubeGeometry(curve, 18, r, 6, false),
          new THREE.MeshStandardMaterial({ color: hex, roughness: 0.58, metalness: 0.0 })
        );
        harness.add(m);
      };

      // Power & PWM bundle from Arduino -> trunk -> Pan/Tilt MG996R servos
      addWire([ardPos, trunk, new THREE.Vector3(0.02, -D.upH / 2 + 0.038, -0.015)], 0xdc2626, 0.0014); // 5V red
      addWire([ardPos.clone().add(new THREE.Vector3(0, 0.004, 0.006)), trunk.clone().add(new THREE.Vector3(0, 0.003, 0.004)), new THREE.Vector3(0.02, -D.upH / 2 + 0.042, -0.012)], 0x18181b, 0.0014); // GND black
      addWire([ardPos.clone().add(new THREE.Vector3(0, 0.006, -0.012)), trunk.clone().add(new THREE.Vector3(0, 0.005, 0)), new THREE.Vector3(0.015, -D.upH / 2 + 0.048, -0.01)], 0xf59e0b, 0.0012); // Pan PWM amber
      addWire([ardPos.clone().add(new THREE.Vector3(0, 0.006, -0.016)), trunk.clone().add(new THREE.Vector3(0, 0.007, 0.003)), new THREE.Vector3(0.045, -D.upH / 2 + 0.095, 0)], 0xf97316, 0.0012); // Tilt PWM orange

      // I2C bundle to front LCD1602 & Keypad
      const frontTap = new THREE.Vector3(0.075, 0.055, D.upD / 2 - 0.028);
      addWire([ardPos.clone().add(new THREE.Vector3(0, 0.008, 0.02)), new THREE.Vector3(0.13, 0.04, 0.06), frontTap, new THREE.Vector3(D.lcdX, D.lcdY, D.upD / 2 - 0.016)], 0x3b82f6, 0.0012);
      addWire([ardPos.clone().add(new THREE.Vector3(0, 0.008, 0.024)), new THREE.Vector3(0.13, 0.044, 0.063), frontTap.clone().add(new THREE.Vector3(0, 0.004, 0)), new THREE.Vector3(D.lcdX, D.lcdY + 0.005, D.upD / 2 - 0.016)], 0x22c55e, 0.0012);

      // Ultrasonic signal leads to the 4 HC-SR04 modules
      quadCoords.forEach(([qx, qz], idx) => {
        addWire([
          trunk.clone().add(new THREE.Vector3(-idx * 0.003, -0.008, 0)),
          new THREE.Vector3(qx * 0.5, -D.upH / 2 + 0.014, qz * 0.5),
          new THREE.Vector3(qx, -D.upH / 2 + 0.012, qz)
        ], idx % 2 === 0 ? 0x38bdf8 : 0xa3e635, 0.0010);
      });

      // Molded black cable ties around main trunk
      [trunk, new THREE.Vector3(0.13, 0.042, 0.061)].forEach(tp => {
        const tie = new THREE.Mesh(new THREE.TorusGeometry(0.0065, 0.0016, 8, 16), this.mats.nylonBlack);
        tie.position.copy(tp);
        tie.rotation.y = Math.PI / 4;
        harness.add(tie);
      });
    }

    _buildInstancedScrews() {
      // M3 pan-head screws across Arduino standoffs & frame brackets (1 draw call)
      const D = this.dims;
      const headGeo = new THREE.CylinderGeometry(0.0026, 0.0026, 0.0018, 12);
      const count = 16;
      const inst = new THREE.InstancedMesh(headGeo, this.mats.brushedAlu, count);
      const dummy = new THREE.Object3D();
      const pts = [
        // Bridge mounting screws
        [-D.upW / 2 + 0.022, -D.upH / 2 + 0.026, -0.022],
        [-D.upW / 2 + 0.022, -D.upH / 2 + 0.026,  0.022],
        [ D.upW / 2 - 0.022, -D.upH / 2 + 0.026, -0.022],
        [ D.upW / 2 - 0.022, -D.upH / 2 + 0.026,  0.022],
        // Pan servo ear screws
        [-0.023, -D.upH / 2 + 0.057, -0.006],
        [-0.023, -D.upH / 2 + 0.057,  0.006],
        [ 0.023, -D.upH / 2 + 0.057, -0.006],
        [ 0.023, -D.upH / 2 + 0.057,  0.006],
        // Arduino 4 corner standoff screws (rotated on right wall)
        [D.upW / 2 - 0.012, -0.015 + 0.022, -0.038 - 0.028],
        [D.upW / 2 - 0.012, -0.015 + 0.022, -0.038 + 0.028],
        [D.upW / 2 - 0.012, -0.015 - 0.022, -0.038 - 0.028],
        [D.upW / 2 - 0.012, -0.015 - 0.022, -0.038 + 0.028],
        // Overhead camera bracket screws
        [-0.026, D.upH / 2 - 0.014, 0.012],
        [ 0.026, D.upH / 2 - 0.014, 0.012],
        // Interlock switch screws
        [D.upW / 2 - 0.042, -0.075, -D.upD / 2 + 0.016],
        [D.upW / 2 - 0.030, -0.075, -D.upD / 2 + 0.016]
      ];
      pts.forEach((p, i) => {
        dummy.position.set(p[0], p[1], p[2]);
        dummy.rotation.set(0, 0, i >= 8 && i < 12 ? Math.PI / 2 : 0);
        dummy.updateMatrix();
        inst.setMatrixAt(i, dummy.matrix);
      });
      inst.instanceMatrix.needsUpdate = true;
      this.internalsGroup.add(inst);
    }

    // ========================================================================
    //  P0.a: PRODUCTION CONCEPT (NOT BUILT) — RASPBERRY PI 4B + EXTENSION HEAD
    // ========================================================================
    _initConceptModel() {
      this.conceptRoot = new THREE.Group();
      this.conceptRoot.visible = false;
      this.scene.add(this.conceptRoot);

      // Existing single-body campus waste bin (brushed stainless / dark powder-coat) + 4-liner insert
      const binH = 0.36, binW = 0.36, binD = 0.34;
      this.conceptBaseGroup = new THREE.Group();
      this.conceptBaseGroup.position.set(0, binH / 2, 0);
      this.conceptRoot.add(this.conceptBaseGroup);

      this.conceptBaseShell = new THREE.Mesh(
        new RoundedBoxGeometry(binW, binH, binD, 3, 0.018),
        new THREE.MeshStandardMaterial({
          color: 0x2c333b,
          roughnessMap: EcoTex.microRoughness(71, 0.52, 0.14, 4),
          roughness: 0.95,
          metalness: 0.45,
          transparent: true,
          opacity: 1.0
        })
      );
      this.conceptBaseShell.castShadow = true; this.conceptBaseShell.receiveShadow = true;
      this.conceptBaseGroup.add(this.conceptBaseShell);

      // Internal 4-liner divider frame inside single-chamber campus bin
      const dividerFrame = new THREE.Group();
      const catArr = [CATEGORIES.paper, CATEGORIES.metal, CATEGORIES.plastic, CATEGORIES.other];
      [[-0.08, -0.075], [0.08, -0.075], [0.08, 0.075], [-0.08, 0.075]].forEach(([lx, lz], i) => {
        const liner = new THREE.Mesh(
          new RoundedBoxGeometry(0.145, 0.31, 0.135, 2, 0.008),
          new THREE.MeshStandardMaterial({ color: catArr[i].color, roughness: 0.72, metalness: 0.02 })
        );
        liner.position.set(lx, -0.01, lz);
        dividerFrame.add(liner);
      });
      this.conceptBaseGroup.add(dividerFrame);

      // Clamping Extension Collar
      this.conceptCollar = new THREE.Mesh(
        new RoundedBoxGeometry(binW + 0.024, 0.028, binD + 0.024, 3, 0.008),
        this.mats.conceptCollar
      );
      this.conceptCollar.position.set(0, binH + 0.012, 0);
      this.conceptCollar.castShadow = true;
      this.conceptRoot.add(this.conceptCollar);

      // Compact Top-Extension Head (0.36 x 0.25 x 0.34 m)
      const headH = 0.25;
      this.conceptHead = new THREE.Group();
      this.conceptHead.position.set(0, binH + 0.026 + headH / 2, 0);
      this.conceptRoot.add(this.conceptHead);

      this.conceptHeadShell = new THREE.Mesh(
        new RoundedBoxGeometry(binW, headH, binD, 3, 0.016),
        this.mats.conceptShell
      );
      this.conceptHeadShell.castShadow = true;
      this.conceptHead.add(this.conceptHeadShell);

      // Concept Front UI Display + Intake Flap
      this.conceptDisplayHelper = EcoTex.createConceptDisplay();
      const cScreen = new THREE.Mesh(
        new THREE.PlaneGeometry(0.095, 0.062),
        new THREE.MeshStandardMaterial({
          map: this.conceptDisplayHelper.texture,
          emissiveMap: this.conceptDisplayHelper.texture,
          emissive: new THREE.Color(0xffffff),
          emissiveIntensity: 1.1,
          roughness: 0.3
        })
      );
      cScreen.position.set(-0.075, 0.055, binD / 2 + 0.001);
      const cFlap = new THREE.Mesh(
        new RoundedBoxGeometry(0.165, 0.095, 0.006, 2, 0.002),
        this.mats.darkAnodized
      );
      cFlap.position.set(0.01, -0.035, binD / 2 + 0.002);
      this.conceptHead.add(cScreen, cFlap);

      // Internal Raspberry Pi 4B (85 x 56 mm) + 30 mm PWM Fan + PCA9685 (62.5 x 25.4 mm)
      const piMaps = EcoTex.pcb("pi");
      this.piBoardGroup = new THREE.Group();
      this.piBoardGroup.position.set(-0.145, 0.015, -0.02);
      this.piBoardGroup.rotation.z = Math.PI / 2;
      const piPcb = new THREE.Mesh(
        new RoundedBoxGeometry(0.085, 0.0016, 0.056, 1, 0.0005),
        new THREE.MeshStandardMaterial({ map: piMaps.map, roughnessMap: piMaps.orm, metalnessMap: piMaps.orm, roughness: 1, metalness: 1 })
      );
      this.piBoardGroup.add(piPcb);
      [-0.018, 0.0, 0.018].forEach((pz, idx) => {
        const port = new THREE.Mesh(new THREE.BoxGeometry(0.016, idx === 2 ? 0.013 : 0.015, 0.014), this.mats.brushedAlu);
        port.position.set(0.036, 0.008, pz);
        this.piBoardGroup.add(port);
      });
      // Heatsink + 30 mm cooling fan
      this.piFan = new THREE.Group();
      this.piFan.position.set(-0.008, 0.010, 0);
      const hub = new THREE.Mesh(new THREE.CylinderGeometry(0.006, 0.006, 0.005, 14), this.mats.nylonBlack);
      this.piFan.add(hub);
      for (let b = 0; b < 5; b++) {
        const bl = new THREE.Mesh(new THREE.BoxGeometry(0.013, 0.0012, 0.004), this.mats.nylonBlack);
        const a = (b / 5) * Math.PI * 2;
        bl.position.set(Math.cos(a) * 0.008, 0, Math.sin(a) * 0.008);
        bl.rotation.y = -a;
        this.piFan.add(bl);
      }
      this.piBoardGroup.add(this.piFan);
      this.conceptHead.add(this.piBoardGroup);

      // PCA9685 16-CH PWM Driver PCB
      const pcaMaps = EcoTex.pcb("pca");
      const pcaBoard = new THREE.Mesh(
        new RoundedBoxGeometry(0.0625, 0.0016, 0.0254, 1, 0.0005),
        new THREE.MeshStandardMaterial({ map: pcaMaps.map, roughnessMap: pcaMaps.orm, metalnessMap: pcaMaps.orm, roughness: 1, metalness: 1 })
      );
      pcaBoard.position.set(-0.145, -0.065, -0.02);
      pcaBoard.rotation.z = Math.PI / 2;
      this.conceptHead.add(pcaBoard);

      // Internal Pan-Tilt chute inside concept head
      const cPan = this._createMG996R();
      cPan.position.set(0, -0.065, 0);
      const cScoop = new THREE.Mesh(new RoundedBoxGeometry(0.12, 0.035, 0.13, 2, 0.004), this.mats.ladlePlastic);
      cScoop.position.set(0, -0.015, 0);
      this.conceptHead.add(cPan, cScoop);
    }

    // ========================================================================
    //  WASTE PROPS & CAMPUS p-MEDIAN NETWORK
    // ========================================================================
    _initWasteProps() {
      this.wasteContainer = new THREE.Group();
      this.wasteContainer.visible = false;
      this.upperGroup.add(this.wasteContainer);

      const rough = EcoTex.microRoughness(83, 0.55, 0.18, 1);
      this.wasteModels = {};

      // PET Bottle (~180 mm tall, Ø 56 mm — no costly transmission pass)
      const bottle = new THREE.Group();
      const petMat = new THREE.MeshStandardMaterial({
        color: 0x7dd3fc, roughnessMap: rough, roughness: 0.35, metalness: 0.05, transparent: true, opacity: 0.78
      });
      const bBody = new THREE.Mesh(new CylinderOrLatheBottle(), petMat);
      const bCap = new THREE.Mesh(new THREE.CylinderGeometry(0.014, 0.014, 0.012, 16), new THREE.MeshStandardMaterial({ color: 0x1d4ed8, roughness: 0.55 }));
      bCap.position.y = 0.082;
      bottle.add(bBody, bCap);
      bottle.rotation.z = Math.PI * 0.42;
      this.wasteModels.plastic = bottle;

      // Aluminum Can (Ø 58 x 115 mm)
      const can = new THREE.Group();
      const canBody = new THREE.Mesh(
        new THREE.CylinderGeometry(0.028, 0.028, 0.105, 22),
        new THREE.MeshStandardMaterial({ color: 0xd97706, roughnessMap: rough, roughness: 0.38, metalness: 0.85 })
      );
      const canLid = new THREE.Mesh(new THREE.CylinderGeometry(0.026, 0.028, 0.006, 22), this.mats.brushedAlu);
      canLid.position.y = 0.055;
      can.add(canBody, canLid);
      can.rotation.z = Math.PI * 0.46;
      this.wasteModels.metal = can;

      // Paper Cup (Ø 72 x 92 mm)
      const cup = new THREE.Mesh(
        new THREE.CylinderGeometry(0.035, 0.025, 0.090, 18),
        new THREE.MeshStandardMaterial({ color: 0xf1f5f9, roughness: 0.88, metalness: 0.0 })
      );
      cup.rotation.z = Math.PI * 0.36;
      this.wasteModels.paper = cup;

      // Other / Mixed item
      const other = new THREE.Mesh(
        new THREE.DodecahedronGeometry(0.036, 0),
        new THREE.MeshStandardMaterial({ color: 0x8b5cf6, roughness: 0.72, metalness: 0.05 })
      );
      this.wasteModels.other = other;

      Object.values(this.wasteModels).forEach(m => { m.visible = false; this.wasteContainer.add(m); });

      function CylinderOrLatheBottle() {
        const pts = [
          new THREE.Vector2(0.001, -0.075),
          new THREE.Vector2(0.027, -0.075),
          new THREE.Vector2(0.028,  0.030),
          new THREE.Vector2(0.013,  0.065),
          new THREE.Vector2(0.013,  0.078)
        ];
        return new THREE.LatheGeometry(pts, 20);
      }
    }

    _initCampusNetwork() {
      // Architectural tabletop scale model on desk for Slides 10 & 13 (p-median optimization)
      this.campusGroup = new THREE.Group();
      this.campusGroup.position.set(0.04, 0.002, 0.0);
      this.campusGroup.visible = false;
      this.scene.add(this.campusGroup);

      const matBlock = new THREE.MeshStandardMaterial({ color: 0x26303d, roughness: 0.78, metalness: 0.1 });
      const blocks = [
        [-0.42, 0.045, -0.22, 0.20, 0.09, 0.14],
        [ 0.44, 0.055, -0.20, 0.22, 0.11, 0.15],
        [-0.44, 0.038,  0.20, 0.18, 0.076, 0.16],
        [ 0.40, 0.042,  0.22, 0.22, 0.084, 0.13],
        [ 0.02, 0.035, -0.32, 0.28, 0.07, 0.12]
      ];
      blocks.forEach(([x, y, z, w, h, d]) => {
        const b = new THREE.Mesh(new RoundedBoxGeometry(w, h, d, 2, 0.004), matBlock);
        b.position.set(x, y, z);
        b.castShadow = true; b.receiveShadow = true;
        this.campusGroup.add(b);
      });

      const pinMat = new THREE.MeshStandardMaterial({ color: 0x2e9e6a, emissive: 0x2e9e6a, emissiveIntensity: 0.9, roughness: 0.4 });
      [[-0.28, -0.15], [0.30, -0.14], [-0.30, 0.16], [0.28, 0.18], [0.02, -0.24]].forEach(([nx, nz]) => {
        const pin = new THREE.Mesh(new THREE.CylinderGeometry(0.012, 0.015, 0.036, 16), pinMat);
        pin.position.set(nx, 0.018, nz);
        this.campusGroup.add(pin);
        const arc = new THREE.QuadraticBezierCurve3(
          new THREE.Vector3(nx, 0.036, nz),
          new THREE.Vector3(nx * 0.5, 0.18, nz * 0.5),
          new THREE.Vector3(0, 0.12, 0)
        );
        const ln = new THREE.Line(
          new THREE.BufferGeometry().setFromPoints(arc.getPoints(24)),
          new THREE.LineBasicMaterial({ color: 0x5eead4, transparent: true, opacity: 0.55 })
        );
        this.campusGroup.add(ln);
      });
    }

    // ========================================================================
    //  P0.d & P1: OPTIONAL AUTHORED GLB / HDR LOADER
    // ========================================================================
    _loadOptionalAssets() {
      const ca = (window.ECOFLOW_CONFIG && window.ECOFLOW_CONFIG.customAssets) || {};
      if (ca.studioHdr && ADDONS.HDRLoader) {
        try {
          new ADDONS.HDRLoader().load(ca.studioHdr, (tex) => {
            tex.mapping = THREE.EquirectangularReflectionMapping;
            this.scene.environment = tex;
          }, undefined, () => {});
        } catch (_) {}
      }
      if (ca.prototypeGlb && ADDONS.GLTFLoader) {
        try {
          new ADDONS.GLTFLoader().load(ca.prototypeGlb, (gltf) => {
            this.authoredProto = gltf.scene;
            this.protoRoot.visible = false;
            this.scene.add(this.authoredProto);
          }, undefined, () => {});
        } catch (_) {}
      }
    }

    // ========================================================================
    //  INTERACTION & VISIBILITY LIFECYCLE
    // ========================================================================
    _initInteraction() {
      window.addEventListener("resize", () => {
        const w = window.innerWidth, h = window.innerHeight;
        this._applyViewOffset();
        this.renderer.setSize(w, h);
        if (this.composer) this.composer.setSize(w, h);
      });

      document.addEventListener("visibilitychange", () => {
        this.isPaused = document.hidden;
        if (!this.isPaused) this.lastTime = performance.now() * 0.001;
      });

      window.addEventListener("pointermove", (e) => {
        if (!this.isDragging) return;
        const dx = e.clientX - this.lastPointer.x;
        const dy = e.clientY - this.lastPointer.y;
        this.targetYaw += dx * 0.007;
        this.targetPitch = Math.max(-0.42, Math.min(0.55, this.targetPitch + dy * 0.005));
        this.lastPointer = { x: e.clientX, y: e.clientY };
      });

      this.canvas.addEventListener("pointerdown", (e) => {
        this.isDragging = true;
        this.lastPointer = { x: e.clientX, y: e.clientY };
      });
      window.addEventListener("pointerup", () => { this.isDragging = false; });
      this.canvas.addEventListener("wheel", (e) => {
        if (!this.freeOrbit) return;
        e.preventDefault();
        this.targetZoom = Math.max(0.68, Math.min(1.45, this.targetZoom + e.deltaY * 0.0008));
      }, { passive: false });
    }

    // ========================================================================
    //  PUBLIC API (BACKWARD-COMPATIBLE WITH ALL 14 SLIDES & SHORTCUTS)
    // ========================================================================
    updateLCD(line1, line2 = "") {
      if (this.lcdHelper) this.lcdHelper.draw(line1, line2);
      if (this.conceptDisplayHelper) this.conceptDisplayHelper.draw(line1, line2);
    }

    setExploded(amount, duration = 0.95) {
      this.explodeAmount = amount;
      const D = this.dims;
      const shellOp = 1.0 - amount * 0.86;
      const spread = amount * 0.14;

      // Prototype panels spread outward cleanly in meters
      gsap.to(this.upperFrontGroup.position, { z: D.upD / 2 + spread * 1.25, duration, ease: "power3.inOut" });
      gsap.to(this.upBack.position,  { z: -D.upD / 2 - spread, duration, ease: "power3.inOut" });
      gsap.to(this.upLeft.position,  { x: -D.upW / 2 - spread, duration, ease: "power3.inOut" });
      gsap.to(this.upRight.position, { x:  D.upW / 2 + spread, duration, ease: "power3.inOut" });
      gsap.to(this.upTopGroup.position, { y: D.upH / 2 + spread * 0.9, duration, ease: "power3.inOut" });

      gsap.to(this.loFront.position, { z:  D.loD / 2 + spread * 1.1, duration, ease: "power3.inOut" });
      gsap.to(this.loBack.position,  { z: -D.loD / 2 - spread * 0.9, duration, ease: "power3.inOut" });
      gsap.to(this.loLeft.position,  { x: -D.loW / 2 - spread * 0.9, duration, ease: "power3.inOut" });
      gsap.to(this.loRight.position, { x:  D.loW / 2 + spread * 0.9, duration, ease: "power3.inOut" });

      gsap.to(this.upperGroup.position, { y: D.loH + D.upH / 2 + amount * 0.085, duration, ease: "power3.inOut" });

      [this.upFrontMat, this.upBack.material, this.upLeft.material, this.upRight.material,
       this.upTopFlapL.material, this.upTopFlapR.material, this.upTopTape.material,
       this.loFront.material, this.loBack.material, this.loLeft.material, this.loRight.material
      ].forEach(m => gsap.to(m, { opacity: shellOp, duration: duration * 0.8 }));

      // Concept head shell transparency in X-ray
      if (this.conceptHeadShell) {
        gsap.to(this.conceptHeadShell.material, { opacity: 1.0 - amount * 0.82, duration: duration * 0.8 });
        gsap.to(this.conceptBaseShell.material, { opacity: 1.0 - amount * 0.78, duration: duration * 0.8 });
        gsap.to(this.conceptHead.position, { y: 0.36 + 0.026 + 0.125 + amount * 0.08, duration, ease: "power3.inOut" });
      }
    }

    setPhaseMode(mode, instant = false) {
      this.phaseMode = mode === "pi" ? "pi" : "poc";
      const isConcept = this.phaseMode === "pi";
      this.protoRoot.visible = !isConcept;
      this.conceptRoot.visible = isConcept;
      this.riserContactShadow.visible = !isConcept;
      if (this.onModeChange) this.onModeChange(this.phaseMode, instant);
    }

    setCampusMode(visible) {
      this.campusVisible = visible;
      this.campusGroup.visible = visible;
      this.riserContactShadow.visible = !visible && this.phaseMode === "poc";
      if (this.laptopRig) this.laptopRig.visible = !visible;
      if (this.usbCable) this.usbCable.visible = !visible;
    }

    resetUserOrbit() {
      gsap.to(this, { targetYaw: 0, targetPitch: 0, targetZoom: 1.0, duration: 0.85, ease: "power3.inOut" });
    }

    applySlidePreset(preset, instant = false) {
      if (this.webGLFailed) return;
      this.sonarActive = !!preset.sonar;
      this.aiScanActive = !!preset.aiScan;
      this.interlockHighlight = !!preset.interlock;
      this.autoCycleSort = !!preset.autoSort;

      const dur = instant ? 0 : 0.95;
      this.setPhaseMode(preset.phase || "poc", instant);
      this.setExploded(preset.explode ?? 0, instant ? 0 : 0.95);
      this.setCampusMode(!!preset.campus);

      if (preset.lcd) this.updateLCD(preset.lcd[0], preset.lcd[1]);

      if (instant) {
        this.targetYaw = 0; this.targetPitch = 0; this.targetZoom = 1.0;
        this.userYaw = 0; this.userPitch = 0; this.userZoom = 1.0;
        this.viewShiftX = preset.shiftX ?? -0.22;
        this.targetViewShiftX = this.viewShiftX;
        this._applyViewOffset();
      } else {
        this.resetUserOrbit();
        this.targetViewShiftX = preset.shiftX ?? -0.22;
      }

      gsap.to(this.baseCamPos, {
        x: preset.cam[0], y: preset.cam[1], z: preset.cam[2],
        duration: dur, ease: "power3.inOut"
      });
      gsap.to(this.baseTarget, {
        x: preset.target[0], y: preset.target[1], z: preset.target[2],
        duration: dur, ease: "power3.inOut"
      });

      const activeRoot = this.phaseMode === "pi" ? this.conceptRoot : this.protoRoot;
      gsap.to(activeRoot.rotation, { y: preset.binRotY ?? 0, duration: dur, ease: "power3.inOut" });

      this.aiScanGroup.visible = !!preset.aiScan;
      if (preset.aiScan && !this.isSorting) {
        this.wasteContainer.visible = true;
        this.wasteContainer.position.set(0, -0.02, 0.01);
        Object.entries(this.wasteModels).forEach(([k, m]) => { m.visible = k === "plastic"; });
      } else if (!this.isSorting) {
        this.wasteContainer.visible = false;
      }
    }

    // HONESTY RULE: shows "SIMULATED" with NO confidence % or fabricated point totals
    triggerSortDemo(categoryKey, onStepChange) {
      if (this.webGLFailed || this.isSorting) return;
      const key = categoryKey || this.sortSequenceOrder[this.sortStepIndex++ % this.sortSequenceOrder.length];
      const cat = CATEGORIES[key] || CATEGORIES.plastic;
      this.isSorting = true;

      // Switch to Prototype view with cutaway so mechanism is clearly observable
      const prevPhase = this.phaseMode;
      const prevExplode = this.explodeAmount;
      if (this.phaseMode !== "poc") this.setPhaseMode("poc");
      if (this.explodeAmount < 0.65) this.setExploded(0.78, 0.6);

      const D = this.dims;
      Object.entries(this.wasteModels).forEach(([k, m]) => { m.visible = k === key; });
      this.wasteContainer.visible = true;
      this.wasteContainer.position.set(D.doorX, D.doorY, D.upD / 2 + 0.16);
      this.wasteContainer.scale.set(1, 1, 1);

      const step = (idx, text) => { if (onStepChange) onStepChange(idx, text, cat); };

      const tl = gsap.timeline({
        onComplete: () => {
          this.isSorting = false;
          this.wasteContainer.visible = false;
          this.aiScanGroup.visible = this.aiScanActive;
          if (prevPhase !== "poc") this.setPhaseMode(prevPhase);
          if (prevExplode < 0.65 && !this.autoCycleSort) this.setExploded(prevExplode, 0.75);
          step(7, "SIMULATED — Ready");
        }
      });

      // 1. Keypad entry
      tl.call(() => {
        step(1, "Keypad: Phone Entry (SIMULATED)");
        this.updateLCD("SIMULATED MODE", "PHONE ENTERED");
        gsap.fromTo(this.kpPulseMesh.material, { opacity: 0.75 }, { opacity: 0, duration: 0.35, repeat: 2 });
      });
      tl.to({}, { duration: 0.45 });

      // 2. SG90 opens flap door
      tl.call(() => {
        step(2, "SG90 Flap Door Opens (SIMULATED)");
        this.updateLCD("SIMULATED MODE", "DOOR OPEN");
      });
      tl.to(this.doorPivot.rotation, { x: -1.05, duration: 0.42, ease: "power2.out" });

      // 3. Item drops into ladle scoop, door closes, LED illuminates
      tl.call(() => step(3, "Chamber Capture (SIMULATED)"));
      tl.to(this.wasteContainer.position, { x: 0, y: -0.025, z: 0.012, duration: 0.55, ease: "power2.out" });
      tl.to(this.doorPivot.rotation, { x: 0, duration: 0.32, ease: "power2.in" });
      tl.to(this.ledStripMat, { emissiveIntensity: 1.9, duration: 0.22 });
      tl.to(this.chamberLight, { intensity: 0.75, duration: 0.22 }, "<");

      // 4. AI Classification (SIMULATED — no confidence number!)
      tl.call(() => {
        const msg = key === "other" ? "FALLBACK->OTHER" : `CLASS: ${cat.label}`;
        step(4, `MobileNetV2 -> ${cat.label} (SIMULATED)`);
        this.aiScanGroup.visible = true;
        this.updateLCD("SIMULATED AI", msg);
      });
      tl.to({}, { duration: 0.55 });
      tl.to(this.ledStripMat, { emissiveIntensity: 0.45, duration: 0.2 });
      tl.to(this.chamberLight, { intensity: 0.18, duration: 0.2 }, "<");

      // 5. Sequential MG996R Pan FIRST
      tl.call(() => {
        this.aiScanGroup.visible = false;
        step(5, `MG996R Pan -> ${cat.label} (SIMULATED)`);
        this.updateLCD("SIMULATED PAN", `TO ${cat.label}`);
      });
      tl.to(this.panPivot.rotation, { y: cat.panAngle, duration: 0.7, ease: "power2.inOut" });

      // 6. MG996R Tilt Discharge into quadrant liner
      tl.call(() => {
        step(6, "MG996R Ladle Tilt Discharge (SIMULATED)");
        this.updateLCD("SIMULATED TILT", "DISCHARGING");
      });
      tl.to(this.tiltPivot.rotation, { x: 1.48, duration: 0.48, ease: "power2.inOut" });
      const tb = this.innerBins[cat.binIdx];
      tl.to(this.wasteContainer.position, {
        x: tb.homeX * 0.85, y: -0.26, z: tb.homeZ * 0.85,
        duration: 0.48, ease: "power2.in"
      }, "-=0.22");
      tl.to(this.wasteContainer.scale, { x: 0.25, y: 0.25, z: 0.25, duration: 0.28 }, "-=0.18");

      // 7. Return home & log session
      tl.call(() => {
        this.updateLCD("SIMULATED LOG", "CSV UPDATED");
        step(7, "Session Logged to CSV (SIMULATED)");
      });
      tl.to(this.tiltPivot.rotation, { x: 0, duration: 0.45, ease: "power2.out" });
      tl.to(this.panPivot.rotation, { y: 0, duration: 0.58, ease: "power2.inOut" });
    }

    // ========================================================================
    //  RENDER LOOP (NO ENDLESS AUTO-ROTATION; SUBTLE IDLE MICRO-MOTION ONLY)
    // ========================================================================
    _animate() {
      if (this.isDisposed) return;
      requestAnimationFrame(() => this._animate());
      if (this.isPaused || this.webGLFailed) return;

      const now = performance.now() * 0.001;
      const dt = Math.min(0.05, now - this.lastTime);
      this.lastTime = now;
      this.elapsed += dt;
      const t = this.elapsed;

      // Idle micro-motion ONLY: Arduino TX heartbeat & subtle servo settle
      if (this.ardTxLedMat) {
        this.ardTxLedMat.emissiveIntensity = Math.sin(t * 9.0) > 0.65 ? 1.5 : 0.15;
      }
      if (!this.isSorting && this.tiltPivot) {
        this.tiltPivot.rotation.z = Math.sin(t * 1.6) * 0.0025;
      }
      if (this.phaseMode === "pi" && this.piFan) {
        this.piFan.rotation.y += dt * 14.0;
      }

      // Staggered HC-SR04 sonar wave indicator when active
      if (this.sonarActive) {
        this.sonarWaves.forEach((w, i) => {
          const ph = (t * 0.9 + i * 0.25) % 1;
          w.position.y = -0.015 - ph * 0.18;
          w.scale.setScalar(0.8 + ph * 1.4);
          w.material.opacity = (1 - ph) * 0.55;
        });
      } else {
        this.sonarWaves.forEach(w => { w.material.opacity = 0; });
      }

      // Interlock switch pulse on mechanical slide
      if (this.interlockIndicatorMat) {
        this.interlockIndicatorMat.emissiveIntensity = this.interlockHighlight
          ? 0.9 + Math.sin(t * 6.0) * 0.7
          : 0.25;
      }

      // Smooth view-offset shift & damped manual orbit
      const prevShift = this.viewShiftX;
      this.viewShiftX += (this.targetViewShiftX - this.viewShiftX) * 0.10;
      if (Math.abs(this.viewShiftX - prevShift) > 0.0004) {
        this._applyViewOffset();
      }

      this.userYaw += (this.targetYaw - this.userYaw) * 0.10;
      this.userPitch += (this.targetPitch - this.userPitch) * 0.10;
      this.userZoom += (this.targetZoom - this.userZoom) * 0.10;

      const offset = this.baseCamPos.clone().sub(this.baseTarget).multiplyScalar(this.userZoom);
      const cy = Math.cos(this.userYaw), sy = Math.sin(this.userYaw);
      const rx = offset.x * cy - offset.z * sy;
      const rz = offset.x * sy + offset.z * cy;
      offset.x = rx;
      offset.z = rz;
      offset.y = Math.max(-0.18, offset.y + this.userPitch * 0.55);

      this.camera.position.copy(this.baseTarget).add(offset);
      this.camera.lookAt(this.baseTarget);

      if (this.composer) {
        this.composer.render(dt);
      } else {
        this.renderer.render(this.scene, this.camera);
      }
    }
  }

  window.EcoFlow3DScene = EcoFlow3DScene;
  window.ECOFLOW_CATEGORIES = CATEGORIES;
})();
