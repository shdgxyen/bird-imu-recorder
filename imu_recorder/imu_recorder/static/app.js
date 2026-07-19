(() => {
  "use strict";

  const MAX_POINTS = 1000;
  const RAW_LIMIT = 20;
  const REFRESH_MS = 40; // 25 Hz: batch WebSocket messages before touching the DOM.
  const ALL_FIELDS = [
    "ax_g", "ay_g", "az_g",
    "gx_dps", "gy_dps", "gz_dps",
    "roll_deg", "pitch_deg", "yaw_deg",
  ];
  const COLORS = {
    x: "#42d9e8",
    y: "#ffbd5c",
    z: "#d38cff",
  };

  const byId = (id) => document.getElementById(id);
  const dom = {
    connectionBadge: byId("connectionBadge"),
    connectionText: byId("connectionText"),
    downloadCsv: byId("downloadCsv"),
    sourceValue: byId("sourceValue"),
    sourceDetail: byId("sourceDetail"),
    rateValue: byId("rateValue"),
    parserValue: byId("parserValue"),
    totalValue: byId("totalValue"),
    anomalyValue: byId("anomalyValue"),
    droppedValue: byId("droppedValue"),
    rawFrames: byId("rawFrames"),
    rawCount: byId("rawCount"),
    lastUpdateValue: byId("lastUpdateValue"),
  };

  const valueElements = {
    ax_g: byId("axValue"),
    ay_g: byId("ayValue"),
    az_g: byId("azValue"),
    gx_dps: byId("gxValue"),
    gy_dps: byId("gyValue"),
    gz_dps: byId("gzValue"),
    roll_deg: byId("rollValue"),
    pitch_deg: byId("pitchValue"),
    yaw_deg: byId("yawValue"),
  };

  const state = {
    socket: null,
    reconnectTimer: null,
    reconnectAttempts: 0,
    websocketState: "connecting",
    websocketDetail: "",
    sensorState: "unknown",
    sensorStatus: {},
    pending: [],
    samples: [],
    rawFrames: [],
    metrics: {},
    latestRecord: {},
    latestValues: {},
    observedInvalid: 0,
    clientDropped: 0,
    csv: null,
  };

  class LineChart {
    constructor(canvas, series) {
      this.canvas = canvas;
      this.series = series;
      this.context = canvas.getContext("2d", { alpha: true });
    }

    render(samples) {
      const rect = this.canvas.getBoundingClientRect();
      const width = Math.max(1, Math.round(rect.width));
      const height = Math.max(1, Math.round(rect.height));
      const pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
      const targetWidth = Math.round(width * pixelRatio);
      const targetHeight = Math.round(height * pixelRatio);

      if (this.canvas.width !== targetWidth || this.canvas.height !== targetHeight) {
        this.canvas.width = targetWidth;
        this.canvas.height = targetHeight;
      }

      const ctx = this.context;
      ctx.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
      ctx.clearRect(0, 0, width, height);

      const margin = { left: 52, right: 16, top: 14, bottom: 28 };
      const plotWidth = Math.max(1, width - margin.left - margin.right);
      const plotHeight = Math.max(1, height - margin.top - margin.bottom);
      const values = [];
      for (const sample of samples) {
        for (const item of this.series) {
          const value = finiteNumber(sample[item.field]);
          if (value !== null) values.push(value);
        }
      }

      this.drawGrid(ctx, width, height, margin, plotWidth, plotHeight, values);
      if (!values.length || !samples.length) {
        ctx.fillStyle = "rgba(139, 164, 184, 0.48)";
        ctx.font = '11px "SFMono-Regular", Consolas, monospace';
        ctx.textAlign = "center";
        ctx.fillText("等待数值数据", margin.left + plotWidth / 2, margin.top + plotHeight / 2);
        return;
      }

      let min = Math.min(...values);
      let max = Math.max(...values);
      if (min === max) {
        const expansion = Math.max(Math.abs(min) * 0.1, 1);
        min -= expansion;
        max += expansion;
      } else {
        const padding = Math.max((max - min) * 0.12, 0.0001);
        min -= padding;
        max += padding;
      }

      this.drawYAxis(ctx, margin, plotWidth, plotHeight, min, max);
      const xFor = (index) => {
        if (samples.length <= 1) return margin.left + plotWidth;
        return margin.left + (index / (samples.length - 1)) * plotWidth;
      };
      const yFor = (value) => margin.top + ((max - value) / (max - min)) * plotHeight;

      ctx.save();
      ctx.beginPath();
      ctx.rect(margin.left, margin.top, plotWidth, plotHeight);
      ctx.clip();
      for (const item of this.series) {
        ctx.beginPath();
        ctx.strokeStyle = item.color;
        ctx.lineWidth = 1.45;
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        ctx.globalAlpha = 0.92;
        let drawing = false;
        samples.forEach((sample, index) => {
          const value = finiteNumber(sample[item.field]);
          if (value === null) {
            drawing = false;
            return;
          }
          const x = xFor(index);
          const y = yFor(value);
          if (!drawing) {
            ctx.moveTo(x, y);
            drawing = true;
          } else {
            ctx.lineTo(x, y);
          }
        });
        ctx.stroke();
      }
      ctx.restore();
      ctx.globalAlpha = 1;

      const firstTime = finiteNumber(samples[0]?.t);
      const lastTime = finiteNumber(samples[samples.length - 1]?.t);
      const span = firstTime !== null && lastTime !== null
        ? Math.max(0, lastTime - firstTime)
        : null;
      ctx.fillStyle = "rgba(115, 140, 160, 0.62)";
      ctx.font = '9px "SFMono-Regular", Consolas, monospace';
      ctx.textAlign = "left";
      ctx.fillText(
        span === null ? `${samples.length} 点` : `时间窗 ${formatSpan(span)}  ·  ${samples.length} 点`,
        margin.left,
        height - 8,
      );
      ctx.textAlign = "right";
      ctx.fillText("实时", margin.left + plotWidth, height - 8);
    }

    drawGrid(ctx, width, height, margin, plotWidth, plotHeight, values) {
      ctx.save();
      ctx.lineWidth = 1;
      ctx.strokeStyle = "rgba(133, 174, 202, 0.075)";
      for (let i = 0; i <= 5; i += 1) {
        const x = margin.left + (plotWidth * i) / 5;
        ctx.beginPath();
        ctx.moveTo(x, margin.top);
        ctx.lineTo(x, margin.top + plotHeight);
        ctx.stroke();
      }
      for (let i = 0; i <= 4; i += 1) {
        const y = margin.top + (plotHeight * i) / 4;
        ctx.beginPath();
        ctx.moveTo(margin.left, y);
        ctx.lineTo(margin.left + plotWidth, y);
        ctx.stroke();
      }
      ctx.strokeStyle = "rgba(144, 184, 211, 0.11)";
      ctx.strokeRect(margin.left + 0.5, margin.top + 0.5, plotWidth - 1, plotHeight - 1);
      ctx.restore();
    }

    drawYAxis(ctx, margin, plotWidth, plotHeight, min, max) {
      ctx.save();
      ctx.fillStyle = "rgba(113, 139, 159, 0.64)";
      ctx.font = '9px "SFMono-Regular", Consolas, monospace';
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      for (let i = 0; i <= 4; i += 1) {
        const ratio = i / 4;
        const value = max - (max - min) * ratio;
        const y = margin.top + plotHeight * ratio;
        ctx.fillText(formatAxis(value, max - min), margin.left - 8, y);
      }
      if (min < 0 && max > 0) {
        const zeroY = margin.top + (max / (max - min)) * plotHeight;
        ctx.strokeStyle = "rgba(174, 206, 224, 0.16)";
        ctx.setLineDash([4, 5]);
        ctx.beginPath();
        ctx.moveTo(margin.left, zeroY);
        ctx.lineTo(margin.left + plotWidth, zeroY);
        ctx.stroke();
      }
      ctx.restore();
    }
  }

  const charts = [
    new LineChart(byId("accelChart"), [
      { field: "ax_g", color: COLORS.x },
      { field: "ay_g", color: COLORS.y },
      { field: "az_g", color: COLORS.z },
    ]),
    new LineChart(byId("gyroChart"), [
      { field: "gx_dps", color: COLORS.x },
      { field: "gy_dps", color: COLORS.y },
      { field: "gz_dps", color: COLORS.z },
    ]),
    new LineChart(byId("angleChart"), [
      { field: "roll_deg", color: COLORS.x },
      { field: "pitch_deg", color: COLORS.y },
      { field: "yaw_deg", color: COLORS.z },
    ]),
  ];

  function connect() {
    if (state.socket && state.socket.readyState <= WebSocket.OPEN) return;
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(`${protocol}//${window.location.host}/ws`);
    state.socket = socket;
    state.websocketState = "connecting";
    state.websocketDetail = "";
    renderConnectionStatus();

    socket.addEventListener("open", () => {
      state.reconnectAttempts = 0;
      state.websocketState = "connected";
      state.websocketDetail = "";
      renderConnectionStatus();
    });

    socket.addEventListener("message", (event) => {
      let message;
      try {
        message = JSON.parse(event.data);
      } catch (_error) {
        return;
      }
      handleMessage(message);
    });

    socket.addEventListener("close", () => {
      if (state.socket === socket) state.socket = null;
      scheduleReconnect();
    });

    socket.addEventListener("error", () => {
      state.websocketState = "disconnected";
      state.websocketDetail = "连接异常";
      renderConnectionStatus();
      socket.close();
    });
  }

  function scheduleReconnect() {
    if (state.reconnectTimer) return;
    const exponent = Math.min(state.reconnectAttempts, 5);
    const delay = Math.min(10000, 650 * (2 ** exponent));
    state.reconnectAttempts += 1;
    state.websocketState = "disconnected";
    state.websocketDetail = `${Math.max(1, Math.round(delay / 1000))} 秒后重连`;
    renderConnectionStatus();
    state.reconnectTimer = window.setTimeout(() => {
      state.reconnectTimer = null;
      connect();
    }, delay);
  }

  function handleMessage(message) {
    if (!message || typeof message !== "object") return;
    if (message.type === "snapshot") {
      applySnapshot(message.snapshot || message.payload || message);
      if (message.csv) configureCsv(message.csv);
      renderAll();
      return;
    }
    if (message.type === "record") {
      state.pending.push(message);
      if (state.pending.length > 4000) {
        const overflow = state.pending.length - 2000;
        state.pending.splice(0, overflow);
        state.clientDropped += overflow;
      }
      return;
    }
    if (message.type === "status") {
      applySensorStatus(message.status || { sensor_state: message.sensor_state });
      mergeMetrics(message.metrics);
      renderConnectionStatus();
      renderMetrics();
      return;
    }
    if (message.type === "metrics") {
      applySensorStatus(message.status);
      mergeMetrics(message.metrics);
      renderConnectionStatus();
      renderMetrics();
      return;
    }
    if (message.type === "heartbeat") {
      applySensorStatus(message.status);
      mergeMetrics(message.metrics);
      if (message.csv) configureCsv(message.csv);
      renderConnectionStatus();
      renderMetrics();
    }
  }

  function applySnapshot(snapshot) {
    if (!snapshot || typeof snapshot !== "object") return;
    state.samples = [];
    state.rawFrames = [];
    state.latestRecord = {};
    state.latestValues = {};
    state.observedInvalid = 0;
    applySensorStatus(
      snapshot.status || (snapshot.sensor_state ? { sensor_state: snapshot.sensor_state } : null),
    );
    mergeMetrics(snapshot.metrics, true);

    const records = Array.isArray(snapshot.records) ? snapshot.records.slice(-MAX_POINTS) : [];
    for (const record of records) appendRecord(record, false);
    if (snapshot.latest && typeof snapshot.latest === "object") {
      state.latestRecord = { ...state.latestRecord, ...snapshot.latest };
    }
    if (Array.isArray(snapshot.raw_frames)) {
      state.rawFrames = snapshot.raw_frames.slice(-RAW_LIMIT).reverse();
    }
  }

  function flushPending() {
    if (!state.pending.length) return;
    const batch = state.pending.splice(0, state.pending.length);
    for (const event of batch) {
      mergeMetrics(event.metrics);
      appendRecord(event.record, true);
    }
    renderAll();
  }

  function appendRecord(record, includeRaw) {
    if (!record || typeof record !== "object") return;
    state.latestRecord = { ...state.latestRecord, ...record };
    let hasNumericField = false;
    for (const field of ALL_FIELDS) {
      const value = finiteNumber(record[field]);
      if (value !== null) {
        state.latestValues[field] = value;
        hasNumericField = true;
      }
    }

    if (hasNumericField) {
      const sample = { t: recordTime(record) };
      for (const field of ALL_FIELDS) sample[field] = state.latestValues[field];
      state.samples.push(sample);
      if (state.samples.length > MAX_POINTS) {
        state.samples.splice(0, state.samples.length - MAX_POINTS);
      }
    }

    if (isPacketBad(record.packet_ok)) state.observedInvalid += 1;
    if (includeRaw && hasRawPayload(record)) {
      state.rawFrames.unshift({
        pc_time_iso: record.pc_time_iso,
        packet_index: record.packet_index,
        parser: record.parser,
        packet_ok: record.packet_ok,
        raw_text: record.raw_text,
        raw_hex: record.raw_hex,
      });
      if (state.rawFrames.length > RAW_LIMIT) state.rawFrames.length = RAW_LIMIT;
    }
  }

  function mergeMetrics(metrics, replace = false) {
    if (!metrics || typeof metrics !== "object") return;
    state.metrics = replace ? { ...metrics } : { ...state.metrics, ...metrics };
    const metricSensorState = normalizeSensorState(metrics.sensor_state);
    if (metricSensorState && metricSensorState !== state.sensorState) {
      applySensorStatus({ sensor_state: metricSensorState });
    }
  }

  function applySensorStatus(status) {
    if (!status || typeof status !== "object") return;
    const sensorState = normalizeSensorState(status.sensor_state);
    if (!sensorState) return;
    state.sensorState = sensorState;
    state.sensorStatus = { ...status, sensor_state: sensorState };
  }

  function renderAll() {
    renderConnectionStatus();
    renderMetrics();
    renderLatestValues();
    renderRawFrames();
    renderCharts();
    renderLastUpdate();
  }

  function renderMetrics() {
    const rate = metricValue([
      "packet_rate_hz",
      "estimated_packet_rate_hz",
      "rate_hz",
      "packets_per_second",
    ], 0);
    const total = metricValue([
      "packets_received",
      "packet_count",
      "packets_total",
    ], finiteNumber(state.latestRecord.packet_index) ?? 0);
    const anomalies = metricValue([
      "parse_errors",
      "packets_invalid",
      "checksum_errors",
      "malformed_packets",
      "invalid_records",
    ], state.observedInvalid);
    const acquisitionDropped = metricValue([
      "dropped_packets",
      "packets_dropped",
      "dropped_notifications",
      "discarded_packets",
      "discarded",
    ], 0);
    const subscriberDropped = metricValue(["subscriber_dropped"], 0);

    dom.rateValue.textContent = formatNumber(rate, 1);
    dom.totalValue.textContent = formatInteger(total);
    dom.anomalyValue.textContent = formatInteger(anomalies);
    dom.droppedValue.textContent = formatInteger(acquisitionDropped + subscriberDropped + state.clientDropped);

    const sourceType = state.latestRecord.source_type || state.metrics.source_type;
    const sourceId = state.latestRecord.source_id || state.metrics.source_id;
    dom.sourceValue.textContent = sourceType ? prettySource(sourceType) : "等待数据";
    dom.sourceDetail.textContent = sourceId ? String(sourceId) : "尚未收到数据包";

    const parser = state.latestRecord.parser || state.metrics.parser;
    dom.parserValue.textContent = parser ? prettyParser(parser) : "—";
  }

  function renderLatestValues() {
    for (const field of ALL_FIELDS) {
      const value = finiteNumber(state.latestValues[field]);
      valueElements[field].textContent = value === null ? "—" : formatSensorValue(value);
    }
  }

  function renderCharts() {
    for (const chart of charts) chart.render(state.samples);
  }

  function renderRawFrames() {
    dom.rawCount.textContent = String(state.rawFrames.length);
    if (!state.rawFrames.length) {
      dom.rawFrames.replaceChildren(createEmptyState());
      return;
    }

    const fragment = document.createDocumentFragment();
    state.rawFrames.slice(0, RAW_LIMIT).forEach((frame) => {
      const item = document.createElement("li");
      item.className = `raw-frame${isPacketBad(frame.packet_ok) ? " is-bad" : ""}`;

      const meta = document.createElement("div");
      meta.className = "raw-meta";
      const time = document.createElement("span");
      time.textContent = formatClock(frame.pc_time_iso);
      const index = document.createElement("span");
      index.textContent = frame.packet_index === undefined || frame.packet_index === null
        ? "#—"
        : `#${frame.packet_index}`;
      const parser = document.createElement("span");
      parser.className = "parser-pill";
      parser.textContent = frame.parser ? prettyParser(frame.parser) : "raw";
      meta.append(time, index, parser);

      const code = document.createElement("code");
      code.textContent = formatRawPayload(frame);
      item.append(meta, code);
      fragment.append(item);
    });
    dom.rawFrames.replaceChildren(fragment);
  }

  function renderLastUpdate() {
    const timestamp = state.latestRecord.pc_time_iso;
    if (timestamp) {
      dom.lastUpdateValue.textContent = `最后更新 ${formatClock(timestamp)}`;
    } else if (state.samples.length) {
      dom.lastUpdateValue.textContent = "已收到实时数据";
    } else {
      dom.lastUpdateValue.textContent = "暂无数据";
    }
  }

  function createEmptyState() {
    const item = document.createElement("li");
    item.className = "empty-state";
    const pulse = document.createElement("span");
    pulse.className = "empty-pulse";
    pulse.setAttribute("aria-hidden", "true");
    const title = document.createElement("strong");
    title.textContent = "等待数据流";
    const note = document.createElement("small");
    note.textContent = "连接设备后，原始帧将显示在这里";
    item.append(pulse, title, note);
    return item;
  }

  function configureCsv(csv) {
    if (!csv || typeof csv !== "object") return;
    state.csv = csv;
    const available = Boolean(csv.available);
    dom.downloadCsv.classList.toggle("is-disabled", !available);
    dom.downloadCsv.setAttribute("aria-disabled", available ? "false" : "true");
    dom.downloadCsv.href = csv.url || "/api/csv";
    dom.downloadCsv.title = available
      ? `下载 ${csv.filename || "CSV"}`
      : (csv.configured ? "CSV 尚未生成" : "本次会话未配置 CSV 文件");
  }

  function setConnection(mode, text) {
    dom.connectionBadge.classList.remove("is-live", "is-waiting", "is-offline");
    dom.connectionBadge.classList.add(`is-${mode}`);
    dom.connectionText.textContent = text;
  }

  function renderConnectionStatus() {
    let mode;
    let text;
    if (state.websocketState !== "connected") {
      mode = state.websocketState === "connecting" ? "waiting" : "offline";
      const webState = state.websocketState === "connecting"
        ? "网页连接中"
        : `网页已断开${state.websocketDetail ? `（${state.websocketDetail}）` : ""}`;
      text = `${webState} · ${sensorStateLabel(state.sensorState)}`;
    } else {
      const sensorDisplay = {
        connecting: ["waiting", "网页在线 · 正在连接设备"],
        connected: ["live", "网页在线 · 设备已连接"],
        reconnecting: ["waiting", "网页在线 · 设备重连中"],
        disconnected: ["offline", "网页在线 · 设备未连接"],
        unknown: ["waiting", "网页在线 · 等待设备状态"],
      };
      [mode, text] = sensorDisplay[state.sensorState] || sensorDisplay.unknown;
    }
    setConnection(mode, text);

    const sensorMessage = state.sensorStatus.message || state.sensorStatus.error;
    const parts = [
      `网页通道：${state.websocketState === "connected" ? "已连接" : "未连接"}`,
      `传感器：${sensorStateLabel(state.sensorState)}`,
    ];
    if (sensorMessage) parts.push(String(sensorMessage));
    dom.connectionBadge.title = parts.join("；");
  }

  function normalizeSensorState(value) {
    const normalized = String(value || "").trim().toLowerCase();
    return ["connecting", "connected", "reconnecting", "disconnected"].includes(normalized)
      ? normalized
      : null;
  }

  function sensorStateLabel(sensorState) {
    const labels = {
      connecting: "设备连接中",
      connected: "设备已连接",
      reconnecting: "设备重连中",
      disconnected: "设备未连接",
      unknown: "设备状态未知",
    };
    return labels[sensorState] || labels.unknown;
  }

  function metricValue(keys, fallback) {
    for (const key of keys) {
      const value = finiteNumber(state.metrics[key]);
      if (value !== null) return value;
    }
    return finiteNumber(fallback) ?? 0;
  }

  function finiteNumber(value) {
    if (value === null || value === undefined || value === "" || typeof value === "boolean") {
      return null;
    }
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  }

  function recordTime(record) {
    const elapsed = finiteNumber(record.elapsed_s);
    if (elapsed !== null) return elapsed;
    if (record.pc_time_iso) {
      const epochMs = Date.parse(record.pc_time_iso);
      if (Number.isFinite(epochMs)) return epochMs / 1000;
    }
    return (performance.timeOrigin + performance.now()) / 1000;
  }

  function hasRawPayload(record) {
    return !(
      (record.raw_text === null || record.raw_text === undefined || record.raw_text === "") &&
      (record.raw_hex === null || record.raw_hex === undefined || record.raw_hex === "")
    );
  }

  function isPacketBad(value) {
    return value === false || value === 0 || String(value).toLowerCase() === "false";
  }

  function prettySource(value) {
    const source = String(value).toLowerCase();
    const names = {
      serial: "Serial",
      ble: "BLE",
      bluetooth_spp: "Bluetooth SPP",
      raw: "Raw",
      raw_file: "Raw File",
    };
    return names[source] || String(value);
  }

  function prettyParser(value) {
    const parser = String(value).toLowerCase();
    if (parser === "witmotion") return "WitMotion";
    if (parser === "ascii") return "ASCII";
    if (parser === "raw") return "Raw";
    return String(value);
  }

  function formatRawPayload(frame) {
    const rawText = frame.raw_text === null || frame.raw_text === undefined
      ? ""
      : String(frame.raw_text).trim();
    if (rawText) return rawText.replace(/\s+/g, " ");
    const rawHex = frame.raw_hex === null || frame.raw_hex === undefined
      ? ""
      : String(frame.raw_hex).trim();
    if (/^[0-9a-f]+$/i.test(rawHex) && rawHex.length > 2) {
      return rawHex.match(/.{1,2}/g)?.join(" ") || rawHex;
    }
    return rawHex || "(空帧)";
  }

  function formatSensorValue(value) {
    const absolute = Math.abs(value);
    if (absolute >= 1000) return value.toFixed(0);
    if (absolute >= 100) return value.toFixed(1);
    return value.toFixed(2);
  }

  function formatNumber(value, digits) {
    const number = finiteNumber(value);
    return number === null ? "0" : number.toFixed(digits);
  }

  function formatInteger(value) {
    const number = finiteNumber(value);
    if (number === null) return "0";
    return Math.max(0, Math.round(number)).toLocaleString("zh-CN");
  }

  function formatAxis(value, range) {
    if (Math.abs(range) < 0.1) return value.toFixed(3);
    if (Math.abs(range) < 10) return value.toFixed(2);
    if (Math.abs(range) < 100) return value.toFixed(1);
    return value.toFixed(0);
  }

  function formatSpan(seconds) {
    if (seconds < 1) return `${seconds.toFixed(2)} s`;
    if (seconds < 60) return `${seconds.toFixed(1)} s`;
    return `${(seconds / 60).toFixed(1)} min`;
  }

  function formatClock(value) {
    if (!value) return "--:--:--";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value).slice(0, 12);
    const pad = (number, width = 2) => String(number).padStart(width, "0");
    return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
  }

  async function loadInitialSnapshot() {
    try {
      const response = await fetch("/api/snapshot", { cache: "no-store" });
      if (!response.ok) return;
      handleMessage(await response.json());
    } catch (_error) {
      // WebSocket reconnection remains the primary recovery path.
    }
  }

  async function refreshCsvStatus() {
    if (state.csv?.available) return;
    try {
      const response = await fetch("/api/status", { cache: "no-store" });
      if (!response.ok) return;
      const status = await response.json();
      if (status.csv) configureCsv(status.csv);
    } catch (_error) {
      // The status will be refreshed by the next heartbeat or retry.
    }
  }

  dom.downloadCsv.addEventListener("click", (event) => {
    if (dom.downloadCsv.getAttribute("aria-disabled") === "true") {
      event.preventDefault();
    }
  });

  window.addEventListener("online", () => {
    if (state.reconnectTimer) {
      window.clearTimeout(state.reconnectTimer);
      state.reconnectTimer = null;
    }
    connect();
  });

  if ("ResizeObserver" in window) {
    const resizeObserver = new ResizeObserver(() => window.requestAnimationFrame(renderCharts));
    charts.forEach((chart) => resizeObserver.observe(chart.canvas));
  } else {
    window.addEventListener("resize", () => window.requestAnimationFrame(renderCharts));
  }

  window.setInterval(flushPending, REFRESH_MS);
  window.setInterval(refreshCsvStatus, 5000);
  renderAll();
  loadInitialSnapshot();
  connect();
})();
