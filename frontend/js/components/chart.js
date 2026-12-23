import { $, fmt } from "./dom.js";

const chartCache = new Map();

export function drawLine(canvasId, labels, seriesList, options = {}) {
  const { cache = true, containerId = null } = options;
  if (cache) {
    chartCache.set(canvasId, { labels, series: seriesList, containerId });
  }

  const canvas = $(canvasId);
  if (!canvas) return;
  if (containerId && $(containerId)?.classList.contains("hidden")) return;

  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  canvas.width = rect.width * dpr;
  canvas.height = rect.height * dpr;
  ctx.scale(dpr, dpr);

  const w = rect.width;
  const h = rect.height;
  const pad = { l: 64, r: 24, t: 28, b: 36 };
  ctx.clearRect(0, 0, w, h);

  const values = seriesList
    .flatMap((s) => s.values)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v));
  if (!values.length || !labels.length) {
    ctx.fillStyle = "#64748B";
    ctx.font = "13px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("暂无可绘制的序列数据", w / 2, h / 2);
    return;
  }
  const minV = 0;
  const maxV = Math.max(...values) * 1.12 || 1;
  const plotW = Math.max(10, w - pad.l - pad.r);
  const plotH = Math.max(10, h - pad.t - pad.b);

  ctx.strokeStyle = "#E2E8F0";
  ctx.fillStyle = "#64748B";
  ctx.font = "11px sans-serif";
  ctx.lineWidth = 1;

  for (let i = 0; i <= 4; i++) {
    const y = pad.t + (plotH * i) / 4;
    const val = Math.round(maxV - ((maxV - minV) * i) / 4);
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(w - pad.r, y);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.fillText(fmt(val), pad.l - 8, y + 4);
  }

  const step = Math.max(1, Math.floor(labels.length / 7));
  ctx.textAlign = "center";
  labels.forEach((lab, i) => {
    if (i % step !== 0 && i !== labels.length - 1) return;
    const x = pad.l + (plotW * i) / Math.max(1, labels.length - 1);
    ctx.fillText(lab, x, h - 10);
  });

  seriesList.forEach((s) => {
    ctx.strokeStyle = s.color;
    ctx.lineWidth = s.width || 2.3;
    ctx.setLineDash(s.dash || []);
    ctx.beginPath();
    let started = false;
    s.values.forEach((v, i) => {
      if (v === null || v === undefined) return;
      const x = pad.l + (plotW * i) / Math.max(1, labels.length - 1);
      const y = pad.t + plotH - ((v - minV) / (maxV - minV)) * plotH;
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    });
    ctx.stroke();
    ctx.setLineDash([]);
  });

  let lx = pad.l;
  ctx.textAlign = "left";
  ctx.font = "600 11px sans-serif";
  seriesList.forEach((s) => {
    ctx.fillStyle = s.color;
    ctx.fillRect(lx, 7, 14, 4);
    ctx.fillStyle = "#334155";
    ctx.fillText(s.name, lx + 20, 13);
    lx += ctx.measureText(s.name).width + 44;
  });
}

export function redrawCachedCharts() {
  chartCache.forEach((item, canvasId) => {
    drawLine(canvasId, item.labels, item.series, {
      cache: false,
      containerId: item.containerId,
    });
  });
}
