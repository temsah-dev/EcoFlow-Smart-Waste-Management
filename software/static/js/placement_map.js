/**
 * EcoFlow 2D Schematic Campus Placement Canvas (100% offline SVG, zero GPS/CDN).
 * Supports dragging POIs & registered bins, connecting roads with meter distances,
 * KDE heatmap overlay, PuLP p-median optimization, floorplan image, and PNG export.
 */
(function () {
  "use strict";

  var svg = document.getElementById("placement-svg");
  if (!svg) return;

  var statusEl = document.getElementById("opt-status");
  var connectBtn = document.getElementById("btn-connect");
  var state = { objects: [], roads: [], bins: [], suggested: [], heatmap: [], has_bg: false };
  var selected = null; // { kind: "object"|"road", id }
  var connectMode = false;
  var connectFirstId = null;
  var showHeatmap = false;
  var dragTarget = null;

  function getCsrf() {
    var m = document.cookie.match(/csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  function apiFetch(url, opts) {
    opts = opts || {};
    opts.headers = Object.assign({ "X-CSRFToken": getCsrf() }, opts.headers || {});
    if (opts.body && !(opts.body instanceof FormData)) {
      opts.headers["Content-Type"] = "application/json";
    }
    return fetch(url, opts).then(function (r) {
      if (r.status === 204) return null;
      return r.json().then(function (data) {
        if (!r.ok) throw new Error(data.error || ("HTTP " + r.status));
        return data;
      });
    });
  }

  function svgPoint(evt) {
    var pt = svg.createSVGPoint();
    pt.x = evt.clientX;
    pt.y = evt.clientY;
    var ctm = svg.getScreenCTM();
    if (!ctm) return { x: 100, y: 100 };
    var p = pt.matrixTransform(ctm.inverse());
    return { x: Math.max(20, Math.min(780, p.x)), y: Math.max(20, Math.min(440, p.y)) };
  }

  function el(tag, attrs, text) {
    var n = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (text != null) n.textContent = text;
    return n;
  }

  function render() {
    while (svg.firstChild) svg.removeChild(svg.firstChild);

    // Subtle schematic grid (every 40px = 20m)
    for (var gx = 0; gx <= 800; gx += 40) {
      svg.appendChild(el("line", { x1: gx, y1: 0, x2: gx, y2: 460, stroke: "#e8efea", "stroke-width": 1 }));
    }
    for (var gy = 0; gy <= 460; gy += 40) {
      svg.appendChild(el("line", { x1: 0, y1: gy, x2: 800, y2: gy, stroke: "#e8efea", "stroke-width": 1 }));
    }

    if (state.has_bg) {
      svg.appendChild(el("image", {
        href: "/admin-panel/placement/api/background/?t=" + Date.now(),
        x: 0, y: 0, width: 800, height: 460, opacity: 0.45, preserveAspectRatio: "xMidYMid meet"
      }));
    }

    // Heatmap layer
    if (showHeatmap && state.heatmap.length) {
      state.heatmap.forEach(function (pt) {
        svg.appendChild(el("circle", {
          cx: pt.x, cy: pt.y, r: 16,
          fill: "rgba(239, 68, 68, " + (pt.intensity * 0.42).toFixed(2) + ")"
        }));
      });
    }

    var objById = {};
    state.objects.forEach(function (o) { objById[o.id] = o; });

    // Roads
    state.roads.forEach(function (r) {
      var a = objById[r.from_object_id], b = objById[r.to_object_id];
      if (!a || !b) return;
      var isSel = selected && selected.kind === "road" && selected.id === r.id;
      var line = el("line", {
        x1: a.x, y1: a.y, x2: b.x, y2: b.y,
        stroke: isSel ? "#dc2626" : "#64748b",
        "stroke-width": isSel ? 5 : 3.5,
        cursor: "pointer"
      });
      line.addEventListener("click", function (ev) {
        ev.stopPropagation();
        selected = { kind: "road", id: r.id };
        render();
      });
      line.addEventListener("dblclick", function (ev) {
        ev.stopPropagation();
        var v = prompt("Road length in meters:", String(r.length_m));
        if (v && Number(v) > 0) {
          apiFetch("/admin-panel/placement/api/roads/" + r.id + "/", {
            method: "PATCH", body: JSON.stringify({ length_m: Number(v) })
          }).then(loadState).catch(function (e) { alert(e.message); });
        }
      });
      svg.appendChild(line);
      svg.appendChild(el("text", {
        x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 - 5,
        "text-anchor": "middle", fill: "#334155", "font-size": 11, "font-weight": 700
      }, r.length_m + "m"));
    });

    // Campus POIs (ASSUMED demand weights)
    state.objects.forEach(function (o) {
      var isSel = (selected && selected.kind === "object" && selected.id === o.id) || connectFirstId === o.id;
      var g = el("g", { cursor: "grab" });
      g.appendChild(el("circle", {
        cx: o.x, cy: o.y, r: o.type === "roundabout" ? 10 : 15,
        fill: o.type === "roundabout" ? "#94a3b8" : "#1e293b",
        stroke: isSel ? "#dc2626" : "#ffffff",
        "stroke-width": isSel ? 3 : 2
      }));
      g.appendChild(el("text", {
        x: o.x, y: o.y + 4, "text-anchor": "middle", fill: "#fff", "font-size": 10, "font-weight": 700
      }, o.type === "roundabout" ? "J" : String(Math.round(o.weight))));
      g.appendChild(el("text", {
        x: o.x, y: o.y + 28, "text-anchor": "middle", fill: "#14221b", "font-size": 11, "font-weight": 700
      }, o.label));

      g.addEventListener("mousedown", function (ev) {
        ev.stopPropagation();
        if (connectMode) {
          if (connectFirstId == null) {
            connectFirstId = o.id;
            render();
          } else if (connectFirstId !== o.id) {
            var a = objById[connectFirstId];
            var approx = Math.max(5, Math.round(Math.hypot(o.x - a.x, o.y - a.y) / 2));
            var lenStr = prompt("Distance between '" + a.label + "' and '" + o.label + "' (meters):", String(approx));
            var fromId = connectFirstId;
            connectFirstId = null;
            if (lenStr && Number(lenStr) > 0) {
              apiFetch("/admin-panel/placement/api/roads/", {
                method: "POST",
                body: JSON.stringify({ from_object_id: fromId, to_object_id: o.id, length_m: Number(lenStr) })
              }).then(loadState).catch(function (e) { alert(e.message); });
            } else {
              render();
            }
          }
          return;
        }
        selected = { kind: "object", id: o.id };
        dragTarget = { kind: "object", obj: o };
        render();
      });
      svg.appendChild(g);
    });

    // Registered EcoFlow Bins (LIVE vs DEMO DATA)
    state.bins.forEach(function (b) {
      var g = el("g", { cursor: "grab" });
      g.appendChild(el("rect", {
        x: b.x - 12, y: b.y - 12, width: 24, height: 24, rx: 5,
        fill: b.is_demo ? "#7c3aed" : "#15803d",
        stroke: "#ffffff", "stroke-width": 2
      }));
      g.appendChild(el("text", {
        x: b.x, y: b.y + 4, "text-anchor": "middle", fill: "#fff", "font-size": 10, "font-weight": 800
      }, b.is_demo ? "D" : "L"));
      g.appendChild(el("text", {
        x: b.x, y: b.y - 16, "text-anchor": "middle",
        fill: b.is_demo ? "#6d28d9" : "#166534", "font-size": 10, "font-weight": 800
      }, b.name + (b.is_demo ? " [DEMO]" : " [LIVE]")));

      g.addEventListener("mousedown", function (ev) {
        ev.stopPropagation();
        dragTarget = { kind: "bin", obj: b };
      });
      svg.appendChild(g);
    });

    // p-Median Suggested Bin Locations on Roads
    state.suggested.forEach(function (sb, idx) {
      svg.appendChild(el("circle", {
        cx: sb.x, cy: sb.y, r: 12, fill: "#f59e0b", stroke: "#78350f", "stroke-width": 2
      }));
      svg.appendChild(el("text", {
        x: sb.x, y: sb.y + 4, "text-anchor": "middle", fill: "#fff", "font-size": 11, "font-weight": 900
      }, "S" + (idx + 1)));
    });
  }

  svg.addEventListener("mousemove", function (ev) {
    if (!dragTarget) return;
    var p = svgPoint(ev);
    dragTarget.obj.x = Math.round(p.x);
    dragTarget.obj.y = Math.round(p.y);
    render();
  });

  window.addEventListener("mouseup", function () {
    if (!dragTarget) return;
    var t = dragTarget;
    dragTarget = null;
    if (t.kind === "object") {
      apiFetch("/admin-panel/placement/api/objects/" + t.obj.id + "/", {
        method: "PATCH", body: JSON.stringify({ x: t.obj.x, y: t.obj.y })
      }).catch(function () {});
    } else if (t.kind === "bin") {
      apiFetch("/admin-panel/placement/api/bins/" + t.obj.id + "/", {
        method: "PATCH", body: JSON.stringify({ x: t.obj.x, y: t.obj.y })
      }).catch(function () {});
    }
  });

  svg.addEventListener("click", function () {
    selected = null;
    connectFirstId = null;
    render();
  });

  function loadState() {
    return apiFetch("/admin-panel/placement/api/state/").then(function (data) {
      state.objects = data.objects || [];
      state.roads = data.roads || [];
      state.bins = data.bins || [];
      state.has_bg = !!data.has_bg;
      if (data.latest_run) {
        state.suggested = data.latest_run.bins || [];
        statusEl.textContent = "Last run: k=" + data.latest_run.k + ", avg walk " + data.latest_run.avg_walk_distance_m + "m (" + data.latest_run.method_used + ")";
        statusEl.className = "ef-badge ef-badge-ok";
      }
      render();
    });
  }

  document.getElementById("btn-add-poi").addEventListener("click", function () {
    var sel = document.getElementById("add-type-select").value;
    var label = prompt("Location name (optional):", "") || "";
    var x = 140 + Math.round(Math.random() * 500);
    var y = 90 + Math.round(Math.random() * 280);
    apiFetch("/admin-panel/placement/api/objects/", {
      method: "POST", body: JSON.stringify({ type: sel, label: label, x: x, y: y })
    }).then(loadState).catch(function (e) { alert(e.message); });
  });

  connectBtn.addEventListener("click", function () {
    connectMode = !connectMode;
    connectFirstId = null;
    connectBtn.textContent = connectMode ? "Connect Road: ON (click 2 POIs)" : "Connect Road: OFF";
    connectBtn.className = connectMode ? "ef-btn ef-btn-warn" : "ef-btn ef-btn-secondary";
    render();
  });

  document.getElementById("btn-delete").addEventListener("click", function () {
    if (!selected) return;
    var url = selected.kind === "object"
      ? "/admin-panel/placement/api/objects/" + selected.id + "/"
      : "/admin-panel/placement/api/roads/" + selected.id + "/";
    apiFetch(url, { method: "DELETE" }).then(function () {
      selected = null;
      return loadState();
    }).catch(function (e) { alert(e.message); });
  });

  document.getElementById("btn-optimize").addEventListener("click", function () {
    var k = parseInt(document.getElementById("k-input").value, 10) || 3;
    statusEl.textContent = "Optimizing...";
    apiFetch("/admin-panel/placement/api/optimize/", {
      method: "POST", body: JSON.stringify({ k: k })
    }).then(function (res) {
      state.suggested = res.bins || [];
      statusEl.textContent = "Optimal (" + res.method_used + "): avg walk " + res.avg_walk_distance_m + "m [ASSUMED weights]";
      statusEl.className = "ef-badge ef-badge-ok";
      render();
    }).catch(function (e) {
      statusEl.textContent = e.message;
      statusEl.className = "ef-badge ef-badge-crit";
    });
  });

  document.getElementById("btn-heatmap").addEventListener("click", function () {
    showHeatmap = !showHeatmap;
    if (!showHeatmap) { render(); return; }
    apiFetch("/admin-panel/placement/api/heatmap/").then(function (res) {
      state.heatmap = res.points || [];
      render();
    }).catch(function (e) {
      showHeatmap = false;
      alert(e.message);
    });
  });

  document.getElementById("bg-file").addEventListener("change", function (ev) {
    var f = ev.target.files && ev.target.files[0];
    if (!f) return;
    var fd = new FormData();
    fd.append("image", f);
    apiFetch("/admin-panel/placement/api/background/", { method: "POST", body: fd })
      .then(loadState)
      .catch(function (e) { alert(e.message); });
  });

  document.getElementById("btn-export-png").addEventListener("click", function () {
    var xml = new XMLSerializer().serializeToString(svg);
    var blob = new Blob([xml], { type: "image/svg+xml;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var img = new Image();
    img.onload = function () {
      var canvas = document.createElement("canvas");
      canvas.width = 1600;
      canvas.height = 920;
      var ctx = canvas.getContext("2d");
      ctx.fillStyle = "#ffffff";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      URL.revokeObjectURL(url);
      var a = document.createElement("a");
      a.download = "ecoflow-campus-placement.png";
      a.href = canvas.toDataURL("image/png");
      a.click();
    };
    img.src = url;
  });

  loadState();
})();
