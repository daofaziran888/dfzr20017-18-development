/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

export type VerificationMaterial = {
  material_id: string
  kind: string
  record_no: string
  source_id: number
  status: string
  object: string
  title: string
  evidence: string
  supports_item: string | null
  record_digest: string
}

export type VerificationItem = {
  item_key: string
  evidence: string
  supporting_surveys: string[]
  supporting_restorations: string[]
  supporting_material_count: number
}

export type VerificationPayload = {
  schema_version: number
  report_year: string
  note: string
  annual_report: {
    id: number
    record_no: string
    report_year: string
    status: string
    完成事项: string
    record_digest: string
  }
  claims: string[]
  completed_items: VerificationItem[]
  materials: VerificationMaterial[]
  pending_surveys: string[]
  started_restorations: string[]
  counts: {
    material_count: number
    completed_count: number
    pending_count: number
  }
  generated_at: string
}

export type VerificationPackage = {
  package_no: string
  report_year: string
  annual_report_id: number | null
  annual_report_no: string | null
  status: string
  digest: string
  material_count: number
  completed_count: number
  pending_count: number
  evidence_verified: boolean
  created_at: string
  download_count: number
  last_download_at: string | null
  consumed_by: string | null
  consumed_at: string | null
  invalidation_note: string | null
  payload?: VerificationPayload
  payload_digest?: string
  digest_matches?: boolean
  consumed_material_ids?: string[]
  note?: string | null
}
