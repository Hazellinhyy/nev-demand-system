import { computed, ref, shallowRef } from 'vue'
import { query } from '../api'
import { versionTitle } from '../api/terms'
import { useLoad } from '../api/view'

const blank = {
  vehicle: '',
  energy_type: '',
  username: '',
  algorithm: '',
  version: '',
  date_from: '',
  date_to: '',
  kind: '',
}
const versions = ['baseline', 'extended']
const pageSize = 12
export type ReportFilters = typeof blank

export function useReportList<Item>(path: string) {
  const {
    data: index,
    load,
    loading,
    error,
  } = useLoad<{
    items: Item[]
    total: number
    page: number
    page_size: number
  }>()
  const filters = ref({ ...blank })
  const applied = shallowRef({ ...blank })
  const appliedCount = computed(() => Object.values(applied.value).filter(Boolean).length)
  const changed = computed(() =>
    (Object.keys(blank) as (keyof ReportFilters)[]).some(
      (key) => filters.value[key] !== applied.value[key],
    ),
  )
  const requested = ref(1)
  const page = computed(() => index.value?.page ?? requested.value)
  const pages = computed(() => Math.max(1, Math.ceil((index.value?.total || 0) / pageSize)))

  // 翻页、重试、发布及重跑后的刷新都只使用上次提交的条件。
  function loadPage(n = page.value) {
    requested.value = n
    const current = applied.value
    return load(
      path +
        query({
          ...current,
          version: versions.find((key) => versionTitle(key) === current.version) || current.version,
          compact: true,
          page_size: pageSize,
          page: n,
        }),
    )
  }
  function search() {
    applied.value = { ...filters.value }
    return loadPage(1)
  }
  function resetFilters() {
    filters.value = { ...blank }
    return search()
  }
  return {
    filters,
    appliedCount,
    versions,
    changed,
    index,
    page,
    pages,
    loading,
    error,
    loadPage,
    search,
    resetFilters,
  }
}
