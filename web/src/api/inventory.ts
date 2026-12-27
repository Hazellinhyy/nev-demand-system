import { api, download, query } from '.'

export const invalidQuantity = (value: string) => !/^\d+$/.test(value) || Number(value) > 100000000

// Excel 的纯文本剪贴板以制表符分列。保留每行末尾的空需求格，整批校验后再交给表单。
export function parseMonthlyPlan(text: string, months: string[]) {
  const lines = text.replace(/\r\n?/g, '\n').split('\n')
  if (lines.at(-1) === '') lines.pop()
  const header =
    lines[0]
      ?.split('\t')
      .map((v) => v.trim())
      .join('\t') === '月份\t确定到货\t门店需求'
  if (header) lines.shift()
  if (lines.length !== months.length)
    throw new Error(`应有 ${months.length} 行数据，逐月覆盖 ${months[0]} 至 ${months.at(-1)}。`)
  const seen = new Set<string>()
  return lines.map((line, index) => {
    const cells = line.split('\t').map((v) => v.trim())
    const [month, incoming, demand] = cells
    const prefix = `第 ${index + (header ? 2 : 1)} 行`
    if (cells.length !== 3) throw new Error(prefix + '须包含三列，空需求也需保留第三列。')
    if (!months.includes(month)) throw new Error(prefix + '月份不在试算区间，请使用 YYYY-MM。')
    if (seen.has(month)) throw new Error(prefix + '月份重复，请每月只填一行。')
    if (invalidQuantity(incoming) || (demand && invalidQuantity(demand)))
      throw new Error(prefix + '数量须为 0 至 1 亿的整数，不接受公式。仅门店需求可留空。')
    seen.add(month)
    return { month, incoming, demand }
  })
}

export interface InventoryInput {
  expected_digest: string
  opening_month: string
  opening_stock: number
  target_stock: number
  lead_months: number
  share_percent: number | null
  months: { month: string; incoming: number; demand: number | null }[]
}

interface InventoryResult {
  run_id: number
  plan_digest: string
  market_cutoff: string
  current_month: string
  version_changed: boolean
  total_demand: number
  total_shortage: number
  total_additional: number
  total_unmet: number
  rows: {
    month: string
    market_sales: number
    demand: number
    manual: boolean
    incoming: number
    shortage: number
    opening: number
    additional: number
    order_month: string | null
    unmet: number
    closing: number
  }[]
}

const endpoint = (runId: number) => `/api/forecast-runs/${runId}/inventory-plan`

export async function calculateInventory(runId: number, input: InventoryInput, signal: AbortSignal) {
  const result = await api<InventoryResult>(endpoint(runId), {
    method: 'POST',
    body: JSON.stringify(input),
    signal,
  })
  if (
    result.run_id !== runId ||
    !/^[a-f0-9]{64}$/.test(result.plan_digest) ||
    result.rows?.length !== input.months.length ||
    result.rows.some((row, index) => row.month !== input.months[index].month)
  )
    throw new Error('试算结果与请求的报告或月份不一致，请重新试算。')
  return { input, result }
}

export function exportInventory(
  { input, result }: { input: InventoryInput; result: InventoryResult },
  signal: AbortSignal,
) {
  return download(
    endpoint(result.run_id) + query({ format: 'xlsx', plan_digest: result.plan_digest }),
    `nev_inventory_${result.run_id}.xlsx`,
    signal,
    input,
  )
}
