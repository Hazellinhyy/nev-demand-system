const editions: Record<string, string> = { baseline: '基准数据集', extended: '最新发布版本' }

export const versionTitle = (value: string) => editions[value] ?? '历史数据集'

export function monthLabel(value?: string | null) {
  if (!value || !/^\d{4}-(0[1-9]|1[0-2])$/.test(value)) return '暂无数据'
  const [year, month] = value.split('-')
  return year + '年' + Number(month) + '月'
}

const tasks: Record<string, string> = {
  research: '研究资料核验',
  research_fetch: '行业月报采集',
  offline: '本机离线销量更新',
  both: '销量与配置更新',
  next: '销量采集',
  verify: '销量来源核验',
  specs: '车系配置采集',
  catalog: '车系目录同步',
  sweep: '在售车系轮查',
  full: '历史数据核验',
  transfer: '在售配置入库审核',
}
export const taskTitle = (kind?: string) => tasks[kind || ''] ?? '数据更新'
