<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { describeError, type ApiClient, type ComparisonWorkspace, type ComparisonReview, type P3PendingObservation } from '../../api'
import { formatTimingRelation, formatTrainingStatus } from '../../effectObservationState'
import { getKnowledgeLabel, getSubjectLabel } from '../../config/knowledge'
import { SCORING_LABELS, formatBeijingDateTime } from '../../copy'

const props = defineProps<{
  client: ApiClient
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
const subjectFilter = ref<string>('all')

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

const confirmedCount = computed(() =>
  Object.keys(dimensions).filter(k => confirmed.value[k] && (basis.value[k] ?? '').trim().length > 0).length,
)

const pendingSubjects = computed(() => {
  const set = new Set((data.value?.pending_observations ?? []).map(p => p.subject))
  return Array.from(set)
})

const filteredPending = computed(() => {
  const list = data.value?.pending_observations ?? []
  if (subjectFilter.value === 'all') return list
  return list.filter(item => item.subject === subjectFilter.value)
})

function formatVerdict(v: string): string {
  return VERDICT_LABELS[v] ?? '历史审核结论'
}

function formatScoringOrigin(origin: string): string {
  return SCORING_LABELS[origin] ?? '人工核对记录'
}

function applyPairKeyIfMatch(key: string | null | undefined) {
  if (!key || !data.value?.pending_observations) return
  const match = data.value.pending_observations.find(
    it => `${it.previous_item_id}-${it.later_item_id}` === key,
  )
  if (match) loadPending(match)
}

async function load() {
  busy.value = true
  error.value = ''
  try {
    data.value = await props.client.adminComparisons()
    applyPairKeyIfMatch(props.initialPairKey)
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
    prior.value = undefined
    goalId.value = null
    await load()
  } catch (e) {
    error.value = describeError(e)
  } finally {
    busy.value = false
  }
}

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
      <button type="button" class="ghost small" :disabled="busy" @click="load">
        {{ busy ? '读取中…' : '刷新待审与审核记录' }}
      </button>
    </div>

    <p v-if="error" class="form-error" role="alert">{{ error }}</p>

    <template v-if="data">
      <div class="wb-split-panel cmp-split-layout">
        <!-- 左侧：局部滚动待审配对队列 + 学科筛选（消除 105 卡垂直平铺） -->
        <section class="cmp-queue-col" aria-label="待人工九维审核队列">
          <div class="cmp-queue-head">
            <h3>待审核配对（{{ filteredPending.length }} / {{ (data.pending_observations ?? []).length }}）</h3>
            <div v-if="pendingSubjects.length > 1" class="filter-pills" role="group" aria-label="按学科筛选待审配对">
              <button type="button" :class="['chip-btn', subjectFilter === 'all' ? 'selected' : '']" @click="subjectFilter = 'all'">全部</button>
              <button
                v-for="subj in pendingSubjects"
                :key="subj"
                type="button"
                :class="['chip-btn', subjectFilter === subj ? 'selected' : '']"
                @click="subjectFilter = subj"
              >
                {{ getSubjectLabel(subj) }}
              </button>
            </div>
          </div>

          <p v-if="filteredPending.length === 0" class="muted small">当前筛选下无待人工九维审核配对。</p>
          <div v-else class="wb-list-col cmp-queue-scroll">
            <button
              v-for="item in filteredPending"
              :key="`${item.previous_item_id}-${item.later_item_id}`"
              type="button"
              :class="['wb-list-item', previous === item.previous_item_id && later === item.later_item_id ? 'active' : '']"
              @click="loadPending(item)"
            >
              <div class="wb-list-item-top">
                <b>{{ getSubjectLabel(item.subject) }} · {{ item.knowledge_name }}</b>
                <span class="chip subtle tiny">{{ item.queue_reason === 'stale_source_snapshot' ? '需重审' : '新待审' }}</span>
              </div>
              <div class="tiny muted">
                前：{{ item.previous_exam_title }}（{{ item.previous_exam_date }}）第{{ item.previous_question_label }}题 ({{ item.previous_earned_points }}/{{ item.previous_max_points }})
                → 后：{{ item.later_exam_title }}（{{ item.later_exam_date }}）第{{ item.later_question_label }}题 ({{ item.later_earned_points }}/{{ item.later_max_points }})
              </div>
              <div class="tiny muted">
                {{ formatTimingRelation(item.timing_relation) }} · {{ formatTrainingStatus(item.latest_training_status) }}
              </div>
            </button>
          </div>
        </section>

        <!-- 右侧：当前配对九维审核工作台（局部滚动，核心按钮立即可用） -->
        <div class="wb-detail-col cmp-detail-col">
          <div class="cmp-select-grid">
            <label>
              前次考试条目
              <select v-model="previous" @change="resetPair">
                <option value="">请选择</option>
                <option v-for="item in data.items" :key="item.item_id" :value="item.item_id">
                  {{ item.exam_title }} / {{ item.exam_date }} / {{ getSubjectLabel(item.subject) }} / {{ item.question_label }}
                </option>
              </select>
            </label>
            <label>
              后次考试条目
              <select v-model="later" @change="resetPair">
                <option value="">请选择</option>
                <option v-for="item in data.items" :key="item.item_id" :value="item.item_id">
                  {{ item.exam_title }} / {{ item.exam_date }} / {{ getSubjectLabel(item.subject) }} / {{ item.question_label }}
                </option>
              </select>
            </label>
          </div>

          <div v-if="previous || later" class="cmp-evidence-grid">
            <article v-for="item in data.items.filter(i => i.item_id === previous || i.item_id === later)" :key="item.item_id" class="card cmp-ev-card">
              <h4>{{ item.exam_title }} · {{ item.question_label }}</h4>
              <p class="small">{{ item.stem ?? '未录入题干' }}</p>
              <p class="tiny muted">{{ item.earned_points }} / {{ item.max_points }} · 知识点：{{ getKnowledgeLabel(item.knowledge_code) }} · 来源：{{ formatScoringOrigin(item.scoring_origin) }}</p>
            </article>
          </div>

          <p v-if="prior" class="chip wait">正在追加复核／撤销决定；原记录保留。</p>

          <div class="cmp-dim-header">
            <b>九维依据核实进度：{{ confirmedCount }} / 9 项已填写并确认</b>
          </div>
          <div class="cmp-dim-list">
            <details v-for="(label, key, idx) in dimensions" :key="key" :open="idx === 0">
              <summary>
                {{ idx + 1 }}. {{ label }}
                <span v-if="confirmed[key]" class="chip good">已核实</span>
                <span v-else class="chip wait">待核实</span>
              </summary>
              <label>
                {{ label }}依据
                <textarea v-model="basis[key]" rows="2" placeholder="填写具体核对依据（拒绝“未知/待确认”等占位词）" />
              </label>
              <label class="cmp-check-row">
                <input v-model="confirmed[key]" type="checkbox" />
                <span>{{ label }}已核实可比</span>
              </label>
            </details>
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

          <details v-if="data.records.length > 0" class="cmp-history-collapse">
            <summary>历史审核记录（{{ data.records.length }}）</summary>
            <article v-for="row in data.records" :key="row.id" class="card" style="margin-top: 8px;">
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
.cmp-review-panel { display: grid; gap: 10px; }
.cmp-split-layout { grid-template-columns: minmax(280px, 370px) minmax(0, 1fr); margin-top: 4px; }
.cmp-queue-col { display: grid; gap: 8px; align-content: start; }
.cmp-queue-head { display: grid; gap: 6px; }
.cmp-queue-head h3 { margin: 0; font-size: 0.96rem; }
.cmp-queue-scroll { max-height: clamp(260px, 42vh, 430px); }
.cmp-detail-col { display: grid; gap: 10px; align-content: start; max-height: clamp(280px, 44vh, 450px); }
.cmp-select-grid, .cmp-evidence-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.cmp-ev-card { padding: 10px 12px; }
.cmp-dim-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 8px; }
.cmp-dim-list details { border: 1px solid var(--line); border-radius: 9px; padding: 8px 10px; background: #fafbf9; }
.cmp-dim-list summary { cursor: pointer; font-weight: 600; display: flex; align-items: center; gap: 8px; }
.cmp-check-row { display: flex; align-items: center; gap: 8px; margin-top: 6px; }
@media (max-width: 960px) {
  .cmp-split-layout, .cmp-select-grid, .cmp-evidence-grid { grid-template-columns: 1fr; }
  .cmp-queue-scroll { max-height: 40vh; overflow-y: auto; }
  .cmp-detail-col { max-height: none; overflow-y: visible; }
}
</style>
