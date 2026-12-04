import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  EntryRow,
  OverviewResult,
  PageResult,
  VerificationPackage,
} from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ---- 年度保护核验包 ----

export async function listVerificationPackages(
  reportYear?: string,
): Promise<VerificationPackage[]> {
  const query = reportYear ? `?report_year=${encodeURIComponent(reportYear)}` : ''
  const response = await request(`/api/verification-packages${query}`)
  if (!response.ok) throw new Error('核验包列表读取失败')
  return await response.json()
}

export async function getVerificationPackage(
  packageNo: string,
): Promise<VerificationPackage> {
  const response = await request(`/api/verification-packages/${encodeURIComponent(packageNo)}`)
  if (!response.ok) throw new Error('核验包详情读取失败')
  return await response.json()
}

export async function createVerificationPackage(
  reportYear: string,
  annualReportId: number | null,
  idempotencyKey: string,
): Promise<{ ok: boolean; message: string; package: VerificationPackage }> {
  const response = await request('/api/verification-packages', {
    method: 'POST',
    body: JSON.stringify({
      report_year: reportYear,
      annual_report_id: annualReportId,
      idempotency_key: idempotencyKey,
    }),
  })
  const data = await response.json()
  if (!response.ok) throw new Error(data.detail ?? '核验包生成失败')
  return data
}

export async function verifyVerificationPackage(
  packageNo: string,
  reviewer: string,
): Promise<{ ok: boolean; message: string; package: VerificationPackage }> {
  const response = await request(`/api/verification-packages/${encodeURIComponent(packageNo)}/verify`, {
    method: 'POST',
    body: JSON.stringify({ reviewer }),
  })
  const data = await response.json()
  if (!response.ok) throw new Error(data.detail ?? '核验包材料核验失败')
  return data
}

export async function downloadVerificationPackage(
  packageNo: string,
): Promise<void> {
  const response = await request(`/api/verification-packages/${encodeURIComponent(packageNo)}/export`)
  if (!response.ok) throw new Error('核验包导出失败')
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${packageNo}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  // 下载中断后重试仍读取同一份冻结快照；不在此处改动材料。
  URL.revokeObjectURL(url)
}
