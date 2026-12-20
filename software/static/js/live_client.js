/**
 * EcoFlow Live Telemetry Client — SSE with auto-reconnect + automatic polling fallback (C15).
 * Works cleanly across multiple browser tabs under `runserver --noreload`.
 */
(function (global) {
  "use strict";

  function EcoFlowLiveClient(options) {
    this.sseUrl = options.sseUrl || "/api/hardware/stream/";
    this.pollUrl = options.pollUrl || "/api/hardware/live-state/";
    this.pollIntervalMs = options.pollIntervalMs || 3500;
    this.onData = options.onData || function () {};
    this.onStatus = options.onStatus || function () {};

    this._es = null;
    this._pollTimer = null;
    this._sseFailures = 0;
    this._stopped = false;
  }

  EcoFlowLiveClient.prototype.start = function () {
    this._stopped = false;
    this._fetchOnce();
    if (typeof EventSource !== "undefined") {
      this._connectSSE();
    } else {
      this._startPolling("SSE unsupported — polling");
    }
  };

  EcoFlowLiveClient.prototype.stop = function () {
    this._stopped = true;
    if (this._es) {
      this._es.close();
      this._es = null;
    }
    if (this._pollTimer) {
      clearInterval(this._pollTimer);
      this._pollTimer = null;
    }
  };

  EcoFlowLiveClient.prototype._fetchOnce = function () {
    var self = this;
    fetch(this.pollUrl, { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : Promise.reject(new Error("HTTP " + r.status)); })
      .then(function (data) { self.onData(data); })
      .catch(function (err) { self.onStatus("offline", "Fetch error: " + err.message); });
  };

  EcoFlowLiveClient.prototype._connectSSE = function () {
    var self = this;
    if (this._stopped) return;
    try {
      this._es = new EventSource(this.sseUrl);
    } catch (e) {
      this._startPolling("Polling fallback");
      return;
    }

    this._es.addEventListener("open", function () {
      self._sseFailures = 0;
      if (self._pollTimer) {
        clearInterval(self._pollTimer);
        self._pollTimer = null;
      }
      self.onStatus("sse", "Live SSE connected");
    });

    this._es.addEventListener("state", function (ev) {
      try {
        var data = JSON.parse(ev.data);
        self.onData(data);
        self.onStatus("sse", "Live SSE connected");
      } catch (e) {
        // Ignore malformed SSE packet
      }
    });

    this._es.addEventListener("error", function () {
      self._sseFailures += 1;
      if (self._sseFailures >= 2) {
        if (self._es) {
          self._es.close();
          self._es = null;
        }
        self._startPolling("Polling fallback (auto-retrying SSE)");
        setTimeout(function () {
          if (!self._stopped) self._connectSSE();
        }, 15000);
      } else {
        self.onStatus("fallback", "SSE reconnecting...");
      }
    });
  };

  EcoFlowLiveClient.prototype._startPolling = function (label) {
    var self = this;
    this.onStatus("fallback", label);
    if (this._pollTimer) return;
    this._pollTimer = setInterval(function () {
      if (!self._stopped) self._fetchOnce();
    }, this.pollIntervalMs);
  };

  global.EcoFlowLiveClient = EcoFlowLiveClient;
})(window);
