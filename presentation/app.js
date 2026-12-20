/**
 * ============================================================================
 *  ECOFLOW — PRESENTATION CONTROLLER, SHORTCUTS & LIFECYCLE
 * ============================================================================
 *  Shortcuts:
 *    Left/Right/Space/PageUp/PageDown : Slide navigation
 *    S : Trigger simulated 3D Pan-Tilt sort
 *    X : Toggle 3D X-Ray / Exploded view
 *    H : Pure 3D view (hides slide panel, enables scroll-wheel zoom)
 *    R : Reset manual 3D orbit
 *    G : Cycle graphics quality tier (High -> Medium -> Low)
 *    Q : Toggle Jury Q&A reference drawer
 *    F : Fullscreen
 */
(function () {
  const gsap = window.gsap;
  const slides = window.ECOFLOW_SLIDES;
  const qaItems = window.ECOFLOW_QA;

  let currentIdx = 0;
  let isExplodedOverride = false;
  let isUiHidden = false;
  let scene3d = null;

  const els = {
    canvas: document.getElementById("scene3d"),
    stage: document.getElementById("slideStage"),
    panel: document.getElementById("slidePanel"),
    rubricPill: document.getElementById("rubricPill"),
    counter: document.getElementById("slideCounter"),
    dots: document.getElementById("dotTrack"),
    stageBadge: document.getElementById("stage3dBadge"),
    modeTag: document.getElementById("modeTag"),
    modeCaption: document.getElementById("modeCaption"),
    btnPrev: document.getElementById("btnPrev"),
    btnNext: document.getElementById("btnNext"),
    btnExplode: document.getElementById("btnExplode"),
    btnSort: document.getElementById("btnSort"),
    btnHideUi: document.getElementById("btnHideUi"),
    btnQuality: document.getElementById("btnQuality"),
    qualityLabel: document.getElementById("qualityLabel"),
    btnQa: document.getElementById("btnQa"),
    btnFs: document.getElementById("btnFs"),
    qaDrawer: document.getElementById("qaDrawer"),
    qaList: document.getElementById("qaList"),
    qaClose: document.getElementById("qaClose")
  };

  function updateModeIndicator(mode) {
    if (!els.modeTag || !els.modeCaption) return;
    if (mode === "pi") {
      els.modeTag.className = "mode-tag mode-concept";
      els.modeTag.textContent = "PRODUCTION CONCEPT — Concept · Not Built";
      els.modeCaption.textContent = "Illustrative model · Drag to orbit";
    } else {
      els.modeTag.className = "mode-tag mode-poc";
      els.modeTag.textContent = "PROTOTYPE (as built)";
      els.modeCaption.textContent = "Illustrative model · Drag to orbit";
    }
  }

  function updateQualityIndicator(tier) {
    if (!els.qualityLabel) return;
    const map = { high: "High", medium: "Med", low: "Low" };
    els.qualityLabel.textContent = map[tier] || tier;
  }

  function init() {
    scene3d = new window.EcoFlow3DScene(els.canvas, {
      onModeChange: (m) => updateModeIndicator(m),
      onQualityChange: (q) => updateQualityIndicator(q)
    });

    // Fallback to legacy renderer if new pipeline failed to initialize WebGL
    if (scene3d.webGLFailed && window.EcoFlow3DSceneLegacy) {
      try { scene3d = new window.EcoFlow3DSceneLegacy(els.canvas); } catch (_) {}
    }

    els.dots.innerHTML = slides.map((s, i) =>
      `<button class="nav-dot" data-idx="${i}" title="${i + 1}. ${s.title}" aria-label="Slide ${i + 1}: ${s.title}"></button>`
    ).join("");

    els.dots.addEventListener("click", (e) => {
      const btn = e.target.closest(".nav-dot");
      if (btn) goToSlide(Number(btn.dataset.idx));
    });

    els.qaList.innerHTML = qaItems.map(item => `
      <div class="qa-card">
        <strong>Q: ${item.q}</strong>
        <p>${item.a}</p>
      </div>
    `).join("");

    els.btnPrev.addEventListener("click", prevSlide);
    els.btnNext.addEventListener("click", nextSlide);
    els.btnExplode.addEventListener("click", toggleExplode);
    els.btnSort.addEventListener("click", () => runSortDemo());
    els.btnHideUi.addEventListener("click", toggleHideUi);
    if (els.btnQuality) {
      els.btnQuality.addEventListener("click", () => {
        if (scene3d && scene3d.cycleQuality) scene3d.cycleQuality();
      });
    }
    els.btnQa.addEventListener("click", toggleQaDrawer);
    els.qaClose.addEventListener("click", toggleQaDrawer);
    els.qaDrawer.addEventListener("click", (e) => {
      if (e.target === els.qaDrawer) toggleQaDrawer();
    });
    els.btnFs.addEventListener("click", toggleFullscreen);

    window.addEventListener("keydown", (e) => {
      if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;
      const key = e.key;
      if (key === "Escape" && els.qaDrawer.classList.contains("open")) {
        toggleQaDrawer();
        return;
      }
      if (key === "ArrowRight" || key === "PageDown" || key === " ") {
        e.preventDefault();
        nextSlide();
      } else if (key === "ArrowLeft" || key === "PageUp") {
        e.preventDefault();
        prevSlide();
      } else if (key === "Home") {
        goToSlide(0);
      } else if (key === "End") {
        goToSlide(slides.length - 1);
      } else if (key.toLowerCase() === "x") {
        toggleExplode();
      } else if (key.toLowerCase() === "s") {
        runSortDemo();
      } else if (key.toLowerCase() === "h") {
        toggleHideUi();
      } else if (key.toLowerCase() === "g") {
        if (scene3d && scene3d.cycleQuality) scene3d.cycleQuality();
      } else if (key.toLowerCase() === "q") {
        toggleQaDrawer();
      } else if (key.toLowerCase() === "f") {
        toggleFullscreen();
      } else if (key.toLowerCase() === "r") {
        if (scene3d && scene3d.resetUserOrbit) scene3d.resetUserOrbit();
      }
    });

    const hashMatch = window.location.hash.match(/slide-(\d+)/);
    const startIdx = hashMatch ? Math.max(0, Math.min(slides.length - 1, Number(hashMatch[1]) - 1)) : 0;
    goToSlide(startIdx, true);
  }

  function releaseEmbeddedMedia() {
    els.panel.querySelectorAll("video").forEach(v => {
      try {
        v.pause();
        v.removeAttribute("src");
        v.load();
      } catch (_) {}
    });
  }

  function goToSlide(idx, instant = false) {
    if (idx < 0 || idx >= slides.length) return;
    releaseEmbeddedMedia();

    currentIdx = idx;
    const slide = slides[idx];
    window.history.replaceState(null, "", `#slide-${idx + 1}`);

    els.rubricPill.textContent = slide.rubric;
    els.counter.innerHTML = `<strong>${String(idx + 1).padStart(2, "0")}</strong> / ${String(slides.length).padStart(2, "0")}`;
    els.dots.querySelectorAll(".nav-dot").forEach((d, i) => d.classList.toggle("active", i === idx));

    els.stage.classList.remove("align-left", "align-right");
    els.stage.classList.add(slide.layout || "align-left");

    els.stageBadge.classList.remove("pos-left", "pos-right");
    els.stageBadge.classList.add(slide.layout === "align-right" ? "pos-left" : "pos-right");

    isExplodedOverride = (slide.preset.explode || 0) > 0.5;
    els.btnExplode.classList.toggle("active", isExplodedOverride);
    updateModeIndicator(slide.preset.phase || "poc");
    scene3d.applySlidePreset(slide.preset, instant);

    const renderNew = () => {
      els.panel.innerHTML = slide.render();
      els.panel.scrollTop = 0;
      bindSlideInteractions();
      gsap.fromTo(
        els.panel,
        { opacity: 0, y: 12 },
        { opacity: 1, y: 0, duration: 0.35, ease: "power3.out" }
      );
    };

    if (instant) {
      renderNew();
    } else {
      gsap.to(els.panel, {
        opacity: 0,
        y: -8,
        duration: 0.16,
        ease: "power2.in",
        onComplete: renderNew
      });
    }
  }

  function bindSlideInteractions() {
    els.panel.querySelectorAll("[data-action]").forEach(btn => {
      btn.addEventListener("click", () => {
        const act = btn.dataset.action;
        if (act === "next") nextSlide();
        else if (act === "sort") runSortDemo();
        else if (act === "explode") toggleExplode();
        else if (act === "qa") toggleQaDrawer();
      });
    });

    // Hero Media Switchers (Slides 3, 5, 9)
    els.panel.querySelectorAll(".media-showcase").forEach(box => {
      const stage = box.querySelector(".media-stage");
      box.querySelectorAll(".m-tab").forEach(tab => {
        tab.addEventListener("click", () => {
          box.querySelectorAll("video").forEach(v => { try { v.pause(); } catch (_) {} });
          box.querySelectorAll(".m-tab").forEach(t => t.classList.remove("active"));
          tab.classList.add("active");
          stage.innerHTML = window.__ecoflowMediaElementHTML(tab.dataset.media, tab.dataset.type);
        });
      });
    });

    // Slide 5: Simulated 3D Sort Buttons
    els.panel.querySelectorAll("[data-sort]").forEach(btn => {
      btn.addEventListener("click", () => runSortDemo(btn.dataset.sort));
    });
  }

  function runSortDemo(categoryKey) {
    els.btnSort.classList.add("active");
    scene3d.triggerSortDemo(categoryKey, (stepIdx) => {
      const list = document.getElementById("flowStepList");
      if (list) {
        list.querySelectorAll("li").forEach(li => {
          const s = Number(li.dataset.step);
          const match = s === stepIdx || (s === 1 && stepIdx === 2) || (s === 5 && stepIdx === 6);
          li.classList.toggle("step-active", match);
        });
      }
      if (stepIdx >= 7) {
        setTimeout(() => els.btnSort.classList.remove("active"), 600);
      }
    });
  }

  function toggleExplode() {
    isExplodedOverride = !isExplodedOverride;
    els.btnExplode.classList.toggle("active", isExplodedOverride);
    scene3d.setExploded(isExplodedOverride ? 0.90 : 0, 0.9);
  }

  function toggleHideUi() {
    isUiHidden = !isUiHidden;
    els.stage.classList.toggle("hide-ui", isUiHidden);
    els.btnHideUi.classList.toggle("active", isUiHidden);
    scene3d.freeOrbit = isUiHidden;
  }

  function toggleQaDrawer() {
    const open = els.qaDrawer.classList.toggle("open");
    els.btnQa.classList.toggle("active", open);
  }

  function toggleFullscreen() {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen().catch(() => {});
    } else {
      document.exitFullscreen().catch(() => {});
    }
  }

  function nextSlide() {
    if (currentIdx < slides.length - 1) goToSlide(currentIdx + 1);
  }
  function prevSlide() {
    if (currentIdx > 0) goToSlide(currentIdx - 1);
  }

  window.addEventListener("DOMContentLoaded", init);
})();
