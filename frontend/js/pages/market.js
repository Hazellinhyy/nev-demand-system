import { $, esc, fmt, renderStatusBadge } from "../components/dom.js";
import { drawLine } from "../components/chart.js";
import { request } from "../api/client.js";
import { renderOverviewKpis } from "./dashboard.js";

let cachedTopItems = [];
let marketInitialized = false;

export function renderTopTable() {
  if (!$("topTable")) return;
  const kw = ($("topSearchInput")?.value || "").trim().toLowerCase();
  const filtered = kw
    ? cachedTopItems.filter(
        (x) =>
          String(x.vehicle || "").toLowerCase().includes(kw) ||
          String(x.maker || "").toLowerCase().includes(kw) ||
          String(x.energy_type || "").toLowerCase().includes(kw),
      )
    : cachedTopItems;

  if (!filtered.length) {
    $("topTable").innerHTML =
      '<tr><td colspan="5" style="text-align:center;color:var(--text-muted)">未找到匹配的排行榜车型记录</td></tr>';
    return;
  }

  $("topTable").innerHTML = filtered
    .map(
      (x) => `
      <tr>
        <td>#${x.rank}</td>
        <td>${esc(x.vehicle)}</td>
        <td>${esc(x.maker)}</td>
        <td>${renderStatusBadge(x.energy_type)}</td>
        <td><b>${fmt(x.sales)}</b></td>
      </tr>
    `,
    )
    .join("");
}

export async function loadEnergyFilters() {
  const filters = await request("/api/filters");
  if ($("energyFilter")) {
    $("energyFilter").innerHTML = (filters.energy_types || [])
      .map(
        (t) =>
          `<option value="${esc(t)}" ${t === "新能源汽车" ? "selected" : ""}>${esc(t)}</option>`,
      )
      .join("");
  }
  return filters;
}

export async function refreshDashboard() {
  const energy = $("energyFilter")?.value || "新能源汽车";
  const [ov, monthly, dist, top] = await Promise.all([
    request(`/api/overview?energy_type=${encodeURIComponent(energy)}`, {
      cancelKey: "overview",
    }),
    request(`/api/monthly?energy_type=${encodeURIComponent(energy)}`, {
      cancelKey: "monthly",
    }),
    request("/api/energy-distribution", { cancelKey: "energy-dist" }),
    request(`/api/top?energy_type=${encodeURIComponent(energy)}&limit=10`, {
      cancelKey: "top",
    }),
  ]);

  renderOverviewKpis(ov);

  drawLine("monthlyChart", monthly.labels, [
    { name: `${energy}月销量`, values: monthly.values, color: "#2563EB" },
  ]);

  const energyItems = dist.items ?? (dist.labels || []).map((energy_type, i) => ({
    energy_type, sales: dist.sales[i], vehicles: dist.vehicles?.[i],
  }));
  const maxEnergy = Math.max(...energyItems.map((x) => x.sales), 1);
  if ($("energyBars")) {
    $("energyBars").innerHTML = energyItems
      .slice(0, 7)
      .map((item) => {
        const pct = ((item.sales / maxEnergy) * 100).toFixed(1);
        return `
          <div class="bar-item">
            <div class="bar-name" title="${esc(item.energy_type)}">${esc(item.energy_type)}</div>
            <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
            <div class="bar-value">${fmt(item.sales)}</div>
          </div>
        `;
      })
      .join("");
  }

  if ($("topMonthTag")) {
    $("topMonthTag").textContent = `${top.month} · ${energy}`;
  }
  cachedTopItems = (top.items || []).map((item, i) => ({ ...item, rank: i + 1 }));
  renderTopTable();
}

export async function loadVehicles() {
  const energy = $("energyFilter")?.value || "新能源汽车";
  const data = await request(
    `/api/vehicles?energy_type=${encodeURIComponent(energy)}&limit=120`,
    { cancelKey: "vehicles" },
  );
  if ($("vehicleList")) {
    $("vehicleList").innerHTML = (data.items || [])
      .map(
        (v) =>
          `<option value="${esc(v.vehicle)}">${esc(v.maker)} · 累计 ${fmt(v.total_sales)} 辆 (截至 ${esc(v.latest_month)})</option>`,
      )
      .join("");
  }
  if ($("vehicleInput") && !$("vehicleInput").value && data.items?.length) {
    $("vehicleInput").value = data.items[0].vehicle;
  }
  return data;
}

export function initMarketModule({ onEnergyFilterChange } = {}) {
  if (marketInitialized) return;
  marketInitialized = true;

  $("energyFilter")?.addEventListener("change", async () => {
    await refreshDashboard();
    if (typeof onEnergyFilterChange === "function") {
      await onEnergyFilterChange();
    }
  });

  $("topSearchInput")?.addEventListener("input", renderTopTable);
}
