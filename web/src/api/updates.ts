import type { Versions } from './market'

export interface Task {
  id: number
  state: string
  can_retry: boolean
  can_resume: boolean
  params: { kind: string; sid?: string | null; limit?: number } | null
  parent_task_id: number | null
  trigger_source: 'manual' | 'scheduled' | 'retry' | null
  targets: string[] | null
  completed: string[]
  snapshot_link_status?: 'legacy_unknown' | 'recorded'
  kind?: string
  label?: string
  actor?: string
  source?: string
  impact_scope?: string
  started?: string | null
  finished?: string | null
  progress_step?: string
  error_detail?: string
  message?: string
  result_summary?: string
}

interface Snapshot {
  id: number
  month: string
  state: string
  note: string
}

export interface TaskDetail {
  task: Task
  retry_count: number
  supported_actions: ('retry' | 'resume' | 'stop')[]
  retry_attempts_logged: number
  retry_logs: unknown[]
  related_spec_pages: { id: number; sid: string; name: string; status: string; n: number }[]
  related_snapshots: (Snapshot & { row_count: number; origin?: string })[]
}

export interface SystemStatus {
  api_health: string
  active_data_version: string
  sqlite_version: string
  sqlite_connected: boolean
  db_file_size_bytes: number
  schema_version: string | null
  disk_free_bytes: number | null
  scheduler: { enabled: boolean }
  backup_count: number
  latest_backup: string | null
  recent_errors: Task[]
}

export interface UpdateSummary {
  busy: boolean
  source: string
  policy: string
  next_capture: string | null
  runs: Task[]
  snapshots: (Snapshot & {
    rows: number
    complete: boolean
    error?: string | null
    created: string
    observed_at?: string | null
    task_id?: number | null
    origin?: string
  })[]
  versions: Versions
  offline: {
    directory?: string
    file_count?: number
    files?: string[]
    error?: string
    feed?: {
      directory: string
      file_count: number
      files: string[]
      state: 'ready' | 'missing' | 'error'
      message?: string
    }
  }
  config: {
    schedule_version: number
    update_mode: 'auto' | 'offline' | 'online'
    enabled: boolean
    hours: number
    next_run_iso: string | null
    last_task_state: string | null
  }
  gate: { reason?: string }
  gate_reason: string
  october: { month: string | null; pass: boolean; rows: number; pages: number } | null
  may: { month: string | null; model_exact: number | null; reconciled_match: number | null } | null
  parameters: {
    catalog: number
    checked: number
    issues: number
    sweep_count: number
    errors: { sid: string; name: string; checked: string; problem: string }[]
  }
  autohome: { approved_specs: number; flagged_pages: number; clean_rows: number; clean_cols: number }
}

export interface CatalogEntry {
  sid: string
  name: string
  brand: string
  maker: string
  price: string
}

export interface SpecPage {
  id: number
  sid: string
  name: string
  status: string
  ts: string
  total: number
  added: number
  matched: number
  issue: number
}

export interface SpecDetail extends SpecPage {
  note: string
  sha256: string
  items: {
    spec_id: string
    fields: Record<string, string | null>
    result: { status: string; equal?: number; diff?: number; fields?: string[][] }
  }[]
}

export interface HistorySummary {
  bundled: boolean
  resume: boolean
  resume_task_id: number | null
  files: string[]
  data: {
    series: number
    touched: number
    directory_ids: number
    configs: number
    teacher: number
    verified: number
    computed: string
    coverage: Record<string, number>
    clean?: { rows: number; columns: number; sha256: string; metrics?: { cells: number } }
  }
}
