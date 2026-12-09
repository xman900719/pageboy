<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { describeError, type ApiClient, type ComparisonWorkspace, type ComparisonReview, type P3PendingObservation, type SchoolSubject } from '../../api'
import { formatTimingRelation, formatTrainingStatus } from '../../effectObservationState'
import { getKnowledgeLabel, getSubjectLabel } from '../../config/knowledge'
import { SCORING_LABELS, formatBeijingDateTime } from '../../copy'

const props = defineProps<{
  client: ApiClient
  subject: SchoolSubject
  initialPairKey?: string | null
}>()

const data = ref<ComparisonWorkspace | null>(null)
const error = ref('')
const busy = ref(false)
const previous = ref('')
const later = ref('')
const reason = ref('')
const prior = ref<string>()
const goalId = ref<string | null>(null)

interface SubjectDraft {
  previous: string
  later: string
  prior?: string
  goalId: string | null
  reason: string
  basis: Record<string, string>
  confirmed: Record<string, boolean>
}

const subjectDrafts = ref<Partial<Record<SchoolSubject, SubjectDraft>>>({})

const dimensions: Record<string, string> = {
  subject: '学科',
  knowledge: '知识点',
  question_type: '题型',
  subquestion_and_skill: '小问及能力要求',
  scoring_rule: '评分规则',
  max_points: '满分',
  difficulty: '难度依据',
  exam_conditions: '开闭卷条件',
  paper_source: '试卷来源',
}
const VERDICT_LABELS: Record<string, string> = {
  comparable: '确认可比',
  cannot_compare: '不可比／已撤销',
  evidence_insufficient: '证据不足',
}
const basis = ref<Record<string, string>>(Object.fromEntries(Object.keys(dimensions).map(k => [k, ''])))
const confirmed = ref<Record<string, boolean>>({})

const dimensionGroups: { title: string; keys: (keyof typeof dimensions)[] }[] = [
  { title: '第一组 · 考察范围与题型', keys: ['subject', 'knowledge', 'question_type'] },
  { title: '第二组 · 能力要求与评分', keys: ['subquestion_and_skill', 'scoring_rule', 'max_points'] },
  { title: '第三组 · 难度与考试条件', keys: ['difficulty', 'exam_conditions', 'paper_source'] },
]

const filteredItems = computed(() => {
  const list = data.value?.items ?? []
  return list.filter(item => item.subject === props.subject || item.resolved_subject === props.subject)
})

const filteredItemIds = computed(() => new Set(filteredItems.value.map(item => item.item_id)))

const previousItem = computed(() =>
  filteredItems.value.find(i => i.item_id === previous.value) ?? null,
)
const laterItem = computed(() =>
  filteredItems.value.find(i => i.item_id === later.value) ?? null,
)

const confirmedCount = computed(() =>
  Object.keys(dimensions).filter(k => confirmed.value[k] && (basis.value[k] ?? '').trim().length > 0).length,
)

const filteredPending = computed(() => {
  const list = data.value?.pending_observations ?? []
  return list.filter(item => item.subject === props.subject)
})

const filteredRecords = computed(() => {
  const list = data.value?.records ?? []
  const ids = filteredItemIds.value
  return list.filter(row => ids.has(row.previous_item_id) || ids.has(row.later_item_id))
})

function formatVerdict(v: string): string {
  return VERDICT_LABELS[v] ?? '历史审核结论'
}

function formatScoringOrigin(origin: string): string {
  return SCORING_LABELS[origin] ?? '人工核对记录'
}

function applyPairKeyIfMatch(key: string | null | undefined) {
  if (!key) return
  const match = filteredPending.value.find(
    it => `${it.previous_item_id}-${it.later_item_id}` === key,
  )
  if (match) loadPending(match)
}

function emptyBasis(): Record<string, string> {
  return Object.fromEntries(Object.keys(dimensions).map(k => [k, '']))
}

function clearWorkspaceState() {
  previous.value = ''
  later.value = ''
  prior.value = undefined
  goalId.value = null
  reason.value = ''
  basis.value = emptyBasis()
  confirmed.value = {}
}

function hasUnsavedInput(): boolean {
  return Boolean(
    previous.value ||
      later.value ||
      prior.value ||
      reason.value.trim() ||
      Object.values(basis.value).some(v => v.trim().length > 0) ||
      Object.values(confirmed.value).some(Boolean),
  )
}

async function load(applyInitialKey = true) {
  busy.value = true
  error.value = ''
  try {
    data.value = await props.client.adminComparisons()
    if (applyInitialKey) {
      applyPairKeyIfMatch(props.initialPairKey)
    }
  } catch (e) {
    error.value = describeError(e)
  } finally {
    busy.value = false
  }
}

function resetPair() {
  prior.value = undefined
  goalId.value = null
  reason.value = ''
  confirmed.value = {}
  basis.value = Object.fromEntries(Object.keys(dimensions).map(k => [k, '']))
}

function loadPending(item: P3PendingObservation) {
  previous.value = item.previous_item_id
  later.value = item.later_item_id
  prior.value = item.previous_review_id ?? undefined
  goalId.value = item.suggested_goal_id ?? null
  reason.value = ''
  basis.value = Object.fromEntries(Object.keys(dimensions).map(k => [k, '']))
  confirmed.value = {}
}

function restore(row: NonNullable<ComparisonWorkspace['records']>[number]) {
  previous.value = row.previous_item_id
  later.value = row.later_item_id
  prior.value = row.id
  goalId.value = null
  reason.value = ''
  basis.value = Object.fromEntries(Object.keys(dimensions).map(k => [k, row.basis[k]?.evidence ?? '未知']))
  confirmed.value = {}
}

async function save(verdict: ComparisonReview['verdict']) {
  if (!previousItem.value || !laterItem.value) {
    error.value = '请从当前学科选择有效的前次与后次考试条目。'
    return
  }
  const submittedSubject = props.subject
  busy.value = true
  error.value = ''
  try {
    await props.client.reviewComparison({
      previous_item_id: previous.value,
      later_item_id: later.value,
      goal_id: goalId.value,
      verdict,
      basis: Object.fromEntries(Object.keys(dimensions).map(k => [k, basis.value[k]?.trim() || (verdict === 'comparable' ? '' : '未知')])),
      confirmed_dimensions: confirmed.value,
      reason: reason.value,
      previous_review_id: prior.value,
    })
    delete subjectDrafts.value[submittedSubject]
    if (props.subject === submittedSubject) {
      prior.value = undefined
      goalId.value = null
    }
    await load(props.subject === submittedSubject)
  } catch (e) {
    error.value = describeError(e)
  } finally {
    busy.value = false
  }
}

watch(
  () => props.subject,
  (nextSubj, prevSubj) => {
    if (prevSubj && prevSubj !== nextSubj) {
      if (hasUnsavedInput()) {
        subjectDrafts.value[prevSubj] = {
          previous: previous.value,
          later: later.value,
          prior: prior.value,
          goalId: goalId.value,
          reason: reason.value,
          basis: { ...basis.value },
          confirmed: { ...confirmed.value },
        }
      } else {
        delete subjectDrafts.value[prevSubj]
      }
    }
    const restored = subjectDrafts.value[nextSubj]
    if (restored) {
      previous.value = restored.previous
      later.value = restored.later
      prior.value = restored.prior
      goalId.value = restored.goalId
      reason.value = restored.reason
      basis.value = { ...restored.basis }
      confirmed.value = { ...restored.confirmed }
    } else {
      clearWorkspaceState()
    }
    error.value = ''
    applyPairKeyIfMatch(props.initialPairKey)
  },
)

watch(() => props.initialPairKey, k => applyPairKeyIfMatch(k))
onMounted(() => { void load() })
</script>

<template>
  <section class="card cmp-review-panel" aria-label="校考可比性审核">
    <div class="card-head">
      <div>
        <h2>学校考试九维可比性审核</h2>
        <p class="card-sub">从已确认学校考试中选择两次考试条目；仅九项全部核实且源事实有效时才确认可比。</p>
      </div>
      <button type="button" class="ghost small" :disabled="busy" @click="() => load()">
        {{ busy ? '读取中…' : '刷新待审与审核记录' }}
      </button>
    </div>

    <p v-if="error" class="form-error" role="alert">{{ error }}</p>

    <template v-if="data">
      <div class="wb-split-panel cmp-split-layout">
        <!-- 左侧：当前学科局部滚动待审配对队列 -->
        <section class="cmp-queue-col" aria-label="待人工九维审核队列">
          <div class="cmp-queue-head">
            <h3>{{ getSubjectLabel(subject) }}待审核配对（{{ filteredPending.length }}）</h3>
          </div>

          <p v-if="filteredPending.length === 0" class="muted small">当前学科下无待人工九维审核配对。</p>
          <div v-else class="wb-list-col cmp-queue-scroll">
            <button
              v-for="item in filteredPending"
              :key="`${item.previous_item_id}-${item.later_item_id}`"
              type="button"
              :class="['wb-list-item', previous === item.previous_item_id && later === item.later_item_id ? 'active' : '']"
              @click="loadPending(item)"
            >
              <div class="wb-list-item-top">
                <b>{{ item.knowledge_name }}</b>
                <span class="chip subtle tiny">{{ item.queue_reason === 'stale_source_snapshot' ? '需重审' : '新待审' }}</span>
              </div>
              <div class="tiny muted cmp-queue-line">
                前次：{{ item.previous_exam_title }}（{{ item.previous_exam_date }}）第{{ item.previous_question_label }}题（{{ item.previous_earned_points }}/{{ item.previous_max_points }}）
              </div>
              <div class="tiny muted cmp-queue-line">
                后次：{{ item.later_exam_title }}（{{ item.later_exam_date }}）第{{ item.later_question_label }}题（{{ item.later_earned_points }}/{{ item.later_max_points }}）
              </div>
              <div class="tiny muted cmp-queue-line">
                {{ formatTimingRelation(item.timing_relation) }} · {{ formatTrainingStatus(item.latest_training_status) }}
              </div>
            </button>
          </div>
        </section>

        <!-- 右侧：当前配对九维审核工作台（随页面自然纵向滚动，核心按钮完整可见） -->
        <div class="wb-detail-col cmp-detail-col">
          <div class="cmp-pair-grid">
            <section class="cmp-side-card" aria-label="前次考试对照">
              <div class="cmp-side-head">
                <span class="chip subtle">前次考试（左侧基准）</span>
              </div>
              <label>
                前次考试条目
                <select v-model="previous" @change="resetPair">
                  <option value="">请选择</option>
                  <option v-for="item in filteredItems" :key="item.item_id" :value="item.item_id">
                    {{ item.exam_title }} / {{ item.exam_date }} / {{ item.question_label }}
                  </option>
                </select>
              </label>
              <article v-if="previousItem" class="card cmp-ev-card">
                <h4>{{ previousItem.exam_title }} · {{ previousItem.question_label }}</h4>
                <p class="small cmp-ev-stem">{{ previousItem.stem ?? '未录入题干' }}</p>
                <p class="tiny muted">{{ previousItem.earned_points }} / {{ previousItem.max_points }} · 知识点：{{ getKnowledgeLabel(previousItem.knowledge_code) }} · 来源：{{ formatScoringOrigin(previousItem.scoring_origin) }}</p>
              </article>
              <p v-else class="tiny muted cmp-ev-empty">尚未选择前次考试条目</p>
            </section>

            <section class="cmp-side-card" aria-label="后次考试对照">
              <div class="cmp-side-head">
                <span class="chip subtle">后次考试（右侧对照）</span>
              </div>
              <label>
                后次考试条目
                <select v-model="later" @change="resetPair">
                  <option value="">请选择</option>
                  <option v-for="item in filteredItems" :key="item.item_id" :value="item.item_id">
                    {{ item.exam_title }} / {{ item.exam_date }} / {{ item.question_label }}
                  </option>
                </select>
              </label>
              <article v-if="laterItem" class="card cmp-ev-card">
                <h4>{{ laterItem.exam_title }} · {{ laterItem.question_label }}</h4>
                <p class="small cmp-ev-stem">{{ laterItem.stem ?? '未录入题干' }}</p>
                <p class="tiny muted">{{ laterItem.earned_points }} / {{ laterItem.max_points }} · 知识点：{{ getKnowledgeLabel(laterItem.knowledge_code) }} · 来源：{{ formatScoringOrigin(laterItem.scoring_origin) }}</p>
              </article>
              <p v-else class="tiny muted cmp-ev-empty">尚未选择后次考试条目</p>
            </section>
          </div>

          <p v-if="prior" class="chip wait">正在追加复核／撤销决定；原记录保留。</p>

          <div class="cmp-dim-header">
            <b>九维依据核实进度：{{ confirmedCount }} / 9 项已填写并确认</b>
          </div>
          <div class="cmp-dim-list">
            <section v-for="group in dimensionGroups" :key="group.title" class="cmp-dim-group">
              <h4 class="cmp-dim-group-title">{{ group.title }}</h4>
              <div class="cmp-dim-group-grid">
                <details v-for="key in group.keys" :key="key" open>
                  <summary>
                    {{ Object.keys(dimensions).indexOf(key) + 1 }}. {{ dimensions[key] }}
                    <span v-if="confirmed[key]" class="chip good">已核实</span>
                    <span v-else class="chip wait">待核实</span>
                  </summary>
                  <label>
                    {{ dimensions[key] }}依据
                    <textarea v-model="basis[key]" rows="2" placeholder="填写具体核对依据（拒绝“未知/待确认”等占位词）" />
                  </label>
                  <label class="cmp-check-row">
                    <input v-model="confirmed[key]" type="checkbox" />
                    <span>{{ dimensions[key] }}已核实可比</span>
                  </label>
                </details>
              </div>
            </section>
          </div>

          <label>
            审核理由
            <textarea v-model="reason" rows="2" placeholder="必填：写明审核结论依据" />
          </label>
          <div class="actions">
            <button type="button" class="primary small" :disabled="busy || !reason.trim()" @click="save('comparable')">确认可比</button>
            <button type="button" class="ghost small" :disabled="busy || !reason.trim()" @click="save('cannot_compare')">拒绝比较／撤销</button>
            <button type="button" class="ghost small" :disabled="busy || !reason.trim()" @click="save('evidence_insufficient')">证据不足</button>
          </div>

          <details v-if="filteredRecords.length > 0" class="cmp-history-collapse">
            <summary>历史审核记录（{{ filteredRecords.length }}）</summary>
            <article v-for="row in filteredRecords" :key="row.id" class="card" style="margin-top: 8px;">
              <p><b>{{ formatVerdict(row.verdict) }}</b> · {{ row.reviewed_by }} · {{ formatBeijingDateTime(row.reviewed_at) }} · {{ row.reason }}</p>
              <p v-if="!row.source_valid" class="form-error">原始事实已变化，此记录失效。</p>
              <details>
                <summary>查看两次考试快照与九项依据</summary>
                <p v-for="(label, key) in dimensions" :key="key" class="small">{{ label }}：{{ row.basis[key]?.evidence }}</p>
              </details>
              <button type="button" class="ghost small" @click="restore(row)">复核／撤销此记录</button>
            </article>
          </details>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.cmp-review-panel { display: grid; gap: 12px; }
.cmp-split-layout { grid-template-columns: minmax(270px, 320px) minmax(0, 1fr); gap: 16px; margin-top: 4px; align-items: start; }
.cmp-queue-col { display: grid; gap: 8px; align-content: start; min-width: 0; }
.cmp-queue-head { display: grid; gap: 6px; }
.cmp-queue-head h3 { margin: 0; font-size: 0.96rem; }
.cmp-queue-scroll { display: flex; flex-direction: column; gap: 8px; max-height: clamp(320px, 56vh, 620px); }
.cmp-queue-scroll button.wb-list-item { flex: 0 0 auto; height: auto; min-height: 44px; overflow: visible; background: #fff; border-color: var(--line, #e7dfd2); color: var(--ink, #2c2623); }
.cmp-queue-scroll button.wb-list-item:hover:not(:disabled) { background: #f6faf7; border-color: var(--primary, #2a6f4e); color: var(--ink, #2c2623); }
.cmp-queue-scroll button.wb-list-item.active,
.cmp-queue-scroll button.wb-list-item.active:hover:not(:disabled) { background: var(--primary-soft, #e9f4ee); border-color: var(--primary-strong, #1f543b); box-shadow: inset 0 0 0 1px var(--primary-strong, #1f543b); color: var(--ink, #2c2623); }
.cmp-queue-scroll button.wb-list-item.active .muted,
.cmp-queue-scroll button.wb-list-item:hover:not(:disabled) .muted { color: var(--ink-2, #5c5248); }
.cmp-queue-scroll .wb-list-item-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
.cmp-queue-scroll .wb-list-item-top b { min-width: 0; flex: 1; line-height: 1.35; overflow-wrap: anywhere; color: var(--ink, #2c2623); }
.cmp-queue-scroll .wb-list-item-top .chip { white-space: nowrap; flex-shrink: 0; }
.cmp-queue-line { line-height: 1.4; overflow-wrap: anywhere; }
.cmp-detail-col { display: grid; gap: 12px; align-content: start; max-height: none; overflow-y: visible; padding-right: 0; min-width: 0; }
.cmp-pair-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; }
.cmp-side-card { display: grid; gap: 8px; align-content: start; min-width: 0; border: 1px solid var(--line); border-radius: 12px; padding: 10px 12px; background: var(--card-warm); }
.cmp-side-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.cmp-side-card select { width: 100%; max-width: 100%; }
.cmp-ev-card { padding: 10px 12px; margin: 0; }
.cmp-ev-card h4 { margin: 0 0 4px; font-size: 0.92rem; }
.cmp-ev-stem { margin: 0 0 4px; overflow-wrap: anywhere; }
.cmp-ev-empty { margin: 0; padding: 8px 0; }
.cmp-dim-list { display: grid; gap: 12px; }
.cmp-dim-group { display: grid; gap: 8px; border: 1px solid var(--line); border-radius: 12px; padding: 10px 12px; background: #fcfbf8; }
.cmp-dim-group-title { margin: 0; font-size: 0.9rem; color: var(--ink-2); }
.cmp-dim-group-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 8px; }
.cmp-dim-list details { border: 1px solid var(--line); border-radius: 9px; padding: 8px 10px; background: #ffffff; }
.cmp-dim-list summary { cursor: pointer; font-weight: 600; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.cmp-check-row { display: inline-flex; align-items: center; justify-content: flex-start; gap: 8px; margin: 8px 0 0; cursor: pointer; width: fit-content; }
.cmp-check-row input[type="checkbox"] { width: 16px; height: 16px; margin: 0; flex: none; cursor: pointer; }
@media (max-width: 960px) {
  .cmp-split-layout { grid-template-columns: 1fr; }
  .cmp-queue-scroll { max-height: 36vh; overflow-y: auto; }
  .cmp-detail-col { max-height: none; overflow-y: visible; }
}
@media (max-width: 767px) {
  .cmp-pair-grid, .cmp-dim-group-grid { grid-template-columns: 1fr; }
}
</style>
