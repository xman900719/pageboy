<script setup lang="ts">
import { ref, watch } from 'vue'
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
} from '../p3State'
import { P2_STAGE_LABELS, P2_STATUS_LABELS, VALIDATION_HEADLINES } from '../copy'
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
const loading = ref(false)
const error = ref('')
let loadVersion = 0

async function loadObservations() {
  const version = ++loadVersion
  const subject = props.subject
  loading.value = true
  error.value = ''
  observation.value = null
  try {
    const res = await props.client.studentGrowthObservations(subject)
    if (version === loadVersion) {
      observation.value = res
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
  <section class="card p3-observation-card" aria-label="P3 效果观察闭环">
    <div class="card-head">
      <div>
        <h2>效果观察闭环</h2>
        <p class="card-sub">
          严格区分真实校考表现（权威）、独立未见题复测与 P2 训练过程记录，不做分数预测或因果归因。
        </p>
      </div>
      <button type="button" class="secondary small" :disabled="loading" @click="loadObservations">
        {{ loading ? '加载中…' : '刷新观察' }}
      </button>
    </div>

    <Note v-if="error" tone="caution">
      效果观察加载受限（不影响上方既有成长档案）：{{ error }}
    </Note>

    <p v-else-if="loading && !observation" class="muted">正在整理真实校考、训练链与复测观察记录…</p>

    <template v-else-if="observation">
      <Note tone="neutral">
        {{ observation.disclaimer }}
        <span v-if="observation.knowledge_mapping_status === 'mapping_pending'">
          · 道法知识点映射当前处于人工待审核状态（不使用 85% 数学自检门槛）。
        </span>
      </Note>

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
          <span class="muted">已核实可比校考</span>
          <strong>{{ observation.comparison_status_counts.verified_comparable ?? 0 }}</strong>
        </div>
      </div>

      <!-- 1. 真实校考失分锚点 → 训练链 → 后续校考配对 -->
      <div v-if="observation.threads.length === 0" class="p3-empty muted">
        当前学科暂无已确认校考失分锚点；完成校考录分与知识点确认后将自动形成观察链。
      </div>

      <div v-else class="p3-thread-list">
        <article
          v-for="thread in observation.threads"
          :key="thread.anchor.item_id"
          class="p3-thread-item"
          :aria-label="`校考失分锚点 ${thread.anchor.exam_title} 第${thread.anchor.question_label}题`"
        >
          <header class="p3-thread-head">
            <div>
              <strong>{{ thread.anchor.exam_title }} · 第 {{ thread.anchor.question_label }} 题</strong>
              <span class="muted">
                （{{ thread.anchor.exam_date }} · {{ thread.anchor.knowledge_name }} · 得分 {{ thread.anchor.earned_points }} / {{ thread.anchor.max_points }}）
              </span>
            </div>
            <div class="p3-badges">
              <span class="chip">{{ formatTrainingStatus(thread.latest_training_status) }}</span>
              <span class="chip">{{ formatReflectionStatus(thread.anchor.reflection_status) }}</span>
            </div>
          </header>

          <!-- 维度 A：训练过程区 -->
          <div class="p3-subpanel">
            <div class="p3-subpanel-head">
              <strong>P2 训练过程记录</strong>
              <button
                v-if="subject === 'math' || subject === 'ethics'"
                type="button"
                class="secondary small"
                @click="goTraining(thread)"
              >
                {{
                  thread.latest_training_status === 'needs_remediation'
                    ? '开启新训练链'
                    : thread.training_chains.length === 0
                      ? '开始针对性训练'
                      : '查看／新开训练'
                }}
              </button>
              <button v-else type="button" class="secondary small" @click="goReflection(thread)">
                前往校考复盘
              </button>
            </div>

            <p v-if="subject !== 'math' && subject !== 'ethics'" class="muted">
              本学科以校考逐题复盘与客观独立复测为主（复盘状态：{{ formatReflectionStatus(thread.anchor.reflection_status) }}）。
            </p>
            <p v-else-if="thread.training_chains.length === 0" class="muted">
              尚未关联针对性训练链。
            </p>
            <ul v-else class="p3-chain-list">
              <li v-for="(chain, chainIdx) in thread.training_chains" :key="chain.chain_id" class="p3-chain-row">
                <div>
                  <strong>第 {{ chainIdx + 1 }} 轮训练</strong>
                  · {{ formatTrainingStatus(chain.training_status) }}
                  <span v-if="chain.start_date_beijing" class="muted">
                    （{{ chain.start_date_beijing }}<template v-if="chain.end_date_beijing"> → {{ chain.end_date_beijing }}</template>）
                  </span>
                </div>
                <div v-if="chain.self_check_summary" class="muted">
                  {{ chain.self_check_summary.scoring_origin }}：
                  <template v-if="chain.self_check_summary.complete">
                    {{ chain.self_check_summary.earned }} / {{ chain.self_check_summary.max_points }} 分
                    · 缺失步骤 {{ chain.self_check_summary.missing_step_count }} 项
                  </template>
                  <template v-else>尚未完成逐采分点自检</template>
                </div>
                <div v-if="chain.training_status === 'assessment_unavailable'" class="muted">
                  提示：该已封卷限时会话缺少有效 Rubric 或作答快照，仅保留只读记录，不可恢复作答。
                </div>
                <div v-if="chain.training_status === 'data_integrity_issue'" class="muted">
                  提示：该已封卷道法会话存在环节缺失异常，仅保留只读记录，不可恢复作答。
                </div>
                <div v-for="st in chain.stages" :key="st.session_id" class="muted">
                  {{ P2_STAGE_LABELS[st.stage] ?? st.stage }}（{{ P2_STATUS_LABELS[st.status] ?? st.status }}）
                  <template v-if="st.textbook_locations.length > 0">
                    · 教材：{{ st.textbook_locations.map(l => `${l.chapter ?? '未标注'} P${l.printed_page ?? '?'}`).join('；') }}
                  </template>
                </div>
              </li>
            </ul>
          </div>

          <!-- 维度 B：后续真实校考观察区 -->
          <div class="p3-subpanel">
            <strong>后续真实校考观察（{{ thread.later_comparisons.length }}）</strong>
            <p v-if="thread.later_comparisons.length === 0" class="muted">
              尚无后续已确认同考点校考记录，等待后续校考验证。
            </p>
            <ul v-else class="p3-comp-list">
              <li
                v-for="cmp in thread.later_comparisons"
                :key="`${cmp.previous_item_id}-${cmp.later_item_id}`"
                class="p3-comp-row"
              >
                <div class="p3-comp-main">
                  <strong>
                    {{ cmp.later_exam_title ?? '后续校考' }} · 第 {{ cmp.later_question_label ?? '?' }} 题
                  </strong>
                  <span v-if="cmp.later_exam_date" class="muted">
                    （{{ cmp.later_exam_date }} · 得分 {{ cmp.later_earned_points }} / {{ cmp.later_max_points }}）
                  </span>
                </div>
                <div class="p3-comp-meta">
                  <span class="chip">{{ formatComparisonStatus(cmp.comparison_status) }}</span>
                  <span class="chip">{{ formatTimingRelation(cmp.timing_relation) }}</span>
                  <span v-if="cmp.comparison_status === 'verified_comparable' && cmp.change" class="chip ok">
                    {{ formatChangeLabel(cmp.change) }}
                  </span>
                </div>
                <p v-if="cmp.comparison_status === 'verified_comparable' && cmp.disclaimer" class="muted">
                  {{ cmp.disclaimer }}
                </p>
                <p v-if="cmp.comparison_status === 'reviewed_incomparable' && cmp.reason" class="muted">
                  不可比／证据不足理由：{{ cmp.reason }}
                </p>
                <p v-if="cmp.comparison_status === 'source_unavailable'" class="muted">
                  历史审核（{{ cmp.verdict ?? '未知' }}）因原校考或后续校考事实不再可用，已转为只读留存。
                </p>
                <div v-if="cmp.chain_timings.length > 0" class="muted">
                  训练时序：
                  <span v-for="(ct, ctIdx) in cmp.chain_timings" :key="ct.chain_id">
                    [第 {{ ctIdx + 1 }} 轮：{{ formatTimingRelation(ct.timing_relation) }}]
                  </span>
                </div>
              </li>
            </ul>
          </div>
        </article>
      </div>

      <!-- 2. 道法独立开卷训练 -->
      <div v-if="observation.standalone_ethics_sessions.length > 0" class="p3-subpanel">
        <strong>道法独立开卷训练（未绑定校考失分题，{{ observation.standalone_ethics_sessions.length }}）</strong>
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
        <strong>客观未见题独立复测（小样本观察，与校考及训练隔离）</strong>
        <p class="muted">
          结论：{{ VALIDATION_HEADLINES[observation.objective_validation.verdict] ?? observation.objective_validation.verdict }} · {{ observation.objective_validation.disclaimer }}
        </p>
      </div>
    </template>
  </section>
</template>

<style scoped>
.p3-observation-card { display: grid; gap: 14px; }
.p3-summary-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px; }
.p3-stat-box { border: 1px solid var(--border, #e2e8f0); border-radius: 10px; padding: 10px 12px; display: grid; gap: 4px; }
.p3-thread-list { display: grid; gap: 12px; }
.p3-thread-item { border: 1px solid var(--border, #e2e8f0); border-radius: 12px; padding: 12px; display: grid; gap: 10px; }
.p3-thread-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }
.p3-badges, .p3-comp-meta { display: flex; flex-wrap: wrap; gap: 6px; }
.p3-subpanel { border-top: 1px dashed var(--border, #e2e8f0); padding-top: 8px; display: grid; gap: 6px; }
.p3-subpanel-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }
.p3-chain-list, .p3-comp-list { margin: 0; padding-left: 18px; display: grid; gap: 6px; }
.p3-subpanel-head button, .card-head button { min-height: 44px; }
.p3-observation-card :deep(.muted), .p3-observation-card .muted { color: #2c2722; opacity: 1; }
.p3-observation-card .chip { color: #1f1b18; background: #efe7dc; opacity: 1; }
.p3-observation-card .chip.ok { color: #133c27; background: #dcf0e4; opacity: 1; }
.p3-observation-card button.secondary { background: #1f4d36; color: #ffffff; border-color: #1f4d36; opacity: 1; }
</style>
