/* RouteText Studio · GPS Text Route Planner Frontend */

const state = {
  origin: { lat: 34.8235, lon: 113.7335 },
  radiusM: 3200,
  routes: [],
  activeRoute: null,
  basemap: "satellite",
  editMode: "preview", // "preview" | "glyphs" | "waypoints"
  selectedGlyphIdx: null,
  history: [],
  playing: false,
  playRaf: null,
  gmapsKey: localStorage.getItem("gps_text_route_gmaps_key") || "",
  gmapsGcj: localStorage.getItem("gps_text_route_gmaps_gcj") !== "false",
  gmapsLoaded: false,
  gmapsInstance: null,
  gmapsOverlays: [],
  snapTimer: null,
  glyphTimer: null,
};

const els = {
  appShell: document.getElementById("app-shell"),
  collapseSidebarBtn: document.getElementById("collapse-sidebar-btn"),
  expandSidebarBtn: document.getElementById("expand-sidebar-btn"),
  tabPlan: document.getElementById("tab-plan"),
  tabTweak: document.getElementById("tab-tweak"),
  locationInput: document.getElementById("location-input"),
  searchBtn: document.getElementById("search-btn"),
  locateBtn: document.getElementById("locate-btn"),
  geocodeResults: document.getElementById("geocode-results"),
  presetChips: document.getElementById("preset-chips"),
  coordsDisplay: document.getElementById("coords-display"),
  textInput: document.getElementById("text-input"),
  layoutMode: document.getElementById("layout-mode"),
  radiusSelect: document.getElementById("radius-select"),
  targetKmInput: document.getElementById("target-km-input"),
  targetKmVal: document.getElementById("target-km-val"),
  planBtn: document.getElementById("plan-btn"),
  planSpinner: document.getElementById("plan-spinner"),
  planBtnText: document.getElementById("plan-btn-text"),
  statusMsg: document.getElementById("status-msg"),
  resultsSection: document.getElementById("results-section"),
  networkStats: document.getElementById("network-stats"),
  routeCards: document.getElementById("route-cards"),
  tweakWidth: document.getElementById("tweak-width"),
  tweakWidthVal: document.getElementById("tweak-width-val"),
  tweakHeight: document.getElementById("tweak-height"),
  tweakHeightVal: document.getElementById("tweak-height-val"),
  tweakAngle: document.getElementById("tweak-angle"),
  tweakAngleVal: document.getElementById("tweak-angle-val"),
  tweakBendWrap: document.getElementById("tweak-bend-wrap"),
  tweakBend: document.getElementById("tweak-bend"),
  tweakBendVal: document.getElementById("tweak-bend-val"),
  glyphEditor: document.getElementById("glyph-editor"),
  glyphEditorLabel: document.getElementById("glyph-editor-label"),
  glyphEditorClose: document.getElementById("glyph-editor-close"),
  glyphWidth: document.getElementById("glyph-width"),
  glyphWidthVal: document.getElementById("glyph-width-val"),
  glyphHeight: document.getElementById("glyph-height"),
  glyphHeightVal: document.getElementById("glyph-height-val"),
  glyphAngle: document.getElementById("glyph-angle"),
  glyphAngleVal: document.getElementById("glyph-angle-val"),
  undoBtn: document.getElementById("undo-btn"),
  editBanner: document.getElementById("edit-banner"),
  toggleIdeal: document.getElementById("toggle-ideal"),
  toggleMilestones: document.getElementById("toggle-milestones"),
  playRouteBtn: document.getElementById("play-route-btn"),
  exportGpxBtn: document.getElementById("export-gpx-btn"),
  openGmapsLinkBtn: document.getElementById("open-gmaps-link-btn"),
  activeRouteHud: document.getElementById("active-route-hud"),
  hudText: document.getElementById("hud-text"),
  hudKm: document.getElementById("hud-km"),
  hudScore: document.getElementById("hud-score"),
  hudTime: document.getElementById("hud-time"),
  hudPlayKm: document.getElementById("hud-play-km"),
  leafletMapEl: document.getElementById("leaflet-map"),
  googleMapEl: document.getElementById("google-map"),
  openSettingsBtn: document.getElementById("open-settings-btn"),
  settingsDialog: document.getElementById("settings-dialog"),
  gmapsKeyInput: document.getElementById("gmaps-key-input"),
  gmapsGcjToggle: document.getElementById("gmaps-gcj-toggle"),
};

// Leaflet Map
const map = L.map("leaflet-map", {
  zoomControl: false,
  preferCanvas: true,
}).setView([state.origin.lat, state.origin.lon], 14);

L.control.zoom({ position: "bottomright" }).addTo(map);

const tileLayers = {
  satellite: L.layerGroup([
    L.tileLayer(
      "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
      { maxZoom: 19, attribution: "Tiles &copy; Esri &mdash; World Imagery" }
    ),
    L.tileLayer(
      "https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}",
      { maxZoom: 19, opacity: 0.55 }
    ),
  ]),
  streets: L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap contributors",
  }),
  dark: L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap &copy; CARTO",
  }),
};

tileLayers.satellite.addTo(map);

const originLayer = L.layerGroup().addTo(map);
const idealLayer = L.layerGroup().addTo(map);
const routeLayer = L.layerGroup().addTo(map);
const playLayer = L.layerGroup().addTo(map);
const milestoneLayer = L.layerGroup().addTo(map);
const handleLayer = L.layerGroup().addTo(map);

function setStatus(message, isError = false) {
  els.statusMsg.textContent = message;
  els.statusMsg.classList.toggle("error", isError);
}

function switchTab(tabName) {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  els.tabPlan.hidden = tabName !== "plan";
  els.tabTweak.hidden = tabName !== "tweak";
}

function setSidebarCollapsed(collapsed) {
  els.appShell.classList.toggle("sidebar-collapsed", collapsed);
  els.expandSidebarBtn.hidden = !collapsed;
  setTimeout(() => map.invalidateSize(), 220);
}

function updateOriginDisplay(lat, lon, pan = true) {
  state.origin = { lat: Number(lat), lon: Number(lon) };
  els.coordsDisplay.textContent = `${state.origin.lat.toFixed(4)}, ${state.origin.lon.toFixed(4)}`;
  originLayer.clearLayers();
  L.circle([state.origin.lat, state.origin.lon], {
    radius: state.radiusM,
    color: "#38bdf8",
    weight: 1,
    dashArray: "6 6",
    fillOpacity: 0.035,
  }).addTo(originLayer);
  if (pan) {
    map.setView([state.origin.lat, state.origin.lon], 14);
    if (state.gmapsInstance) {
      state.gmapsInstance.setCenter({ lat: state.origin.lat, lng: state.origin.lon });
    }
  }
}

map.on("contextmenu", (e) => {
  updateOriginDisplay(e.latlng.lat, e.latlng.lng, false);
  setStatus(`已更新搜索中心：${e.latlng.lat.toFixed(4)}, ${e.latlng.lng.toFixed(4)}，点击「自动规划」即可生成`);
});

if (typeof ResizeObserver !== "undefined") {
  new ResizeObserver(() => map.invalidateSize()).observe(els.leafletMapEl);
}
window.addEventListener("resize", () => map.invalidateSize());

// Presets
async function loadPresets() {
  try {
    const resp = await fetch("/api/presets");
    const data = await resp.json();
    els.presetChips.innerHTML = "";
    for (const p of data.presets || []) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip-btn";
      btn.textContent = p.query;
      btn.title = p.name;
      btn.addEventListener("click", () => {
        els.locationInput.value = p.query;
        els.textInput.value = p.default_text;
        els.radiusSelect.value = String(p.radius_m || 3200);
        state.radiusM = Number(els.radiusSelect.value);
        updateOriginDisplay(p.lat, p.lon, true);
        planRoutes();
      });
      els.presetChips.appendChild(btn);
    }
  } catch (err) {
    console.warn("Presets load failed:", err);
  }
}

// Geocoding
async function searchLocation() {
  const q = els.locationInput.value.trim();
  if (!q) return;
  setStatus(`正在搜索「${q}」...`);
  try {
    const resp = await fetch(`/api/geocode?q=${encodeURIComponent(q)}`);
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || "搜索失败");
    }
    const data = await resp.json();
    const results = data.results || [];
    if (!results.length) {
      setStatus(`未找到「${q}」，请尝试更具体的城市或公园名称`, true);
      els.geocodeResults.hidden = true;
      return;
    }
    els.geocodeResults.innerHTML = "";
    for (const item of results) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = item.display_name;
      btn.addEventListener("click", () => {
        els.locationInput.value = item.display_name.split(",")[0];
        els.geocodeResults.hidden = true;
        updateOriginDisplay(item.lat, item.lon, true);
        setStatus(`已定位到 ${item.display_name.split(",")[0]}，正在规划路线...`);
        planRoutes();
      });
      li.appendChild(btn);
      els.geocodeResults.appendChild(li);
    }
    els.geocodeResults.hidden = false;
    setStatus(`找到 ${results.length} 个候选位置，请点击选择`);
  } catch (err) {
    setStatus(err.message || "地理编码失败", true);
  }
}

function locateUser() {
  if (!navigator.geolocation) {
    setStatus("当前浏览器不支持地理定位，请直接搜索城市名", true);
    return;
  }
  setStatus("正在获取浏览器定位...");
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      updateOriginDisplay(pos.coords.latitude, pos.coords.longitude, true);
      els.locationInput.value = "当前位置";
      setStatus("定位成功，点击「自动规划」即可生成周边文字路线");
    },
    (err) => {
      setStatus(`定位失败（${err.message}），可直接输入城市或地标`, true);
    },
    { timeout: 8000 }
  );
}

// Route Planning
async function planRoutes() {
  const text = els.textInput.value.trim();
  if (!text) {
    setStatus("请先输入目标文案（如 2026-2027）", true);
    return;
  }

  stopPlayback();
  state.radiusM = Number(els.radiusSelect.value);
  const targetKm = Number(els.targetKmInput.value);
  els.planBtn.disabled = true;
  els.planSpinner.hidden = false;
  els.planBtnText.textContent = "正在清洗路网并弹性匹配...";
  setStatus("正在从 OpenStreetMap 清洗路网并执行单字弹性吸附，请稍候...");

  try {
    const resp = await fetch("/api/plan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        lat: state.origin.lat,
        lon: state.origin.lon,
        text,
        radius_m: state.radiusM,
        target_km: targetKm > 0 ? targetKm : null,
        layout_mode: els.layoutMode.value,
        top_k: 3,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || "路线规划失败");

    state.routes = data.routes || [];
    els.resultsSection.hidden = false;
    els.networkStats.textContent = `${data.network.nodes} 路口 · ${data.timing_sec.total}s${data.network.cached ? " (缓存)" : ""}`;
    renderRouteCards();

    if (state.routes.length > 0) {
      selectRoute(state.routes[0], true);
      setStatus(
        `已生成 ${state.routes.length} 套候选方案（基于 ${data.network.edges} 条清洗中心线 · 主倾角 ${data.network.dominant_orientations.join("°, ")}°）`
      );
    } else {
      setStatus("未找到合适路线，请扩大搜索半径或换个位置", true);
    }
  } catch (err) {
    setStatus(err.message || "规划出错，请稍后重试", true);
  } finally {
    els.planBtn.disabled = false;
    els.planSpinner.hidden = true;
    els.planBtnText.textContent = "自动规划对应路线";
  }
}

function renderRouteCards() {
  els.routeCards.innerHTML = "";
  for (const r of state.routes) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "route-card" + (state.activeRoute === r ? " active" : "");

    const charHtml = (r.char_breakdown || [])
      .map((c) => `<span class="char-pill">${c.char}: ${c.length_km}km</span>`)
      .join("");

    card.innerHTML = `
      <div class="route-card-top">
        <span class="route-card-title">${r.title}</span>
        <span class="score-badge">综合 ${r.score}</span>
      </div>
      <div class="route-card-metrics">
        <span>总长 <strong>${r.total_km} km</strong></span>
        <span>约 ${r.estimated_run_min} 分</span>
        <span>重复 ${r.repeat_pct ?? "--"}%</span>
        <span>绕路 ${r.max_detour_ratio ?? "--"}x</span>
        <span>均偏 ${r.mean_error_m}m</span>
      </div>
      <div class="char-pills">${charHtml}</div>
    `;
    card.addEventListener("click", () => selectRoute(r, true));
    els.routeCards.appendChild(card);
  }
}

function selectRoute(route, fitBounds = true) {
  stopPlayback();
  state.activeRoute = route;
  state.selectedGlyphIdx = null;
  els.glyphEditor.hidden = true;
  state.history = [];
  updateUndoButton();
  els.exportGpxBtn.disabled = false;
  els.playRouteBtn.disabled = false;
  renderRouteCards();
  syncTweakSliders(route);
  renderRouteOnMaps(route, fitBounds);
}

function pushHistory() {
  if (!state.activeRoute) return;
  state.history.push(JSON.parse(JSON.stringify(state.activeRoute)));
  if (state.history.length > 30) state.history.shift();
  updateUndoButton();
}

function updateUndoButton() {
  els.undoBtn.disabled = state.history.length === 0;
}

function undoEdit() {
  if (!state.history.length) return;
  stopPlayback();
  const prev = state.history.pop();
  const idx = state.routes.indexOf(state.activeRoute);
  if (idx >= 0) state.routes[idx] = prev;
  state.activeRoute = prev;
  updateUndoButton();
  renderRouteCards();
  syncTweakSliders(prev);
  renderRouteOnMaps(prev, false);
  setStatus("已撤销上一步手动微调");
}

function setEditMode(mode) {
  stopPlayback();
  if (mode !== "preview" && state.basemap === "gmaps") {
    switchBasemap("satellite");
    setStatus("已自动切回卫星图以启用实时拖拽编辑（编辑完可随时切回 Google）");
  }
  state.editMode = mode;
  document.querySelectorAll(".edit-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.edit === mode);
  });

  if (mode === "glyphs") {
    els.editBanner.textContent = "拖单字模式：拖动蓝色字符圆点单独挪动该字 · 点击字符可调宽高倾角";
    els.editBanner.hidden = false;
  } else if (mode === "waypoints") {
    els.editBanner.textContent = "拖拐点模式：拖动白点改走隔壁街道 · 点击橙线插入新拐点 · 右键白点删除 · Cmd/Ctrl+Z 撤销";
    els.editBanner.hidden = false;
    state.selectedGlyphIdx = null;
    els.glyphEditor.hidden = true;
  } else {
    els.editBanner.hidden = true;
    state.selectedGlyphIdx = null;
    els.glyphEditor.hidden = true;
  }

  if (state.activeRoute) {
    renderRouteOnMaps(state.activeRoute, false);
  }
}

function openGlyphEditor(boxIdx) {
  if (!state.activeRoute?.boxes?.[boxIdx]) return;
  state.selectedGlyphIdx = boxIdx;
  const b = state.activeRoute.boxes[boxIdx];
  switchTab("tweak");
  els.glyphEditor.hidden = false;
  els.glyphEditorLabel.textContent = `第 ${boxIdx + 1} 字「${b.char}」`;
  els.glyphWidth.value = Math.round(b.width_m);
  els.glyphWidthVal.textContent = `${Math.round(b.width_m)}m`;
  els.glyphHeight.value = Math.round(b.height_m);
  els.glyphHeightVal.textContent = `${Math.round(b.height_m)}m`;
  els.glyphAngle.value = Math.round(b.angle_deg);
  els.glyphAngleVal.textContent = `${Math.round(b.angle_deg)}°`;
  syncRangeFallbackProgress();
  renderRouteOnMaps(state.activeRoute, false);
}

function syncTweakSliders(route) {
  const p = route.params || {};
  els.tweakWidth.value = Math.round(p.char_width_m || 380);
  els.tweakWidthVal.textContent = `${Math.round(p.char_width_m || 380)}m`;
  els.tweakHeight.value = Math.round(p.char_height_m || 520);
  els.tweakHeightVal.textContent = `${Math.round(p.char_height_m || 520)}m`;
  els.tweakAngle.value = Math.round(p.angle_deg || 0);
  els.tweakAngleVal.textContent = `${Math.round(p.angle_deg || 0)}°`;
  els.tweakBend.value = Math.round(p.bend_angle_deg || 0);
  els.tweakBendVal.textContent = `${Math.round(p.bend_angle_deg || 0)}°`;
  els.tweakBendWrap.hidden = p.mode !== "bent" && p.mode !== "curved";
  syncRangeFallbackProgress();
}

async function applyBoxSnap() {
  if (!state.activeRoute?.boxes?.length) return;
  setStatus("正在按单字微调位置重新贴合真实道路...");
  try {
    const resp = await fetch("/api/snap-boxes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        origin_lat: state.origin.lat,
        origin_lon: state.origin.lon,
        radius_m: state.radiusM,
        text: state.activeRoute.text,
        mode: state.activeRoute.params?.mode || "bent",
        params: state.activeRoute.params || {},
        boxes: state.activeRoute.boxes,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || "单字微调失败");
    const updated = data.route;
    const idx = state.routes.indexOf(state.activeRoute);
    if (idx >= 0) {
      updated.rank = state.activeRoute.rank;
      updated.title = `${state.activeRoute.title.replace(/ \(已微调\)| \(手动微调\)/g, "")} (手动微调)`;
      state.routes[idx] = updated;
    }
    state.activeRoute = updated;
    renderRouteCards();
    renderRouteOnMaps(updated, false);
    setStatus(`单字已重新贴路：总长 ${updated.total_km} km · 综合 ${updated.score}/100 · 最大绕路 ${updated.max_detour_ratio}x`);
  } catch (err) {
    setStatus(err.message || "单字微调失败", true);
  }
}

async function applyWaypointReroute(waypoints) {
  if (!state.activeRoute) return;
  setStatus("正在沿真实道路重新连接拐点...");
  try {
    const baseMeta = {
      text: state.activeRoute.text,
      mode: state.activeRoute.mode,
      score: state.activeRoute.score,
      shape_score: state.activeRoute.shape_score,
      detour_score: state.activeRoute.detour_score,
      mean_error_m: state.activeRoute.mean_error_m,
      coverage_pct: state.activeRoute.coverage_pct,
      max_detour_ratio: state.activeRoute.max_detour_ratio,
      aperture_violations: state.activeRoute.aperture_violations,
      center: state.activeRoute.center,
      params: state.activeRoute.params,
      boxes: state.activeRoute.boxes,
      ideal_latlon: state.activeRoute.ideal_latlon,
      char_breakdown: state.activeRoute.char_breakdown,
    };
    const resp = await fetch("/api/reroute-waypoints", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        origin_lat: state.origin.lat,
        origin_lon: state.origin.lon,
        radius_m: state.radiusM,
        text: state.activeRoute.text,
        waypoints,
        base_meta: baseMeta,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || "拐点重算失败");
    const updated = data.route;
    const idx = state.routes.indexOf(state.activeRoute);
    if (idx >= 0) {
      updated.rank = state.activeRoute.rank;
      updated.title = `${state.activeRoute.title.replace(/ \(已微调\)| \(手动微调\)/g, "")} (手动微调)`;
      state.routes[idx] = updated;
    }
    state.activeRoute = updated;
    renderRouteCards();
    renderRouteOnMaps(updated, false);
    setStatus(`局部路线已更新：总长 ${updated.total_km} km · 重复 ${updated.repeat_pct}% · 共 ${updated.waypoints.length} 个拐点`);
  } catch (err) {
    setStatus(err.message || "拐点重算失败", true);
  }
}

function insertWaypointAlongRoute(clickLatLng) {
  if (!state.activeRoute?.waypoints || state.activeRoute.waypoints.length < 2) return;
  const routePts = state.activeRoute.route_latlon || [];
  const wps = state.activeRoute.waypoints;
  if (routePts.length < 2) return;

  const wpIdx = [];
  let cursor = 0;
  for (let w = 0; w < wps.length; w++) {
    let bestI = cursor;
    let bestD = Infinity;
    for (let i = cursor; i < routePts.length; i++) {
      const d = Math.hypot(routePts[i][0] - wps[w].lat, routePts[i][1] - wps[w].lon);
      if (d < bestD) {
        bestD = d;
        bestI = i;
        if (d < 1e-5) break;
      }
    }
    wpIdx.push(bestI);
    cursor = bestI;
  }

  let clickRouteIdx = 0;
  let bestClickD = Infinity;
  for (let i = 0; i < routePts.length; i++) {
    const d = Math.hypot(routePts[i][0] - clickLatLng.lat, routePts[i][1] - clickLatLng.lng);
    if (d < bestClickD) {
      bestClickD = d;
      clickRouteIdx = i;
    }
  }

  let insertAt = wps.length - 1;
  for (let w = 0; w < wpIdx.length - 1; w++) {
    if (clickRouteIdx >= wpIdx[w] && clickRouteIdx <= wpIdx[w + 1]) {
      insertAt = w + 1;
      break;
    }
  }

  pushHistory();
  const nextWps = wps.map((x) => ({ ...x }));
  nextWps.splice(insertAt, 0, {
    lat: clickLatLng.lat,
    lon: clickLatLng.lng,
    char: "✦",
    kind: "manual",
  });
  applyWaypointReroute(nextWps);
}

// Simulated Run Playback Animation
function stopPlayback() {
  state.playing = false;
  if (state.playRaf) {
    cancelAnimationFrame(state.playRaf);
    state.playRaf = null;
  }
  playLayer.clearLayers();
  els.playRouteBtn.textContent = "▶ 试跑";
  els.playRouteBtn.classList.remove("playing");
  els.hudPlayKm.hidden = true;
}

function togglePlayback() {
  if (state.playing) {
    stopPlayback();
    return;
  }
  const pts = state.activeRoute?.route_latlon;
  if (!pts || pts.length < 2) return;
  if (state.basemap === "gmaps") switchBasemap("satellite");

  state.playing = true;
  els.playRouteBtn.textContent = "■ 停止";
  els.playRouteBtn.classList.add("playing");
  els.hudPlayKm.hidden = false;

  // Build cumulative distance array in meters
  const cum = [0];
  for (let i = 1; i < pts.length; i++) {
    const dLat = (pts[i][0] - pts[i - 1][0]) * 110540;
    const dLon = (pts[i][1] - pts[i - 1][1]) * Math.cos((pts[i][0] * Math.PI) / 180) * 111320;
    cum.push(cum[i - 1] + Math.hypot(dLat, dLon));
  }
  const totalM = cum[cum.length - 1] || 1;
  const durationMs = Math.max(4500, Math.min(11000, totalM * 0.42));

  playLayer.clearLayers();
  const progressLine = L.polyline([pts[0]], {
    color: "#38bdf8",
    weight: 5.5,
    opacity: 0.95,
    lineJoin: "round",
    lineCap: "round",
  }).addTo(playLayer);

  const runnerIcon = L.divIcon({
    className: "",
    html: `<div class="runner-dot"></div>`,
    iconSize: [16, 16],
    iconAnchor: [8, 8],
  });
  const runnerMarker = L.marker(pts[0], { icon: runnerIcon, interactive: false, zIndexOffset: 1200 }).addTo(playLayer);

  const tStart = performance.now();
  const tick = (now) => {
    if (!state.playing) return;
    const frac = Math.min(1, (now - tStart) / durationMs);
    const targetM = frac * totalM;

    let idx = 1;
    while (idx < cum.length - 1 && cum[idx] < targetM) idx++;
    const segLen = Math.max(1e-6, cum[idx] - cum[idx - 1]);
    const localT = Math.max(0, Math.min(1, (targetM - cum[idx - 1]) / segLen));
    const curLat = pts[idx - 1][0] + (pts[idx][0] - pts[idx - 1][0]) * localT;
    const curLon = pts[idx - 1][1] + (pts[idx][1] - pts[idx - 1][1]) * localT;

    const drawn = pts.slice(0, idx);
    drawn.push([curLat, curLon]);
    progressLine.setLatLngs(drawn);
    runnerMarker.setLatLng([curLat, curLon]);
    els.hudPlayKm.textContent = `${(targetM / 1000).toFixed(2)} km`;

    if (frac < 1) {
      state.playRaf = requestAnimationFrame(tick);
    } else {
      setTimeout(() => {
        if (state.playing) stopPlayback();
      }, 900);
    }
  };
  state.playRaf = requestAnimationFrame(tick);
}

// Render Route & Handles
function renderRouteOnMaps(route, fitBounds) {
  els.activeRouteHud.hidden = false;
  els.hudText.textContent = route.text;
  els.hudKm.textContent = route.total_km;
  els.hudScore.textContent = route.score;
  els.hudTime.textContent = route.estimated_run_min;

  idealLayer.clearLayers();
  routeLayer.clearLayers();
  milestoneLayer.clearLayers();
  handleLayer.clearLayers();

  if (els.toggleIdeal.checked && route.ideal_latlon) {
    for (const poly of route.ideal_latlon) {
      L.polyline(poly, {
        color: "#38bdf8",
        weight: 2.5,
        opacity: 0.72,
        dashArray: "6 6",
      }).addTo(idealLayer);
    }
  }

  const hitLine = L.polyline(route.route_latlon, {
    color: "#0b111c",
    weight: state.editMode === "waypoints" ? 14 : 8,
    opacity: state.editMode === "waypoints" ? 0.5 : 0.65,
    lineJoin: "round",
    lineCap: "round",
    interactive: state.editMode === "waypoints",
  }).addTo(routeLayer);

  const mainLine = L.polyline(route.route_latlon, {
    color: "#f97316",
    weight: 4.5,
    opacity: 0.98,
    lineJoin: "round",
    lineCap: "round",
    interactive: state.editMode === "waypoints",
  }).addTo(routeLayer);

  if (state.editMode === "waypoints") {
    const onLineClick = (e) => {
      L.DomEvent.stopPropagation(e);
      insertWaypointAlongRoute(e.latlng);
    };
    hitLine.on("click", onLineClick);
    mainLine.on("click", onLineClick);
  }

  if (els.toggleMilestones.checked && route.milestones && state.editMode !== "waypoints") {
    const step = route.total_km > 22 ? 2 : 1;
    route.milestones.forEach((m, idx) => {
      const isStart = idx === 0;
      const isEnd = idx === route.milestones.length - 1;
      if (!isStart && !isEnd && Math.round(m.km) % step !== 0) return;
      const cls = isStart ? "milestone-tag start" : isEnd ? "milestone-tag end" : "milestone-tag";
      const icon = L.divIcon({
        className: "",
        html: `<div class="${cls}">${m.label}</div>`,
        iconSize: [0, 0],
        iconAnchor: [-6, 10],
      });
      L.marker([m.lat, m.lon], { icon, interactive: false }).addTo(milestoneLayer);
      L.circleMarker([m.lat, m.lon], {
        radius: isStart || isEnd ? 5 : 3.2,
        color: "#ffffff",
        weight: 1.5,
        fillColor: isStart ? "#16a34a" : isEnd ? "#dc2626" : "#f97316",
        fillOpacity: 1,
      }).addTo(milestoneLayer);
    });
  }

  if (state.editMode === "preview" && route.params?.center_lat) {
    const anchorIcon = L.divIcon({
      className: "",
      html: `<div class="anchor-handle" title="拖动平移整组文字并重新贴路">✥</div>`,
      iconSize: [24, 24],
      iconAnchor: [12, 12],
    });
    const handle = L.marker([route.params.center_lat, route.params.center_lon], {
      icon: anchorIcon,
      draggable: true,
      zIndexOffset: 900,
    }).addTo(handleLayer);

    handle.on("dragend", (e) => {
      pushHistory();
      const pos = e.target.getLatLng();
      state.activeRoute.params.center_lat = pos.lat;
      state.activeRoute.params.center_lon = pos.lng;
      scheduleResnap();
    });
  } else if (state.editMode === "glyphs" && route.boxes?.length) {
    route.boxes.forEach((b, bIdx) => {
      const sel = state.selectedGlyphIdx === bIdx ? " selected" : "";
      const icon = L.divIcon({
        className: "",
        html: `<div class="glyph-handle${sel}" title="拖动移动「${b.char}」· 点击可单独调宽高/倾角">${b.char}</div>`,
        iconSize: [28, 28],
        iconAnchor: [14, 14],
      });
      const mk = L.marker([b.lat, b.lon], {
        icon,
        draggable: true,
        zIndexOffset: 950 + bIdx,
      }).addTo(handleLayer);

      mk.on("click", () => openGlyphEditor(bIdx));
      mk.on("dragend", (e) => {
        pushHistory();
        const pos = e.target.getLatLng();
        state.activeRoute.boxes[bIdx].lat = Number(pos.lat.toFixed(6));
        state.activeRoute.boxes[bIdx].lon = Number(pos.lng.toFixed(6));
        state.selectedGlyphIdx = bIdx;
        applyBoxSnap();
      });
    });
  } else if (state.editMode === "waypoints" && route.waypoints?.length) {
    route.waypoints.forEach((wp, wIdx) => {
      const isStart = wIdx === 0;
      const isEnd = wIdx === route.waypoints.length - 1;
      const cls = isStart ? " start" : isEnd ? " end" : "";
      const sz = isStart || isEnd ? 18 : 15;
      const icon = L.divIcon({
        className: "",
        html: `<div class="waypoint-handle${cls}" title="拐点 #${wIdx + 1} (${wp.char}) · 拖动改路 · 右键删除"></div>`,
        iconSize: [sz, sz],
        iconAnchor: [sz / 2, sz / 2],
      });
      const mk = L.marker([wp.lat, wp.lon], {
        icon,
        draggable: true,
        zIndexOffset: 920 + wIdx,
      }).addTo(handleLayer);

      mk.on("dragend", (e) => {
        pushHistory();
        const pos = e.target.getLatLng();
        const nextWps = state.activeRoute.waypoints.map((x) => ({ ...x }));
        nextWps[wIdx].lat = pos.lat;
        nextWps[wIdx].lon = pos.lng;
        applyWaypointReroute(nextWps);
      });

      mk.on("contextmenu", (e) => {
        L.DomEvent.stopPropagation(e);
        L.DomEvent.preventDefault(e);
        if (state.activeRoute.waypoints.length <= 2) {
          setStatus("至少需要保留起点和终点 2 个拐点", true);
          return;
        }
        pushHistory();
        const nextWps = state.activeRoute.waypoints.filter((_, i) => i !== wIdx);
        applyWaypointReroute(nextWps);
      });
    });
  }

  if (fitBounds && route.route_latlon.length > 1) {
    map.fitBounds(mainLine.getBounds(), { padding: [60, 60] });
  }

  if (state.basemap === "gmaps" && state.gmapsInstance) {
    renderRouteOnGoogleMaps(route, fitBounds);
  }
}

// Whole-text Resnap
function scheduleResnap() {
  if (!state.activeRoute) return;
  clearTimeout(state.snapTimer);
  state.snapTimer = setTimeout(runResnap, 180);
}

async function runResnap() {
  if (!state.activeRoute) return;
  const p = state.activeRoute.params;
  setStatus("正在按微调参数实时重新贴合真实道路...");
  try {
    const resp = await fetch("/api/snap", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        origin_lat: state.origin.lat,
        origin_lon: state.origin.lon,
        radius_m: state.radiusM,
        text: state.activeRoute.text,
        center_lat: p.center_lat,
        center_lon: p.center_lon,
        char_width_m: Number(els.tweakWidth.value),
        char_height_m: Number(els.tweakHeight.value),
        angle_deg: Number(els.tweakAngle.value),
        bend_angle_deg: Number(els.tweakBend.value),
        mode: p.mode,
        elastic: true,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || "重新贴合失败");
    const updated = data.route;
    const idx = state.routes.indexOf(state.activeRoute);
    if (idx >= 0) {
      updated.rank = state.activeRoute.rank;
      updated.title = `${state.activeRoute.title.replace(/ \(已微调\)| \(手动微调\)/g, "")} (已微调)`;
      state.routes[idx] = updated;
    }
    state.activeRoute = updated;
    renderRouteCards();
    renderRouteOnMaps(updated, false);
    setStatus(`已重新贴合：总长 ${updated.total_km} km · 综合 ${updated.score}/100`);
  } catch (err) {
    setStatus(err.message || "微调贴合失败", true);
  }
}

// Export GPX
async function exportGpx() {
  if (!state.activeRoute) return;
  try {
    const name = `${els.locationInput.value.trim() || "route"}_${state.activeRoute.text}`;
    const resp = await fetch("/api/export-gpx", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        route_latlon: state.activeRoute.route_latlon,
      }),
    });
    if (!resp.ok) throw new Error("GPX 导出失败");
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${state.activeRoute.text.replace(/[^A-Za-z0-9_-]/g, "_")}_${state.activeRoute.total_km}km.gpx`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    setStatus("已导出标准 GPX 1.1 轨迹文件，可导入佳明 / 高驰 / Keep / Strava");
  } catch (err) {
    setStatus(err.message, true);
  }
}

// WGS-84 -> GCJ-02 offset helper for Mainland China Google Maps street mode
function outOfChina(lat, lon) {
  return lon < 72.004 || lon > 137.8347 || lat < 0.8293 || lat > 55.8271;
}

function wgs84ToGcj02(lat, lon) {
  if (outOfChina(lat, lon)) return [lat, lon];
  const a = 6378245.0;
  const ee = 0.00669342162296594323;
  const x = lon - 105.0;
  const y = lat - 35.0;
  let dLat =
    -100.0 +
    2.0 * x +
    3.0 * y +
    0.2 * y * y +
    0.1 * x * y +
    0.2 * Math.sqrt(Math.abs(x)) +
    ((20.0 * Math.sin(6.0 * x * Math.PI) + 20.0 * Math.sin(2.0 * x * Math.PI)) * 2.0) / 3.0 +
    ((20.0 * Math.sin(y * Math.PI) + 40.0 * Math.sin((y / 3.0) * Math.PI)) * 2.0) / 3.0 +
    ((160.0 * Math.sin((y / 12.0) * Math.PI) + 320 * Math.sin((y * Math.PI) / 30.0)) * 2.0) / 3.0;
  let dLon =
    300.0 +
    x +
    2.0 * y +
    0.1 * x * x +
    0.1 * x * y +
    0.1 * Math.sqrt(Math.abs(x)) +
    ((20.0 * Math.sin(6.0 * x * Math.PI) + 20.0 * Math.sin(2.0 * x * Math.PI)) * 2.0) / 3.0 +
    ((20.0 * Math.sin(x * Math.PI) + 40.0 * Math.sin((x / 3.0) * Math.PI)) * 2.0) / 3.0 +
    ((150.0 * Math.sin((x / 12.0) * Math.PI) + 300.0 * Math.sin((x / 30.0) * Math.PI)) * 2.0) / 3.0;
  const radLat = (lat / 180.0) * Math.PI;
  let magic = Math.sin(radLat);
  magic = 1 - ee * magic * magic;
  const sqrtMagic = Math.sqrt(magic);
  dLat = (dLat * 180.0) / (((a * (1 - ee)) / (magic * sqrtMagic)) * Math.PI);
  dLon = (dLon * 180.0) / ((a / sqrtMagic) * Math.cos(radLat) * Math.PI);
  return [lat + dLat, lon + dLon];
}

// Basemap Switching
function switchBasemap(mode) {
  if (mode === "gmaps" && !state.gmapsKey) {
    openSettingsDialog();
    setStatus("如需切换 Google Maps 底图，请先填写 API Key（留空可继续免费使用）");
    return;
  }

  state.basemap = mode;
  document.querySelectorAll(".basemap-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.basemap === mode);
  });

  if (mode === "gmaps") {
    stopPlayback();
    els.leafletMapEl.hidden = true;
    els.googleMapEl.hidden = false;
    ensureGoogleMapsLoaded()
      .then(() => {
        if (state.activeRoute) renderRouteOnGoogleMaps(state.activeRoute, true);
      })
      .catch((err) => {
        setStatus(`Google Maps 加载失败：${err.message}，已切回免费卫星图`, true);
        switchBasemap("satellite");
      });
  } else {
    els.googleMapEl.hidden = true;
    els.leafletMapEl.hidden = false;
    Object.values(tileLayers).forEach((layer) => {
      if (map.hasLayer(layer)) map.removeLayer(layer);
    });
    tileLayers[mode].addTo(map);
    map.invalidateSize();
  }
}

function ensureGoogleMapsLoaded() {
  if (state.gmapsLoaded && state.gmapsInstance) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const init = () => {
      state.gmapsLoaded = true;
      const [lat, lon] = state.gmapsGcj
        ? wgs84ToGcj02(state.origin.lat, state.origin.lon)
        : [state.origin.lat, state.origin.lon];
      state.gmapsInstance = new window.google.maps.Map(els.googleMapEl, {
        center: { lat, lng: lon },
        zoom: 14,
        mapTypeId: "hybrid",
      });
      resolve();
    };
    if (window.google && window.google.maps) {
      init();
      return;
    }
    const script = document.createElement("script");
    script.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(state.gmapsKey)}`;
    script.async = true;
    script.onload = init;
    script.onerror = () => reject(new Error("脚本加载失败，请检查网络或 API Key"));
    document.head.appendChild(script);
  });
}

function renderRouteOnGoogleMaps(route, fitBounds) {
  if (!state.gmapsInstance || !window.google) return;
  for (const ov of state.gmapsOverlays) ov.setMap(null);
  state.gmapsOverlays = [];

  const mapCoord = ([lat, lon]) => {
    const [glat, glon] = state.gmapsGcj ? wgs84ToGcj02(lat, lon) : [lat, lon];
    return { lat: glat, lng: glon };
  };

  if (els.toggleIdeal.checked && route.ideal_latlon) {
    for (const poly of route.ideal_latlon) {
      const pl = new window.google.maps.Polyline({
        path: poly.map(mapCoord),
        strokeColor: "#38bdf8",
        strokeOpacity: 0.75,
        strokeWeight: 2,
        map: state.gmapsInstance,
      });
      state.gmapsOverlays.push(pl);
    }
  }

  const path = route.route_latlon.map(mapCoord);
  const main = new window.google.maps.Polyline({
    path,
    strokeColor: "#f97316",
    strokeOpacity: 0.98,
    strokeWeight: 4.5,
    map: state.gmapsInstance,
  });
  state.gmapsOverlays.push(main);

  if (fitBounds && path.length > 1) {
    const bounds = new window.google.maps.LatLngBounds();
    path.forEach((pt) => bounds.extend(pt));
    state.gmapsInstance.fitBounds(bounds);
  }
}

// Native <dialog> Settings + Light-Dismiss Fallback
function openSettingsDialog() {
  els.gmapsKeyInput.value = state.gmapsKey;
  els.gmapsGcjToggle.checked = state.gmapsGcj;
  els.settingsDialog.showModal();
}

els.openSettingsBtn.addEventListener("click", openSettingsDialog);
els.settingsDialog.addEventListener("close", () => {
  const action = els.settingsDialog.returnValue;
  els.settingsDialog.returnValue = "";
  if (action === "save") {
    const newKey = els.gmapsKeyInput.value.trim();
    const keyChanged = newKey !== state.gmapsKey;
    state.gmapsKey = newKey;
    state.gmapsGcj = els.gmapsGcjToggle.checked;
    localStorage.setItem("gps_text_route_gmaps_key", state.gmapsKey);
    localStorage.setItem("gps_text_route_gmaps_gcj", String(state.gmapsGcj));
    if (keyChanged) {
      state.gmapsLoaded = false;
      state.gmapsInstance = null;
    }
    setStatus(state.gmapsKey ? "已保存 Google Maps API Key，可点击顶部切换 Google 底图" : "已清除 API Key，继续使用免费底图");
  }
});

if (!("closedBy" in HTMLDialogElement.prototype)) {
  const outside = (e, dialog) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  let pressedOutside = false;
  els.settingsDialog.addEventListener("pointerdown", (e) => {
    pressedOutside = outside(e, els.settingsDialog);
  });
  els.settingsDialog.addEventListener("pointerup", (e) => {
    if (pressedOutside && outside(e, els.settingsDialog)) {
      els.settingsDialog.close("cancel");
    }
  });
}

function syncRangeFallbackProgress() {
  if (CSS.supports("accent-color", "#f97316")) return;
  document.querySelectorAll('input[type="range"]').forEach((slider) => {
    const min = Number(slider.min || 0);
    const max = Number(slider.max || 100);
    const val = Number(slider.value || 0);
    const pct = max > min ? ((val - min) / (max - min)) * 100 : 0;
    slider.style.setProperty("--progress", `${pct}%`);
  });
}

// Event Bindings
document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

els.collapseSidebarBtn.addEventListener("click", () => setSidebarCollapsed(true));
els.expandSidebarBtn.addEventListener("click", () => setSidebarCollapsed(false));

els.searchBtn.addEventListener("click", searchLocation);
els.locationInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    searchLocation();
  }
});
els.locateBtn.addEventListener("click", locateUser);
els.planBtn.addEventListener("click", planRoutes);

document.querySelectorAll(".quick-texts .chip-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    els.textInput.value = btn.dataset.text;
    planRoutes();
  });
});

els.radiusSelect.addEventListener("change", () => {
  state.radiusM = Number(els.radiusSelect.value);
  updateOriginDisplay(state.origin.lat, state.origin.lon, false);
});

els.targetKmInput.addEventListener("input", () => {
  const v = Number(els.targetKmInput.value);
  els.targetKmVal.textContent = v === 0 ? "自动" : `${v} km`;
  syncRangeFallbackProgress();
});

[
  [els.tweakWidth, els.tweakWidthVal, "m"],
  [els.tweakHeight, els.tweakHeightVal, "m"],
  [els.tweakAngle, els.tweakAngleVal, "°"],
  [els.tweakBend, els.tweakBendVal, "°"],
].forEach(([slider, out, unit]) => {
  slider.addEventListener("pointerdown", () => pushHistory());
  slider.addEventListener("input", () => {
    out.textContent = `${slider.value}${unit}`;
    syncRangeFallbackProgress();
    scheduleResnap();
  });
});

els.glyphEditorClose.addEventListener("click", () => {
  state.selectedGlyphIdx = null;
  els.glyphEditor.hidden = true;
  if (state.activeRoute) renderRouteOnMaps(state.activeRoute, false);
});

[
  [els.glyphWidth, els.glyphWidthVal, "width_m", "m"],
  [els.glyphHeight, els.glyphHeightVal, "height_m", "m"],
  [els.glyphAngle, els.glyphAngleVal, "angle_deg", "°"],
].forEach(([slider, out, prop, unit]) => {
  slider.addEventListener("pointerdown", () => pushHistory());
  slider.addEventListener("input", () => {
    if (state.selectedGlyphIdx === null || !state.activeRoute?.boxes?.[state.selectedGlyphIdx]) return;
    out.textContent = `${slider.value}${unit}`;
    syncRangeFallbackProgress();
    state.activeRoute.boxes[state.selectedGlyphIdx][prop] = Number(slider.value);
    clearTimeout(state.glyphTimer);
    state.glyphTimer = setTimeout(() => applyBoxSnap(), 200);
  });
});

els.toggleIdeal.addEventListener("change", () => {
  if (state.activeRoute) renderRouteOnMaps(state.activeRoute, false);
});
els.toggleMilestones.addEventListener("change", () => {
  if (state.activeRoute) renderRouteOnMaps(state.activeRoute, false);
});

els.playRouteBtn.addEventListener("click", togglePlayback);
els.exportGpxBtn.addEventListener("click", exportGpx);
els.openGmapsLinkBtn.addEventListener("click", () => {
  const c = state.activeRoute ? state.activeRoute.center : state.origin;
  window.open(`https://www.google.com/maps/@${c.lat},${c.lon},14z`, "_blank", "noopener");
});

document.querySelectorAll(".basemap-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchBasemap(btn.dataset.basemap));
});

document.querySelectorAll(".edit-btn").forEach((btn) => {
  btn.addEventListener("click", () => setEditMode(btn.dataset.edit));
});

els.undoBtn.addEventListener("click", undoEdit);

window.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z" && !e.shiftKey) {
    if (document.activeElement && ["INPUT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
    if (state.history.length > 0) {
      e.preventDefault();
      undoEdit();
    }
  }
});

// Boot
updateOriginDisplay(state.origin.lat, state.origin.lon, true);
syncRangeFallbackProgress();
loadPresets();
planRoutes();
