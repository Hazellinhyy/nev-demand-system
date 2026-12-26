interface Asset {
  source_type: string
  size_bytes: number | null
  status: string
  row_count: number | null
  version: string
  sha256: string
  usage_scope: string
}

interface Dataset extends Asset {
  id: number
  original_name: string
  uploaded_at: string
  uploader: string
  username?: string
}

interface SystemAsset extends Asset {
  asset_key: string
  name: string
  time_range: string
  updated_at: string | null
  unit: string
}

export interface DatasetList {
  note: string
  items: Dataset[]
  system_assets: SystemAsset[]
}

export interface DatasetDetail extends Dataset {
  verified: boolean
  time_range: string
  encoding: string
  columns: string[]
  reviewed_by: string | null
  reviewed_at: string | null
  quality_report: {
    column_count: number
    sample_rows_checked: number
    non_null_rate: number | null
    missing_cells: number | null
    duplicate_rows: number | null
    matched_standard_fields: string[]
    missing_standard_fields: string[]
    switch_approval_status: string
  }
}

export interface DatasetDeletion {
  deleted: number
  cleanup_pending: boolean
}
