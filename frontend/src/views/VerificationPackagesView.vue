<template>
  <section class="page" data-module="verification_packages">
    <header class="page-head">
      <div>
        <h2>年度保护核验包</h2>
        <p class="page-desc">
          按报告年度把年报、待核调查和已启动修复冻结成一份送评材料，专家办结意见前必须核验并消费该材料。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create-package" type="button" @click="openCreate">
          生成核验包
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">核验包总数</span>
        <strong class="stat-value">{{ packages.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">可证明已完成事项</span>
        <strong class="stat-value">{{ sum('completed_count') }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">仅待核事项</span>
        <strong class="stat-value">{{ sum('pending_count') }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已核验材料包</span>
        <strong class="stat-value">{{ packages.filter((item) => item.evidence_verified).length }}</strong>
      </article>
    </div>

    <form class="filter-bar" @submit.prevent="reload">
      <label class="filter-item">
        <span>报告年度</span>
        <input v-model="yearFilter" data-testid="filter-report-year" placeholder="如 2026" />
      </label>
      <button class="btn" data-testid="query-packages" type="submit">查询</button>
      <button class="btn ghost" type="button" @click="yearFilter = ''; reload()">重置条件</button>
    </form>

    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>核验包编号</th>
            <th>报告年度</th>
            <th>年报编号</th>
            <th>材料数</th>
            <th>已完成 / 待核</th>
            <th>状态</th>
            <th>材料核验</th>
            <th>下载次数</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="pkg in packages" :key="pkg.package_no" :data-testid="`package-${pkg.package_no}`">
            <td>{{ pkg.package_no }}</td>
            <td>{{ pkg.report_year }}</td>
            <td>{{ pkg.annual_report_no ?? '—' }}</td>
            <td>{{ pkg.material_count }}</td>
            <td>{{ pkg.completed_count }} / {{ pkg.pending_count }}</td>
            <td :data-status="pkg.status">{{ pkg.status }}</td>
            <td>{{ pkg.evidence_verified ? '已核验' : '未核验' }}</td>
            <td>{{ pkg.download_count }}</td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`detail-${pkg.package_no}`" @click="openDetail(pkg)">
                查看材料
              </button>
              <button class="link" type="button" :data-testid="`download-${pkg.package_no}`" @click="download(pkg)">
                下载核验包
              </button>
              <button
                v-if="!pkg.evidence_verified && pkg.status !== '已失效' && pkg.status !== '已消费'"
                class="link"
                type="button"
                :data-testid="`verify-${pkg.package_no}`"
                @click="verify(pkg)"
              >
                核验材料
              </button>
            </td>
          </tr>
          <tr v-if="!packages.length">
            <td colspan="9" class="empty-state">暂无核验包，先按报告年度生成一份</td>
          </tr>
        </tbody>
      </table>
    </div>

    <p v-if="message" class="page-foot-note" data-testid="package-message">{{ message }}</p>
    <p v-if="invalidation" class="error-text" data-testid="package-invalidation">{{ invalidation }}</p>
    <footer class="page-foot">
      <span>共 {{ packages.length }} 份核验包</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-package-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>生成年度保护核验包</h3>
        <label class="create-field">
          <span>报告年度</span>
          <input v-model="createYear" data-testid="create-report-year" required placeholder="如 2026" />
        </label>
        <label class="create-field">
          <span>指定年报编号（可选）</span>
          <input v-model="createReportId" data-testid="create-annual-report-id" placeholder="留空自动选择该年度最新已确认年报" />
        </label>
        <label class="create-field">
          <span>幂等键（同一键重试返回同一份冻结材料）</span>
          <input v-model="createKey" data-testid="create-idempotency-key" :placeholder="idempotencyPlaceholder" />
        </label>
        <p class="page-desc">
          核验包生成后材料即冻结。若材料在下载或评审期间发生更正，原包会被标记失效并给出说明，
          不会被新数据替换成半份材料。
        </p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create-package" type="submit" :disabled="creating">
            {{ creating ? '生成中…' : '确认生成' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="detail" class="modal-backdrop" data-testid="package-detail">
      <div class="modal package-detail">
        <header class="page-head">
          <div>
            <h3>{{ detail.package_no }}</h3>
            <p class="page-desc">
              报告年度 {{ detail.report_year }} · 年报 {{ detail.annual_report_no ?? '—' }} ·
              状态 {{ detail.status }} · 材料核验 {{ detail.evidence_verified ? '已通过' : '未通过' }}
            </p>
          </div>
          <button class="btn" type="button" @click="detail = null">关闭</button>
        </header>

        <p v-if="detail.invalidation_note" class="error-text" data-testid="detail-invalidation">
          {{ detail.invalidation_note }}
        </p>

        <h4>完成与待核事项</h4>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>事项</th><th>证明状态</th><th>支撑调查编号</th><th>支撑修复记录号</th></tr>
            </thead>
            <tbody>
              <tr v-for="item in detailItems" :key="item.item_key">
                <td>{{ item.item_key }}</td>
                <td :data-evidence="item.evidence">{{ item.evidence }}</td>
                <td>{{ item.supporting_surveys.join('、') || '—' }}</td>
                <td>{{ item.supporting_restorations.join('、') || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <h4>随包材料（{{ detailMaterials.length }} 份）</h4>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>材料编号</th><th>类型</th><th>证明状态</th><th>对象</th><th>记录状态</th><th>支撑事项</th></tr>
            </thead>
            <tbody>
              <tr v-for="material in detailMaterials" :key="material.material_id">
                <td>{{ material.record_no }}</td>
                <td>{{ kindLabel(material.kind) }}</td>
                <td :data-evidence="material.evidence">{{ material.evidence }}</td>
                <td>{{ material.object || '—' }}</td>
                <td>{{ material.status }}</td>
                <td>{{ material.supports_item || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createVerificationPackage,
  downloadVerificationPackage,
  getVerificationPackage,
  listVerificationPackages,
  verifyVerificationPackage,
} from '@/api/backend-service'
import type { VerificationPackage } from '@/data/types'

const packages = ref<VerificationPackage[]>([])
const detail = ref<VerificationPackage | null>(null)
const errorMessage = ref('')
const message = ref('')
const invalidation = ref('')
const yearFilter = ref('')
const showCreate = ref(false)
const creating = ref(false)
const createYear = ref('')
const createReportId = ref('')
const createKey = ref('')
// 页面会话内保持同一个默认幂等键：重复点击「确认生成」拿到同一份冻结材料。
const idempotencyPlaceholder = `session-${Date.now()}`

const detailItems = computed(() => detail.value?.payload?.completed_items ?? [])
const detailMaterials = computed(() => detail.value?.payload?.materials ?? [])

function sum(field: 'completed_count' | 'pending_count') {
  return packages.value.reduce((total, item) => total + (item[field] ?? 0), 0)
}

function kindLabel(kind: string) {
  return { annual_report: '年报档案', survey: '调查报告', restoration: '修复记录' }[kind] ?? kind
}

function resetMessages() {
  errorMessage.value = ''
  message.value = ''
  invalidation.value = ''
}

async function reload() {
  resetMessages()
  try {
    packages.value = await listVerificationPackages(yearFilter.value.trim() || undefined)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '核验包读取失败'
  }
}

function openCreate() {
  createYear.value = yearFilter.value.trim()
  createReportId.value = ''
  createKey.value = ''
  resetMessages()
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  resetMessages()
  try {
    const reportId = createReportId.value.trim()
    const result = await createVerificationPackage(
      createYear.value.trim(),
      reportId ? Number(reportId) : null,
      createKey.value.trim() || idempotencyPlaceholder,
    )
    showCreate.value = false
    message.value = result.message
    if (result.package.status === '已失效') invalidation.value = result.package.invalidation_note ?? ''
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '核验包生成失败'
  } finally {
    creating.value = false
  }
}

async function openDetail(pkg: VerificationPackage) {
  resetMessages()
  try {
    detail.value = await getVerificationPackage(pkg.package_no)
    if (detail.value.invalidation_note) invalidation.value = detail.value.invalidation_note
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '核验包详情读取失败'
  }
}

async function download(pkg: VerificationPackage) {
  resetMessages()
  try {
    await downloadVerificationPackage(pkg.package_no)
    message.value = '已下载同一份冻结材料；若下载中断可重试，不会被替换成半份新材料。'
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '核验包下载失败'
  }
}

async function verify(pkg: VerificationPackage) {
  resetMessages()
  try {
    const result = await verifyVerificationPackage(pkg.package_no, '材料核验员')
    message.value = result.message
    if (result.package.status === '已失效') invalidation.value = result.package.invalidation_note ?? ''
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '核验包材料核验失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.package-detail h4 {
  margin: 16px 0 8px;
}
.page-foot-note {
  margin: 8px 0 0;
  font-size: 13px;
  color: #344e40;
}
</style>
