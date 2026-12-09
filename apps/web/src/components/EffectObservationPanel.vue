<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  describeError,
  type ApiClient,
  type GrowthObservationResponse,
  type LearningContext,
  type LearningSubject,
  type P3ObservationThread,
} from '../api'
import {
  formatChangeLabel,
  formatComparisonStatus,
  formatReflectionStatus,
  formatTimingRelation,
  formatTrainingStatus,
} from '../effectObservationState'
import { P2_STAGE_LABELS, P2_STATUS_LABELS, SCORING_LABELS, VALIDATION_HEADLINES } from '../copy'
import { formatStudentKnowledgeLabel } from '../config/knowledge'
import Note from './Note.vue'

const props = defineProps<{
  client: ApiClient
  subject: LearningSubject
  goalId?: string | null
  hideObjectiveValidation?: boolean
}>()

const emit = defineEmits<{
  (e: 'navigate', view: 'reflection' | 'knowledge' | 'practice', context: LearningContext): void
}>()

const observation = ref<GrowthObservationResponse | null>(null)
const selectedAnchorId = ref<string | null>(null)
const loading = ref(false)
const error = ref('')
let loadVersion = 0

const VERDICT_LABELS: Record<string, string> = {
  comparable: '确认可比',
  cannot_compare: '不可比',
  evidence_insufficient: '证据不足',
}

function formatVerdict(v: string | null | undefined): string {
  if (!v) return '未判定'
  return VERDICT_LABELS[v] ?? '历史审核结论'
}

const selectedThread = computed<P3ObservationThread | null>(() => {
  const list = observation.value?.threads ?? []
  if (list.length === 0) return null
  return list.find(t => t.anchor.item_id === selectedAnchorId.value) ?? list[0] ?? null
})

async function loadObservations() {
  const version = ++loadVersion
  const subject = props.subject
  loading.value = true
  error.value = ''
  observation.value = null
  selectedAnchorId.value = null
  try {
    const res = await props.client.studentGrowthObservations(subject)
    if (version === loadVersion) {
      observation.value = res
      selectedAnchorId.value = res.threads[0]?.anchor.item_id ?? null
    }
  } catch (e) {
    if (version === loadVersion) {
      error.value = describeError(e)
    }
  } finally {
    if (version === loadVersion) {
      loading.value = false
    }
  }
}

watch(() => props.subject, loadObservations, { immediate: true })

function goTraining(thread: P3ObservationThread) {
  emit('navigate', 'practice', {
    subject: props.subject,
    examId: thread.anchor.exam_id,
    itemId: thread.anchor.item_id,
    goalId: props.goalId ?? null,
    sourceItemIds: [thread.anchor.item_id],
    specialty: props.subject === 'math' ? 'math_function' : props.subject === 'ethics' ? 'ethics_open_book' : undefined,
  })
}

function goReflection(thread: P3ObservationThread) {
  emit('navigate', 'reflection', {
    subject: props.subject,
    examId: thread.anchor.exam_id,
    itemId: thread.anchor.item_id,
    goalId: props.goalId ?? null,
    sourceItemIds: [thread.anchor.item_id],
  })
}
</script>

<template>
  <section class="card p3-observation-card" aria-label="学习效果观察闭环">
    <div class="card-head">
      <div>
        <h2>效果观察闭环</h2>
        <p class="card-sub">
          严格区分学校考试表现（权威）、独立未见题复测与专项训练过程记录，不做分数预测或因果归因。
        </p>
      </div>
      <button type="button" class="secondary small" :disabled="loading" @click="loadObservations">
        {{ loading ? '加载中…' : '刷新观察' }}
      </button>
    </div>

    <Note v-if="error" tone="caution">
      效果观察加载受限（不影响上方既有成长档案）：{{ error }}
    </Note>

    <p v-else-if="loading && !observation" class="muted">正在整理学校考试、训练链与复测观察记录…</p>

    <template v-else-if="observation">
      <div class="p3-summary-grid" aria-label="双维度观察统计">
        <div class="p3-stat-box">
          <span class="muted">锚点失分题</span>
          <strong>{{ observation.threads.length }}</strong>
        </div>
        <div class="p3-stat-box">
          <span class="muted">训练已达标/完成</span>
          <strong>
            {{ (observation.training_status_counts.passed ?? 0) + (observation.training_status_counts.completed ?? 0) }}
          </strong>
        </div>
        <div class="p3-stat-box">
          <span class="muted">待人工可比审核</span>
          <strong>{{ observation.comparison_status_counts.awaiting_comparison_review ?? 0 }}</strong>
        </div>
        <div class="p3-stat-box">
          <span class="muted">已核实可比学校考试</span>
          <strong>{{ observation.comparison_status_counts.verified_comparable ?? 0 }}</strong>
        </div>
      </div>

      <!-- 1. 左锚点摘要列表 + 右当前锚点详情（消除长列表垂直平铺） -->
      <div v-if="observation.threads.length === 0" class="p3-empty muted">
        当前学科暂无已确认学校考试失分锚点；完成学校考试录分与知识点确认后将自动形成观察链。
      </div>

      <div v-else class="wb-split-panel">
        <div class="wb-list-col" role="tablist" aria-label="学校考试失分锚点列表">
          <button
            v-for="th in observation.threads"
            :key="th.anchor.item_id"
            type="button"
            role="tab"
            :aria-selected="selectedThread?.anchor.item_id === th.anchor.item_id"
            :class="['wb-list-item', selectedThread?.anchor.item_id === th.anchor.item_id ? 'active' : '']"
            @click="selectedAnchorId = th.anchor.item_id"
          >
            <div class="wb-list-item-top">
              <b>第 {{ th.anchor.question_label }} 题 · {{ formatStudentKnowledgeLabel(th.anchor.knowledge_name) }}</b>
              <span class="bad-txt">{{ th.anchor.earned_points }}/{{ th.anchor.max_points }}</span>
            </div>
            <div class="wb-list-item-sub">
              <span>{{ th.anchor.exam_title }}（{{ th.anchor.exam_date }}）</span>
            </div>
            <div class="p3-badges">
              <span class="chip tiny">{{ formatTrainingStatus(th.latest_training_status) }}</span>
              <span v-if="th.later_comparisons.length > 0" class="chip tiny">后续配对 {{ th.later_comparisons.length }}</span>
            </div>
          </button>
        </div>

        <article
          v-if="selectedThread"
          :key="selectedThread.anchor.item_id"
          class="p3-thread-item wb-detail-col"
          :aria-label="`校考失分锚点 ${selectedThread.anchor.exam_title} 第${selectedThread.anchor.question_label}题`"
        >
          <header class="p3-thread-head">
            <div>
              <strong>{{ selectedThread.anchor.exam_title }} · 第 {{ selectedThread.anchor.question_label }} 题</strong>
              <span class="muted">
                （{{ selectedThread.anchor.exam_date }} · {{ formatStudentKnowledgeLabel(selectedThread.anchor.knowledge_name) }} · 得分 {{ selectedThread.anchor.earned_points }} / {{ selectedThread.anchor.max_points }}）
              </span>
            </div>
            <div class="p3-badges">
              <span class="chip">{{ formatTrainingStatus(selectedThread.latest_training_status) }}</span>
              <span class="chip">{{ formatReflectionStatus(selectedThread.anchor.reflection_status) }}</span>
            </div>
          </header>

          <!-- 维度 A：训练过程区 -->
          <div class="p3-subpanel">
            <div class="p3-subpanel-head">
              <strong>专项训练过程记录</strong>
              <button
                v-if="subject === 'math' || subject === 'ethics'"
                type="button"
                class="secondary small"
                @click="goTraining(selectedThread)"
              >
                {{
                  selectedThread.latest_training_status === 'needs_remediation'
                    ? '开启新训练链'
                    : selectedThread.training_chains.length === 0
                      ? '开始针对性训练'
                      : '查看／新开训练'
                }}
              </button>
              <button v-else type="button" class="secondary small" @click="goReflection(selectedThread)">
                前往学校考试复盘
              </button>
            </div>

            <p v-if="subject !== 'math' && subject !== 'ethics'" class="muted">
              本学科以学校考试逐题复盘与客观独立复测为主（复盘状态：{{ formatReflectionStatus(selectedThread.anchor.reflection_status) }}）。
            </p>
            <p v-else-if="selectedThread.training_chains.length === 0" class="muted">
              尚未关联针对性训练链。
            </p>
            <ul v-else class="p3-chain-list">
              <li v-for="(chain, chainIdx) in selectedThread.training_chains" :key="chain.chain_id" class="p3-chain-row">
                <div>
                  <strong>第 {{ chainIdx + 1 }} 轮训练</strong>
                  · {{ formatTrainingStatus(chain.training_status) }}
                  <span v-if="chain.start_date_beijing" class="muted">
                    （{{ chain.start_date_beijing }}<template v-if="chain.end_date_beijing"> → {{ chain.end_date_beijing }}</template>）
                  </span>
                </div>
                <div v-if="chain.self_check_summary" class="muted">
                  {{ SCORING_LABELS[chain.self_check_summary.scoring_origin] ?? '训练自检记录' }}：
                  <template v-if="chain.self_check_summary.complete">
                    {{ chain.self_check_summary.earned }} / {{ chain.self_check_summary.max_points }} 分
                    · 缺失步骤 {{ chain.self_check_summary.missing_step_count }} 项
                  </template>
                  <template v-else>尚未完成逐采分点自检</template>
                </div>
                <div v-if="chain.training_status === 'assessment_unavailable'" class="muted">
                  提示：该已封卷限时会话缺少有效采分细则或作答快照，仅保留只读记录，不可恢复作答。
                </div>
                <div v-if="chain.training_status === 'data_integrity_issue'" class="muted">
                  提示：该已封卷道法会话存在环节缺失异常，仅保留只读记录，不可恢复作答。
                </div>
                <div v-for="st in chain.stages" :key="st.session_id" class="muted">
                  {{ P2_STAGE_LABELS[st.stage] ?? '专项训练' }}（{{ P2_STATUS_LABELS[st.status] ?? '状态未知' }}）
                  <template v-if="st.textbook_locations.length > 0">
                    · 教材：{{ st.textbook_locations.map(l => `${l.chapter ?? '未标注'} 第${l.printed_page ?? '?'}页`).join('；') }}
                  </template>
                </div>
              </li>
            </ul>
          </div>

          <!-- 维度 B：后续学校考试观察区 -->
          <div class="p3-subpanel">
            <strong>后续学校考试观察（{{ selectedThread.later_comparisons.length }}）</strong>
            <p v-if="selectedThread.later_comparisons.length === 0" class="muted">
              尚无后续已确认同考点学校考试记录，等待后续学校考试验证。
            </p>
            <ul v-else class="p3-comp-list">
              <li
                v-for="cmp in selectedThread.later_comparisons"
                :key="`${cmp.previous_item_id}-${cmp.later_item_id}`"
                class="p3-comp-row"
              >
                <div class="p3-comp-main">
                  <strong class="p3-comp-title">
                    {{ cmp.later_exam_title ?? '后续学校考试' }} · 第 {{ cmp.later_question_label ?? '?' }} 题
                  </strong>
                  <div v-if="cmp.later_exam_date" class="p3-comp-sub">
                    <span class="p3-comp-date">{{ cmp.later_exam_date }}</span>
                    <span class="p3-comp-score">得分 {{ cmp.later_earned_points }} / {{ cmp.later_max_points }}</span>
                  </div>
                </div>
                <div class="p3-comp-meta">
                  <span :class="['chip', cmp.comparison_status === 'verified_comparable' ? 'ok' : cmp.comparison_status === 'reviewed_incomparable' ? 'warn' : '']">
                    {{ formatComparisonStatus(cmp.comparison_status) }}
                  </span>
                  <span class="chip">{{ formatTimingRelation(cmp.timing_relation) }}</span>
                  <span v-if="cmp.comparison_status === 'verified_comparable' && cmp.change" class="chip ok">
                    {{ formatChangeLabel(cmp.change) }}
                  </span>
                </div>
                <div v-if="cmp.comparison_status === 'verified_comparable' && cmp.disclaimer || cmp.comparison_status === 'reviewed_incomparable' && cmp.reason || cmp.comparison_status === 'source_unavailable' || cmp.chain_timings.length > 0" class="p3-comp-body">
                  <p v-if="cmp.comparison_status === 'verified_comparable' && cmp.disclaimer" class="p3-comp-note">
                    {{ cmp.disclaimer }}
                  </p>
                  <p v-if="cmp.comparison_status === 'reviewed_incomparable' && cmp.reason" class="p3-comp-note is-reason">
                    不可比／证据不足理由：{{ cmp.reason }}
                  </p>
                  <p v-if="cmp.comparison_status === 'source_unavailable'" class="p3-comp-note is-reason">
                    历史审核（{{ formatVerdict(cmp.verdict) }}）因原学校考试或后续学校考试事实不再可用，已转为只读留存。
                  </p>
                  <div v-if="cmp.chain_timings.length > 0" class="p3-comp-timing">
                    训练时序：
                    <span v-for="(ct, ctIdx) in cmp.chain_timings" :key="ct.chain_id">
                      [第 {{ ctIdx + 1 }} 轮：{{ formatTimingRelation(ct.timing_relation) }}]
                    </span>
                  </div>
                </div>
              </li>
            </ul>
          </div>
        </article>
      </div>

      <!-- 2. 道法独立开卷训练 -->
      <div v-if="observation.standalone_ethics_sessions.length > 0" class="p3-subpanel">
        <strong>道法独立开卷训练（未绑定学校考试失分题，{{ observation.standalone_ethics_sessions.length }}）</strong>
        <ul class="p3-chain-list">
          <li v-for="(es, esIdx) in observation.standalone_ethics_sessions" :key="es.session_id" class="p3-chain-row">
            <span>第 {{ esIdx + 1 }} 轮开卷 · {{ formatTrainingStatus(es.training_status) }}</span>
            <span v-if="es.start_date_beijing" class="muted">
              （{{ es.start_date_beijing }}<template v-if="es.end_date_beijing"> → {{ es.end_date_beijing }}</template>）
            </span>
          </li>
        </ul>
      </div>

      <!-- 3. 客观独立复测（非道法学科） -->
      <div v-if="!hideObjectiveValidation && observation.objective_validation" class="p3-subpanel">
        <strong>客观未见题独立复测（小样本观察，与学校考试及训练隔离）</strong>
        <p class="muted">
          结论：{{ VALIDATION_HEADLINES[observation.objective_validation.verdict] ?? '暂无法给出对比结论' }} · {{ observation.objective_validation.disclaimer }}
        </p>
      </div>

      <p class="tiny muted" style="margin: 0;">
        {{ observation.disclaimer }}
        <span v-if="observation.knowledge_mapping_status === 'mapping_pending'">
          · 道法知识点映射当前处于人工待审核状态（不使用 85% 数学自检门槛）。
        </span>
      </p>
    </template>
  </section>
</template>

<style scoped>
.p3-observation-card { display: grid; gap: 12px; }
.p3-summary-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px; }
.p3-stat-box { border: 1px solid var(--border, #e2e8f0); border-radius: 10px; padding: 8px 12px; display: grid; gap: 2px; }
.p3-thread-item { border: 1px solid var(--border, #e2e8f0); border-radius: 12px; padding: 12px; display: grid; gap: 10px; align-content: start; background: #fff; max-height: none; overflow-y: visible; padding-right: 12px; }
.p3-thread-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }
.p3-badges, .p3-comp-meta { display: flex; flex-wrap: wrap; gap: 6px; }
.p3-subpanel { border-top: 1px dashed var(--border, #e2e8f0); padding-top: 8px; display: grid; gap: 6px; }
.p3-subpanel-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }
.p3-chain-list { margin: 0; padding-left: 18px; display: grid; gap: 6px; }
.p3-comp-list { list-style: none; margin: 4px 0 0; padding-left: 0; display: grid; gap: 12px; }
.p3-comp-row { border: 1px solid var(--line, #e7dfd2); border-radius: 10px; padding: 12px 14px; background: var(--card-warm, #fbf9f5); display: grid; gap: 8px; }
.p3-comp-main { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 4px 12px; }
.p3-comp-title { color: var(--ink, #2c2623); font-size: 0.94rem; font-weight: 700; line-height: 1.4; }
.p3-comp-sub { display: inline-flex; flex-wrap: wrap; align-items: baseline; gap: 8px; }
.p3-comp-date { color: var(--ink-3, #6b6056); font-size: 0.8rem; }
.p3-comp-score { color: var(--teal, #265d75); font-size: 0.88rem; font-weight: 700; font-variant-numeric: tabular-nums; }
.p3-comp-meta { display: flex; flex-wrap: wrap; gap: 6px; margin: 2px 0; }
.p3-comp-body { display: grid; gap: 6px; margin-top: 2px; }
.p3-comp-note { margin: 0; padding: 6px 10px; border-left: 3px solid var(--teal-line, #bdd9e6); background: #fff; border-radius: 0 6px 6px 0; color: var(--ink-2, #5c5248); font-size: 0.84rem; line-height: 1.5; }
.p3-comp-note.is-reason { border-left-color: var(--amber-line, #ead0a0); color: var(--amber, #8f4f0d); background: #fffcf6; }
.p3-comp-timing { color: var(--ink-3, #6b6056); font-size: 0.78rem; line-height: 1.45; }
.p3-subpanel-head button, .card-head button { min-height: 44px; }
.p3-observation-card :deep(.muted), .p3-observation-card .muted { color: var(--ink-2, #5c5248); opacity: 1; }
.p3-observation-card .chip { color: #1f1b18; background: #efe7dc; opacity: 1; }
.p3-observation-card .chip.ok { color: #133c27; background: #dcf0e4; opacity: 1; }
.p3-observation-card .chip.warn { color: #8f4f0d; background: #fdf4e2; border: 1px solid #ead0a0; opacity: 1; }
.p3-observation-card button.secondary { background: #1f4d36; color: #ffffff; border-color: #1f4d36; opacity: 1; }
</style>
