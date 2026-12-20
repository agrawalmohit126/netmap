"use strict";

/* =====================================================================
   NetMap - frontend logic (plain JavaScript, no framework)
   ===================================================================== */
const NANDED = [19.1383, 77.3210];
const COLORS = { fast: "#22c55e", average: "#eab308", dead: "#ef4444" };
const OP_COLORS = { Jio: "#2563eb", Airtel: "#e11d48", Vi: "#f59e0b", BSNL: "#0d9488" };
const BUCKET_LABELS = { morning: "🌅 Morning", afternoon: "☀️ Afternoon", evening: "🌆 Evening", night: "🌙 Night" };

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* ---------------------------------------------------------- helpers */
let toastTimer;
function toast(msg, ms = 3200) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), ms);
}

function formatError(data, status) {
  if (data && Array.isArray(data.detail)) {
    return data.detail
      .map((d) => {
        const field = (d.loc || []).filter((x) => x !== "body").join(".");
        const msg = String(d.msg || "").replace(/^Value error, /, "");
        return field ? `${field}: ${msg}` : msg;
      })
      .join("\n");
  }
  if (data && typeof data.detail === "string") return data.detail;
  return `Request failed (${status})`;
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  let data = null;
  try { data = await res.json(); } catch (_) { /* not JSON */ }
  if (!res.ok) throw new Error(formatError(data, res.status));
  return data;
}

/* ---------------------------------------------------------- GPS */
function getLocation() {
  return new Promise((resolve, reject) => {
    if (!("geolocation" in navigator)) {
      return reject(new Error("This browser has no GPS support. Tap the map to drop a pin instead."));
    }
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ lat: p.coords.latitude, lng: p.coords.longitude, acc: p.coords.accuracy }),
      (err) => {
        const messages = {
          1: window.isSecureContext
            ? "Location permission denied. Allow Location for this site in your browser settings."
            : "The browser blocks GPS on plain http:// pages. Tap the map to drop a pin instead (see README for the fix).",
          2: "Location unavailable. Turn on GPS / Location Services.",
          3: "Location timed out. Try again outdoors or drop a pin on the map.",
        };
        reject(new Error(messages[err.code] || "Could not get your location."));
      },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 }
    );
  });
}

/* ---------------------------------------------------------- tabs */
function showTab(name) {
  $$(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + name));
  $$(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  if (name === "map") setTimeout(() => map.invalidateSize(), 60);
  if (name === "report") setTimeout(() => pickerMap.invalidateSize(), 60);
  if (name === "stats") loadStats();
  if (name === "admin") adminInit();
}
$$(".nav-btn").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));

/* =====================================================================
   MAP TAB
   ===================================================================== */
const map = L.map("map", { zoomControl: !L.Browser.mobile }).setView(NANDED, 13);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: "&copy; OpenStreetMap contributors",
}).addTo(map);

const filters = { operator: "all", time: "all" };
let mode = "heat"; // "heat" or "points"
let heatLayers = {};
const pointsLayer = L.layerGroup();
let userMarker = null;

async function loadReadings() {
  const q = new URLSearchParams({ operator: filters.operator, time_of_day: filters.time });
  try {
    const rows = await api("/api/readings?" + q);
    renderReadings(rows);
    $("#count-badge").textContent = rows.length + " readings";
  } catch (e) {
    toast(e.message);
  }
}

function popupHtml(r) {
  return `<b>${esc(r.operator)}</b> · ${esc(r.network_type)}<br>
    ⬇ ${r.download_mbps} Mbps · ⬆ ${r.upload_mbps} Mbps<br>
    Ping ${r.ping_ms} ms${r.signal_dbm != null ? " · " + r.signal_dbm + " dBm" : ""}<br>
    <small>${esc(r.area)} · ${esc(r.created_at)}</small>`;
}

function renderReadings(rows) {
  Object.values(heatLayers).forEach((l) => map.removeLayer(l));
  pointsLayer.clearLayers();
  const groups = { fast: [], average: [], dead: [] };

  rows.forEach((r) => {
    groups[r.category].push([r.latitude, r.longitude, 1]);
    L.circleMarker([r.latitude, r.longitude], {
      radius: 9, color: "#ffffff", weight: 2, fillColor: COLORS[r.category], fillOpacity: 0.95,
    }).bindPopup(popupHtml(r)).addTo(pointsLayer);
  });

  // One heat layer per colour so green / yellow / red stay true to their category
  heatLayers = {};
  ["fast", "average", "dead"].forEach((key) => {
    heatLayers[key] = L.heatLayer(groups[key], {
      radius: 30, blur: 25, minOpacity: 0.45, max: 1,
      gradient: { 0: COLORS[key], 1: COLORS[key] },
    });
  });
  applyMode();
}

function applyMode() {
  if (mode === "heat") {
    map.removeLayer(pointsLayer);
    Object.values(heatLayers).forEach((l) => l.addTo(map));
    $("#btn-mode").textContent = "🔥";
  } else {
    Object.values(heatLayers).forEach((l) => map.removeLayer(l));
    pointsLayer.addTo(map);
    $("#btn-mode").textContent = "⚪";
  }
}

$("#btn-mode").addEventListener("click", () => {
  mode = mode === "heat" ? "points" : "heat";
  applyMode();
  toast(mode === "heat" ? "Heatmap view" : "Points view (tap a dot for details)");
});

// operator + time chips
$("#op-chips").addEventListener("click", (e) => {
  const chip = e.target.closest(".chip");
  if (!chip) return;
  $$(".chip", $("#op-chips")).forEach((c) => c.classList.toggle("active", c === chip));
  filters.operator = chip.dataset.op;
  loadReadings();
});
$("#time-chips").addEventListener("click", (e) => {
  const chip = e.target.closest(".chip");
  if (!chip) return;
  $$(".chip", $("#time-chips")).forEach((c) => c.classList.toggle("active", c === chip));
  filters.time = chip.dataset.time;
  loadReadings();
});

// "My location" button on the map
$("#btn-locate").addEventListener("click", async () => {
  toast("Finding your location…", 1500);
  try {
    const { lat, lng, acc } = await getLocation();
    map.setView([lat, lng], 15);
    if (userMarker) map.removeLayer(userMarker);
    userMarker = L.circleMarker([lat, lng], { radius: 9, color: "#fff", weight: 3, fillColor: "#2563eb", fillOpacity: 1 })
      .addTo(map).bindPopup(`You are here (±${Math.round(acc)} m)`);
  } catch (e) {
    toast(e.message, 6000);
  }
});

// "Best operator here" - uses the centre of the map
$("#btn-best").addEventListener("click", async () => {
  const c = map.getCenter();
  try {
    const d = await api(`/api/best-nearby?lat=${c.lat}&lng=${c.lng}&radius_km=3`);
    let html = `<h2>🏆 Best operator here</h2><p class="muted small">Within ${d.radius_km} km of the map centre · ${esc(d.area)}</p>`;
    if (!d.found) {
      html += "<p>No readings nearby yet. Move the map or submit a report!</p>";
    } else {
      const max = Math.max(...d.operators.map((o) => o.avg_download), 1);
      d.operators.forEach((o, i) => {
        html += `<div class="bar-row">
          <div class="bar-head"><span>${i === 0 ? "🏆 " : ""}${esc(o.operator)}</span><span>${o.avg_download} Mbps</span></div>
          <div class="bar-track"><div class="bar-fill" style="width:${(o.avg_download / max) * 100}%;background:${OP_COLORS[o.operator]}"></div></div>
          <div class="bar-sub">⬆ ${o.avg_upload} Mbps · Ping ${o.avg_ping} ms · ${o.count} readings</div>
        </div>`;
      });
    }
    $("#best-body").innerHTML = html;
    $("#best-sheet").classList.remove("hidden");
  } catch (e) {
    toast(e.message);
  }
});
$("#best-close").addEventListener("click", () => $("#best-sheet").classList.add("hidden"));

/* =====================================================================
   SPEED TEST TAB
   ===================================================================== */
const MIN_MS = 5000;  // keep testing for at least 5 s
const MAX_MS = 9000;  // never longer than 9 s per phase
let lastTest = null;
let testing = false;

function setProgress(p) { $("#t-progress").style.width = Math.min(100, Math.max(0, p)) + "%"; }

async function measurePing() {
  const times = [];
  for (let i = 0; i < 9; i++) {
    const t0 = performance.now();
    await fetch(`/api/ping?t=${Date.now()}_${i}`, { cache: "no-store" });
    const dt = performance.now() - t0;
    if (i > 0) times.push(dt); // first request is a warm-up
    setProgress((i + 1) * 2);
  }
  times.sort((a, b) => a - b);
  return times[Math.floor(times.length / 2)]; // median
}

async function measureDownload(onLive, base, span) {
  const ctl = new AbortController();
  const t0 = performance.now();
  let bytes = 0;
  const timer = setTimeout(() => ctl.abort(), MAX_MS);
  try {
    while (performance.now() - t0 < MIN_MS) {
      const res = await fetch(`/api/speedtest/download?size_mb=10&t=${Date.now()}`, { cache: "no-store", signal: ctl.signal });
      const reader = res.body.getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        bytes += value.length;
        const secs = (performance.now() - t0) / 1000;
        onLive((bytes * 8) / secs / 1e6);
        setProgress(base + Math.min(1, (performance.now() - t0) / MIN_MS) * span);
      }
    }
  } catch (e) {
    if (e.name !== "AbortError") throw e;
  } finally {
    clearTimeout(timer);
  }
  if (bytes === 0) throw new Error("Download failed");
  return (bytes * 8) / ((performance.now() - t0) / 1000) / 1e6;
}

function makeRandomBytes(n) {
  const arr = new Uint8Array(n);
  for (let i = 0; i < n; i += 65536) crypto.getRandomValues(arr.subarray(i, Math.min(i + 65536, n)));
  return arr;
}

async function measureUpload(onLive, base, span) {
  const payload = new Blob([makeRandomBytes(2 * 1024 * 1024)]);
  const t0 = performance.now();
  let total = 0, currentXhr = null, timedOut = false, failed = false;
  const timer = setTimeout(() => { timedOut = true; if (currentXhr) currentXhr.abort(); }, MAX_MS);

  while (!timedOut && !failed && performance.now() - t0 < MIN_MS) {
    total += await new Promise((resolve) => {
      const xhr = new XMLHttpRequest();
      currentXhr = xhr;
      let loaded = 0;
      xhr.open("POST", `/api/speedtest/upload?t=${Date.now()}`);
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.upload.onprogress = (e) => {
        loaded = e.loaded;
        const secs = (performance.now() - t0) / 1000;
        onLive(((total + loaded) * 8) / secs / 1e6);
        setProgress(base + Math.min(1, (performance.now() - t0) / MIN_MS) * span);
      };
      xhr.onload = () => resolve(payload.size);
      xhr.onabort = () => resolve(loaded);
      xhr.onerror = () => { failed = true; resolve(loaded); };
      xhr.send(payload);
    });
  }
  clearTimeout(timer);
  if (total === 0) throw new Error("Upload failed");
  return (total * 8) / ((performance.now() - t0) / 1000) / 1e6;
}

async function runTest() {
  if (testing) return;
  testing = true;
  $("#btn-start").disabled = true;
  $("#btn-use").classList.add("hidden");
  ["#t-ping", "#t-down", "#t-up"].forEach((id) => ($(id).textContent = "–"));
  setProgress(0);
  try {
    $("#t-status").textContent = "Measuring ping…";
    const ping = await measurePing();
    $("#t-ping").textContent = Math.round(ping);

    $("#t-status").textContent = "Testing download…";
    const down = await measureDownload((v) => ($("#t-down").textContent = v.toFixed(1)), 18, 40);
    $("#t-down").textContent = down.toFixed(1);

    $("#t-status").textContent = "Testing upload…";
    const up = await measureUpload((v) => ($("#t-up").textContent = v.toFixed(1)), 58, 40);
    $("#t-up").textContent = up.toFixed(1);

    setProgress(100);
    lastTest = { ping: Math.round(ping), download: +down.toFixed(2), upload: +up.toFixed(2) };
    $("#t-status").textContent = "Done ✔";
    $("#btn-use").classList.remove("hidden");
  } catch (e) {
    $("#t-status").textContent = "Test failed: " + e.message;
  } finally {
    testing = false;
    $("#btn-start").disabled = false;
    $("#btn-start").textContent = "↻ Test again";
  }
}
$("#btn-start").addEventListener("click", runTest);

$("#btn-use").addEventListener("click", () => {
  if (!lastTest) return;
  $("#f-down").value = lastTest.download;
  $("#f-up").value = lastTest.upload;
  $("#f-ping").value = lastTest.ping;
  // Guess the connection type if the browser tells us (Chrome on Android does)
  const conn = navigator.connection;
  if (conn && conn.type === "wifi") $("#f-network").value = "Wi-Fi";
  else if (conn && conn.type === "cellular") $("#f-network").value = "4G";
  showTab("report");
  toast("Results copied. Detecting your location…", 2500);
  detectGps(true);
});

/* =====================================================================
   REPORT TAB
   ===================================================================== */
const pickerMap = L.map("picker-map").setView(NANDED, 13);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap" }).addTo(pickerMap);
let pin = null;

function fillLatLng(lat, lng) {
  $("#f-lat").value = (+lat).toFixed(6);
  $("#f-lng").value = (+lng).toFixed(6);
}
function setPin(lat, lng, pan = true) {
  if (pin) {
    pin.setLatLng([lat, lng]);
  } else {
    pin = L.marker([lat, lng], { draggable: true }).addTo(pickerMap);
    pin.on("dragend", () => { const p = pin.getLatLng(); fillLatLng(p.lat, p.lng); });
  }
  fillLatLng(lat, lng);
  if (pan) pickerMap.setView([lat, lng], Math.max(pickerMap.getZoom(), 16));
}
pickerMap.on("click", (e) => setPin(e.latlng.lat, e.latlng.lng, false)); // manual pin drop
["#f-lat", "#f-lng"].forEach((sel) =>
  $(sel).addEventListener("change", () => {
    const la = parseFloat($("#f-lat").value), ln = parseFloat($("#f-lng").value);
    if (!isNaN(la) && !isNaN(ln)) setPin(la, ln);
  })
);

async function detectGps(silent = false) {
  if (!silent) toast("Finding your location…", 1500);
  try {
    const { lat, lng } = await getLocation();
    setPin(lat, lng);
    if (!silent) toast("Location detected ✔");
  } catch (e) {
    toast(e.message, 6000);
  }
}
$("#btn-gps").addEventListener("click", () => detectGps(false));

function showFormMsg(text, ok = false) {
  const el = $("#form-msg");
  el.textContent = text;
  el.classList.toggle("ok", ok);
  el.classList.remove("hidden");
}

$("#report-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("#form-msg").classList.add("hidden");

  const sig = $("#f-signal").value.trim();
  const payload = {
    operator: $("#f-operator").value,
    network_type: $("#f-network").value,
    download_mbps: parseFloat($("#f-down").value),
    upload_mbps: parseFloat($("#f-up").value),
    ping_ms: parseFloat($("#f-ping").value),
    signal_dbm: sig === "" ? null : parseInt(sig, 10),
    latitude: parseFloat($("#f-lat").value),
    longitude: parseFloat($("#f-lng").value),
  };
  if ([payload.download_mbps, payload.upload_mbps, payload.ping_ms].some(isNaN)) {
    return showFormMsg("Please fill Download, Upload and Ping (run the Speed Test first, or type them).");
  }
  if (isNaN(payload.latitude) || isNaN(payload.longitude)) {
    return showFormMsg("Please choose a location: tap 'Detect my GPS location' or tap the map to drop a pin.");
  }

  $("#btn-submit").disabled = true;
  try {
    await api("/api/readings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    toast("✅ Thank you! Reading added to the map.");
    ["#f-down", "#f-up", "#f-ping", "#f-signal"].forEach((s) => ($(s).value = ""));
    await loadReadings();
    showTab("map");
    map.setView([payload.latitude, payload.longitude], 15);
  } catch (e) {
    showFormMsg("❌ " + e.message);
  } finally {
    $("#btn-submit").disabled = false;
  }
});

/* =====================================================================
   STATS TAB
   ===================================================================== */
function opTag(op) {
  return `<span class="tag" style="background:${OP_COLORS[op] || "#64748b"}">${esc(op)}</span>`;
}

async function loadStats() {
  try {
    const a = await api("/api/analytics");
    const o = a.overview;

    $("#st-overview").innerHTML = `
      <div class="metric"><div class="label">Readings</div><div class="val">${o.total}</div><div class="unit">valid</div></div>
      <div class="metric"><div class="label">Avg Download</div><div class="val">${o.avg_download}</div><div class="unit">Mbps</div></div>
      <div class="metric"><div class="label">Dead zones</div><div class="val">${o.dead_zone_pct}</div><div class="unit">% of readings</div></div>`;

    const max = Math.max(...a.operators.map((x) => x.avg_download), 1);
    $("#st-operators").innerHTML = a.operators.length
      ? a.operators.map((x) => `
        <div class="bar-row">
          <div class="bar-head"><span>${esc(x.operator)}</span><span>${x.avg_download} Mbps</span></div>
          <div class="bar-track"><div class="bar-fill" style="width:${(x.avg_download / max) * 100}%;background:${OP_COLORS[x.operator]}"></div></div>
          <div class="bar-sub">⬆ ${x.avg_upload} Mbps · Ping ${x.avg_ping} ms · Dead zones ${x.dead_zone_pct}% · ${x.count} readings</div>
        </div>`).join("")
      : '<p class="muted">No data yet. Run <code>python seed_data.py</code> or submit a report.</p>';

    $("#st-areas").innerHTML = `<tr><th>Area</th><th>Best</th><th>Avg Mbps</th><th>Reads</th></tr>` +
      a.areas.map((r) => `<tr><td>${esc(r.area)}</td><td>${opTag(r.best_operator)}</td><td>${r.best_avg_download}</td><td>${r.readings}</td></tr>`).join("");

    const ops = ["Jio", "Airtel", "Vi", "BSNL"];
    $("#st-time").innerHTML = `<tr><th>Time</th>${ops.map((p) => `<th>${p}</th>`).join("")}</tr>` +
      Object.keys(BUCKET_LABELS).map((b) => {
        const vals = a.time_of_day[b] || {};
        const best = Math.max(...ops.map((p) => vals[p] || 0));
        return `<tr><td>${BUCKET_LABELS[b]}</td>${ops.map((p) => {
          const v = vals[p];
          return `<td class="${v && v === best ? "best" : ""}">${v != null ? v : "–"}</td>`;
        }).join("")}</tr>`;
      }).join("");
  } catch (e) {
    toast(e.message);
  }
}

/* =====================================================================
   ADMIN TAB
   ===================================================================== */
let adminKey = sessionStorage.getItem("adminKey") || "";

async function adminApi(path, opts = {}) {
  opts.headers = { ...(opts.headers || {}), "X-Admin-Key": adminKey };
  try {
    return await api(path, opts);
  } catch (e) {
    if (/Wrong admin/.test(e.message)) {
      adminKey = "";
      sessionStorage.removeItem("adminKey");
      adminInit();
    }
    throw e;
  }
}

function adminInit() {
  $("#admin-login").classList.toggle("hidden", !!adminKey);
  $("#admin-panel").classList.toggle("hidden", !adminKey);
  if (adminKey) loadAdmin();
}

$("#btn-admin-login").addEventListener("click", async () => {
  adminKey = $("#admin-pin").value.trim();
  try {
    await adminApi("/api/admin/readings?limit=1");
    sessionStorage.setItem("adminKey", adminKey);
    $("#admin-pin").value = "";
    adminInit();
  } catch (e) {
    toast(e.message);
  }
});
$("#btn-admin-logout").addEventListener("click", () => {
  adminKey = "";
  sessionStorage.removeItem("adminKey");
  adminInit();
});
$("#admin-filter").addEventListener("change", loadAdmin);

async function loadAdmin() {
  try {
    const rows = await adminApi("/api/admin/readings?limit=100&status=" + $("#admin-filter").value);
    $("#admin-list").innerHTML = rows.length
      ? rows.map((r) => `
        <div class="adm-item ${r.status}" data-id="${r.id}" data-status="${r.status}">
          <div class="line"><b>#${r.id} · ${esc(r.operator)} · ${esc(r.network_type)}</b> ${r.status === "flagged" ? "🚩 flagged" : ""}</div>
          <div class="line">⬇ ${r.download_mbps} · ⬆ ${r.upload_mbps} Mbps · Ping ${r.ping_ms} ms</div>
          <div class="line muted small">${esc(r.area)} · ${esc(r.created_at)}</div>
          <div class="adm-actions">
            <button data-act="toggle">${r.status === "flagged" ? "✔ Restore" : "🚩 Flag"}</button>
            <button class="del" data-act="delete">🗑 Delete</button>
          </div>
        </div>`).join("")
      : '<p class="muted">Nothing to show.</p>';
  } catch (e) {
    toast(e.message);
  }
}

$("#admin-list").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-act]");
  if (!btn) return;
  const item = btn.closest(".adm-item");
  const id = item.dataset.id;
  try {
    if (btn.dataset.act === "toggle") {
      const status = item.dataset.status === "flagged" ? "valid" : "flagged";
      await adminApi(`/api/admin/readings/${id}/status`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
    } else if (confirm(`Delete reading #${id} permanently?`)) {
      await adminApi(`/api/admin/readings/${id}`, { method: "DELETE" });
    } else {
      return;
    }
    await loadAdmin();
    loadReadings();
  } catch (err) {
    toast(err.message);
  }
});

$("#btn-autoclean").addEventListener("click", async () => {
  try {
    const r = await adminApi("/api/admin/auto-clean", { method: "POST" });
    toast(`Flagged ${r.duplicates} duplicate(s) and ${r.outliers} outlier(s).`, 4000);
    await loadAdmin();
    loadReadings();
  } catch (e) {
    toast(e.message);
  }
});

/* ---------------------------------------------------------- start */
loadReadings();
