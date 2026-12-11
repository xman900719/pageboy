<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  ApiError,
  describeError,
  SCHOOL_SUBJECT_LABELS,
  type ApiClient,
  type SchoolCoachSession,
  type SchoolExam,
  type SchoolExamDetail,
  type SchoolExamErrorAnalysis,
  type SchoolExamItem,
  type SchoolPaperAttachment,
  type SchoolSubject,
} from '../../api'
import { fmtPoints } from '../../copy'
import { getSchoolErrorCategoryLabel } from '../../config/knowledge'
import { formatQuestionLabelHeading } from '../../examSync'
import { RichText } from '../../rich'
import HelpBubble from '../HelpBubble.vue'
import StepFlowWorkspace from './StepFlowWorkspace.vue'
import type { StepDefinition, StepFlowContext } from './stepFlow'
import {
  DIAGNOSIS_TAG_META,
  displayKnowledgeName,
  fmtExamMonth,
  fmtPct,
  PRACTICE_STATUS_TEXT,
  stemStateLabel,
  type AnalysisStepId,
  type Notify,
} from './schoolExamCardHelpers'

const props = defineProps<{
  client: ApiClient
  subject: SchoolSubject
  notify: Notify
  exams: SchoolExam[] | null
  selectedExamId: string | null
  loadingDetail: boolean
  selectedDetail: SchoolExamDetail | null
  errorAnalysis: SchoolExamErrorAnalysis | null
  examContext: StepFlowContext | null
  lostConfirmedItems: SchoolExamItem[]
  answerCardAttachments: SchoolPaperAttachment[]
  hasAnswerCard: boolean
  analysisStep: AnalysisStepId
}>()

const emit = defineEmits<{
  (e: 'update:analysisStep', step: AnalysisStepId): void
  (e: 'reload-detail', examId: string): void
  (e: 'select-exam', examId: string): void
  (e: 'go-analysis-add-items'): void
  (e: 'switch-tab', tab: 'scores' | 'papers' | 'items' | 'analysis', step?: string): void
}>()

const exams = computed(() => props.exams)
const loadingDetail = computed(() => props.loadingDetail)
const selectedExamId = computed(() => props.selectedExamId)
const selectedDetail = computed(() => props.selectedDetail)
const stageSubjectFilter = computed(() => props.subject)
function jumpToEditItem(_itemId: string) {
  emit('switch-tab', 'analysis', 'reflection')
}
function selectExam(examId: string) { emit('select-exam', examId) }
const errorAnalysis = computed(() => props.errorAnalysis)
const examContext = computed(() => props.examContext)
const lostConfirmedItems = computed(() => props.lostConfirmedItems)
const analysisStep = computed({
  get: () => props.analysisStep,
  set: (v: AnalysisStepId) => emit('update:analysisStep', v),
})

const extractingStems = ref(false)
const extractStemProgress = ref('')
const stemExtractStatus = ref<{
  active: boolean
  total: number
  done: number
  embedded: number
  vision: number
  notFound: number
  note: string
  errorReason: string | null
} | null>(null)
const confirmingAllStems = ref(false)
const returningItemId = ref<string | null>(null)
const returnReasonInput = ref('')
const returningSaving = ref(false)
const adminCoachOpenId = ref<string | null>(null)
const adminCoachLoadingId = ref<string | null>(null)
const adminCoachCache = ref<Record<string, SchoolCoachSession>>({})
const stemEdits = ref<
  Record<
    string,
    {
      stemText: string
      studentAnswerText: string
      correctAnswerText: string
      expanded: boolean
      saving: boolean
    }
  >
>({})

const stemStats = computed(() => {
  const lost = lostConfirmedItems.value
  let confirmed = 0
  let draft = 0
  let unextracted = 0
  for (const it of lost) {
    if (it.stem_state === 'confirmed') confirmed += 1
    else if (it.stem_state === 'embedded_draft' || it.stem_state === 'vision_draft') draft += 1
    else if (!it.stem_state) unextracted += 1
  }
  return {
    totalLost: lost.length,
    confirmed,
    draft,
    unextracted,
    allRecognized: lost.length > 0 && unextracted === 0,
  }
})

const analysisSteps = computed<StepDefinition[]>(() => {
  const analyzed = Boolean(props.selectedDetail && props.errorAnalysis?.status === 'analyzed')
  return [
    {
      id: 'overview',
      title: '1. 本场失分概览与错因分布',
      subtitle: '总体失分 KPI 与错因占比',
      done: analyzed,
      prereqMet: analyzed,
      lockReason: '当前场次尚无已人工确认的失分小题明细，请先核对草稿或手工补录小题。',
    },
    {
      id: 'knowledge',
      title: '2. 失分考点排行与交叉诊断',
      subtitle: '校考失分 × 平时掌握对照',
      done: analyzed,
      prereqMet: analyzed,
      lockReason: '请先补充并确认失分小题明细。',
    },
    {
      id: 'history',
      title: '3. 同科历次顽固失分点对比',
      subtitle: '跨 ≥ 2 场校考重复失分',
      done: analyzed,
      prereqMet: analyzed,
      lockReason: '请先补充并确认失分小题明细。',
    },
    {
      id: 'reflection',
      title: '4. 失分题干与学生复盘',
      subtitle:
        props.lostConfirmedItems.length > 0
          ? `题干已确认 ${stemStats.value.confirmed}/${stemStats.value.totalLost}`
          : '查看学生复盘与留言',
      done: analyzed && stemStats.value.totalLost > 0 && stemStats.value.confirmed === stemStats.value.totalLost,
      prereqMet: analyzed,
      lockReason: '请先补充并确认失分小题明细。',
    },
  ]
})

async function loadDetail(examId: string) {
  emit('reload-detail', examId)
}


function goReflectionSync() {
  emit('switch-tab', 'scores', 'sync')
}

function startReturnReflection(it: SchoolExamItem) {
  returningItemId.value = it.id
  returnReasonInput.value = it.return_reason || '请进一步写明具体出错步骤与可执行的改进方法'
}

function cancelReturnReflection() {
  returningItemId.value = null
  returnReasonInput.value = ''
}

async function submitReturnReflection(it: SchoolExamItem) {
  if (!selectedDetail.value) return
  const reason = returnReasonInput.value.trim() || '请进一步写明具体出错步骤与可执行的改进方法'
  returningSaving.value = true
  try {
    await props.client.returnSchoolExamItemReflection(selectedDetail.value.id, it.id, reason)
    props.notify(`已将「${it.question_label}」退回学生端重写复盘。`, 'info')
    cancelReturnReflection()
    await emit('reload-detail', selectedDetail.value.id)
  } catch (e) {
    props.notify(describeError(e), 'error')
  } finally {
    returningSaving.value = false
  }
}


function goAnalysisAddItems() {
  emit('go-analysis-add-items')
}

function syncStemEditsFromDetail(detail: SchoolExamDetail) {
  const next: typeof stemEdits.value = {}
  for (const it of detail.items) {
    if (!it.confirmed_by_user || it.earned_points >= it.max_points) continue
    const prev = stemEdits.value[it.id]
    next[it.id] = {
      stemText: it.stem_text ?? '',
      studentAnswerText: it.student_answer_text ?? '',
      correctAnswerText: it.correct_answer_text ?? '',
      expanded: prev?.expanded ?? Boolean(it.stem_state === 'vision_draft' || it.stem_state === 'embedded_draft'),
      saving: false,
    }
  }
  stemEdits.value = next
}


async function extractStems() {
  if (!selectedDetail.value || extractingStems.value) return
  extractingStems.value = true
  const examId = selectedDetail.value.id
  const pendingLabels = lostConfirmedItems.value
    .filter(it => !it.stem_state)
    .map(it => formatQuestionLabelHeading(it.question_label))
  const totalTarget = pendingLabels.length || stemStats.value.unextracted
  let doneCount = 0
  let totalEmbedded = 0
  let totalVision = 0
  let totalNotFound = 0
  let unavailableReason: string | null = null

  stemExtractStatus.value = {
    active: true,
    total: totalTarget,
    done: 0,
    embedded: 0,
    vision: 0,
    notFound: 0,
    note: totalTarget > 0 ? `准备识别 ${totalTarget} 道失分题…` : '检查待识别题目…',
    errorReason: null,
  }

  try {
    while (true) {
      const nextLabels = pendingLabels.slice(doneCount, doneCount + 2)
      const batchHint = nextLabels.length > 0 ? `（正在识别：${nextLabels.join('、')}）` : ''
      extractStemProgress.value =
        totalTarget > 0 ? `正在识别 (${doneCount}/${totalTarget})…` : '正在识别…'
      if (stemExtractStatus.value) {
        stemExtractStatus.value.note =
          totalTarget > 0
            ? `已处理 ${doneCount} / ${totalTarget} 题${batchHint}`
            : '正在识别中…'
      }

      const res = await props.client.extractSchoolExamStems(examId, {
        maskStudentHeader: true,
        batchSize: 2,
      })
      if (res.requested === 0) {
        break
      }
      doneCount += res.requested
      totalEmbedded += res.embedded
      totalVision += res.vision
      totalNotFound += res.not_found
      if (res.ai_unavailable_reason) {
        unavailableReason = res.ai_unavailable_reason
      }
      const nextTotal = Math.max(totalTarget, doneCount + res.remaining_unextracted)
      if (stemExtractStatus.value) {
        stemExtractStatus.value.total = nextTotal
        stemExtractStatus.value.done = doneCount
        stemExtractStatus.value.embedded = totalEmbedded
        stemExtractStatus.value.vision = totalVision
        stemExtractStatus.value.notFound = totalNotFound
      }
      await loadDetail(examId)
      if (res.remaining_unextracted <= 0 || res.ai_unavailable_reason) {
        break
      }
    }

    if (doneCount === 0) {
      stemExtractStatus.value = null
      props.notify('本场失分题均已完成题干识别，无需重复解析。', 'info')
    } else if (unavailableReason) {
      const reasonText = describeError(new ApiError(503, unavailableReason))
      if (stemExtractStatus.value) {
        stemExtractStatus.value.active = false
        stemExtractStatus.value.note = `已从 PDF 文字层提取 ${totalEmbedded} 题，其余待识别题目已保留为待识别。`
        stemExtractStatus.value.errorReason = reasonText
      }
      props.notify(`已从 PDF 文字层提取 ${totalEmbedded} 题；视觉 AI 不可用：${reasonText}`, 'info')
    } else {
      if (stemExtractStatus.value) {
        stemExtractStatus.value.active = false
        stemExtractStatus.value.done = stemExtractStatus.value.total
        stemExtractStatus.value.note = `全部 ${doneCount} 题处理完成：文字层 ${totalEmbedded} 题、AI 识别 ${totalVision} 题、未识别到 ${totalNotFound} 题（可手动补录）。`
        stemExtractStatus.value.errorReason = null
      }
      props.notify(
        `已识别 ${totalEmbedded + totalVision} 题（文字层 ${totalEmbedded}、AI ${totalVision}，未识别到 ${totalNotFound}），请核对后确认。`,
        'success',
      )
    }
  } catch (e) {
    const reasonText = describeError(e)
    if (doneCount > 0) {
      await loadDetail(examId)
    }
    if (stemExtractStatus.value) {
      stemExtractStatus.value.active = false
      stemExtractStatus.value.note =
        doneCount > 0
          ? `前 ${doneCount} 题结果已保存，剩余题目未锁定，可点击「提取失分题题干与作答」继续。`
          : '本次未能完成识别，待识别题目已恢复，可重试或手动填写。'
      stemExtractStatus.value.errorReason = reasonText
    }
    props.notify(
      doneCount > 0
        ? `前 ${doneCount} 题已保存；后续批次中断：${reasonText}`
        : `识别失败：${reasonText}`,
      'error',
    )
  } finally {
    extractingStems.value = false
    extractStemProgress.value = ''
  }
}

async function saveItemStem(it: SchoolExamItem, confirm: boolean) {
  if (!selectedDetail.value) return
  const edit = stemEdits.value[it.id]
  if (!edit || edit.saving) return
  if (confirm && !edit.stemText.trim()) {
    props.notify(`请先填写「${it.question_label}」的题干内容后再确认。`, 'error')
    return
  }
  edit.saving = true
  try {
    await props.client.patchSchoolExamItemStem(selectedDetail.value.id, it.id, {
      stem_text: edit.stemText.trim() || null,
      student_answer_text: edit.studentAnswerText.trim() || null,
      ...(edit.correctAnswerText.trim() !== (it.correct_answer_text ?? '').trim() ? { correct_answer_text: edit.correctAnswerText.trim() || null } : {}),
      confirm,
    })
    props.notify(
      confirm ? `「${it.question_label}」题干已确认并同步至学生端。` : `已保存「${it.question_label}」题干草稿。`,
      'success',
    )
    await emit('reload-detail', selectedDetail.value.id)
  } catch (e) {
    props.notify(describeError(e), 'error')
  } finally {
    edit.saving = false
  }
}

async function toggleAdminCoachView(itemId: string) {
  if (!selectedDetail.value) return
  if (adminCoachOpenId.value === itemId) {
    adminCoachOpenId.value = null
    return
  }
  adminCoachOpenId.value = itemId
  if (adminCoachCache.value[itemId]) return
  adminCoachLoadingId.value = itemId
  try {
    const res = await props.client.getAdminSchoolExamItemCoach(selectedDetail.value.id, itemId)
    adminCoachCache.value = { ...adminCoachCache.value, [itemId]: res }
  } catch (e) {
    props.notify(describeError(e), 'error')
    adminCoachOpenId.value = null
  } finally {
    adminCoachLoadingId.value = null
  }
}

async function confirmAllStems() {
  if (!selectedDetail.value || confirmingAllStems.value) return
  confirmingAllStems.value = true
  try {
    const res = await props.client.confirmSchoolExamStems(selectedDetail.value.id)
    props.notify(`已批量确认 ${res.confirmed_count} 道失分题题干。`, 'success')
    await emit('reload-detail', selectedDetail.value.id)
  } catch (e) {
    props.notify(describeError(e), 'error')
  } finally {
    confirmingAllStems.value = false
  }
}

async function runDuplicateAuditPreview() {
  if (!selectedDetail.value) return
  try {
    const res = await props.client.auditDuplicatesSchoolExam(selectedDetail.value.id, { dry_run: true })
    props.notify(
      `重复草稿预检：可清理重复 ${res.duplicate_candidates} 条，父子题冲突 ${res.parent_child_conflict_count} 条，独立待核实 ${res.standalone_unconfirmed_count} 条`,
      'info',
    )
  } catch (e) {
    props.notify(describeError(e), 'error')
  }
}


watch(
  () => props.selectedDetail,
  detail => {
    if (detail) {
      syncStemEditsFromDetail(detail)
    } else {
      stemEdits.value = {}
    }
  },
  { immediate: true },
)

function resetLocalState() {
  stemExtractStatus.value = null
  extractStemProgress.value = ''
  adminCoachOpenId.value = null
  adminCoachCache.value = {}
}

defineExpose({ resetLocalState })
</script>

<template>
    <div
      id="exam-panel-analysis"
      role="tabpanel"
      aria-labelledby="exam-tab-analysis"
    >
      <StepFlowWorkspace
        :model-value="analysisStep"
        :steps="analysisSteps"
        :context="examContext"
        steps-aria-label="错误分析与复盘步骤"
        @update:model-value="id => (analysisStep = id as AnalysisStepId)"
      >
        <template #context-actions>
          <div v-if="exams && exams.length > 1" class="active-exam-switcher">
            <span class="muted tiny">快速切换：</span>
            <button
              v-for="ex in exams"
              :key="ex.id"
              type="button"
              :class="['mini-switch-btn', ex.id === selectedExamId ? 'selected' : '']"
              @click="selectExam(ex.id)"
            >
              {{ fmtExamMonth(ex.exam_date) }} ({{ fmtPoints(ex.earned_points) }}/{{ fmtPoints(ex.max_points) }})
            </button>
          </div>
        </template>

        <template #locked>
          <section v-if="!selectedDetail || !errorAnalysis" class="card" aria-label="错误分析与复盘">
            <div class="card-head">
              <h3>错误分析与复盘</h3>
              <span class="chip wait">前置未就绪</span>
            </div>
            <p class="muted">
              {{ loadingDetail ? '正在加载错误分析数据…' : '当前尚未选定学校考试，请先在「总分台账与建档」选定或新建场次。' }}
            </p>
            <div v-if="!loadingDetail" class="card-footer-flow">
              <button type="button" class="primary small" @click="emit('switch-tab', 'scores')">
                ← 前往第一阶段选定校考
              </button>
            </div>
          </section>

          <section v-else class="card" aria-label="错误分析数据状态说明">
            <div class="card-head">
              <div>
                <h3>本场错误分析 · {{ errorAnalysis.title }}</h3>
                <p class="card-sub">{{ errorAnalysis.diagnosis_summary }}</p>
              </div>
              <div class="card-head-tools">
                <HelpBubble compact title="错误分析口径说明" label="分析口径">
                  <p>严格遵守诚实诊断口径，绝不从试卷总分反推考点得分；{{ errorAnalysis.disclaimer }}</p>
                </HelpBubble>
                <span class="chip wait">
                  {{ errorAnalysis.status === 'insufficient_items' ? '待补充逐题失分明细' : '暂无失分记录' }}
                </span>
              </div>
            </div>
            <div class="exam-kpi-row">
              <div class="kpi-tile">
                <b>
                  {{
                    errorAnalysis.confirmed_by_user && errorAnalysis.overview.earned_points !== null && errorAnalysis.overview.max_points !== null
                      ? `${fmtPoints(errorAnalysis.overview.earned_points)} / ${fmtPoints(errorAnalysis.overview.max_points)}`
                      : '不足以判断'
                  }}
                </b>
                <span>卷面总分</span>
              </div>
              <div class="kpi-tile">
                <b>{{ errorAnalysis.overview.confirmed_item_count }} 题</b>
                <span>已核对小题明细</span>
              </div>
              <div class="kpi-tile wait">
                <b>{{ errorAnalysis.overview.unconfirmed_draft_count }} 题</b>
                <span>待核对明细</span>
              </div>
            </div>
            <div class="card-footer-flow">
              <button type="button" class="ghost small" @click="emit('switch-tab', 'papers')">
                查看原卷与明细核对
              </button>
              <button type="button" class="primary" @click="goAnalysisAddItems">
                前往补录失分小题
              </button>
            </div>
          </section>
        </template>

        <template #step-overview>
          <section v-if="errorAnalysis" class="card" aria-label="本场失分概览与错因分布">
            <div class="card-head">
              <div>
                <h3>本场失分概览与错因分布</h3>
                <p class="card-sub">{{ errorAnalysis.diagnosis_summary }}</p>
              </div>
              <div class="card-head-tools">
                <HelpBubble compact title="统计范围说明" label="口径说明">
                  <p>仅汇总已人工核对的逐题失分；未单独归类的失分小题保持如实标示。</p>
                  <p v-if="errorAnalysis.overview.unconfirmed_draft_count > 0">
                    另有 {{ errorAnalysis.overview.unconfirmed_draft_count }} 条自动提取待核对明细，确认后自动纳入统计。
                  </p>
                </HelpBubble>
                <span class="chip mid">
                  已归因 {{ errorAnalysis.overview.lost_item_count }} 题 · -{{ fmtPoints(errorAnalysis.overview.itemized_lost_points) }} 分
                </span>
              </div>
            </div>

            <div
              v-if="errorAnalysis.overview.unconfirmed_draft_count > 0"
              style="margin-bottom: 10px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap;"
            >
              <span class="chip wait">
                另有 {{ errorAnalysis.overview.unconfirmed_draft_count }} 条明细待核对
              </span>
              <button type="button" class="ghost small" @click="emit('switch-tab', 'papers', 'drafts')">
                去逐题核对
              </button>
            </div>

            <div class="exam-analysis-kpis">
              <div class="kpi-tile bad">
                <b>{{ errorAnalysis.overview.lost_item_count }} / {{ errorAnalysis.overview.confirmed_item_count }} 题</b>
                <span>已核对失分题 / 总核对题</span>
              </div>
              <div class="kpi-tile">
                <b>
                  -{{ fmtPoints(errorAnalysis.overview.itemized_lost_points) }}
                  <template v-if="errorAnalysis.overview.paper_lost_points !== null">
                    / -{{ fmtPoints(errorAnalysis.overview.paper_lost_points) }}
                  </template>
                  分
                </b>
                <span>
                  {{
                    errorAnalysis.overview.paper_lost_points !== null
                      ? '已归因失分 / 卷面总失分'
                      : '已归因失分（卷面总分待核对）'
                  }}
                </span>
              </div>
              <div class="kpi-tile wait">
                <b>
                  {{
                    errorAnalysis.overview.primary_error_category
                      ? getSchoolErrorCategoryLabel(errorAnalysis.overview.primary_error_category)
                      : '待标注'
                  }}
                </b>
                <span>首要错因类型</span>
              </div>
              <div class="kpi-tile">
                <b>{{ errorAnalysis.overview.primary_knowledge_name || '—' }}</b>
                <span>首要失分考点</span>
              </div>
            </div>

            <h4 class="sub-head" style="margin: 12px 0 8px;">各错因类型失分占比</h4>
            <ul class="error-cat-list" tabindex="0" aria-label="错因归类统计列表">
              <li v-for="cat in errorAnalysis.by_category" :key="cat.category" class="error-cat-row">
                <div class="error-cat-head">
                  <b>{{ getSchoolErrorCategoryLabel(cat.category) }}</b>
                  <span>
                    <b>-{{ fmtPoints(cat.lost_points) }} 分</b>
                    （占 {{ fmtPct(cat.share_of_itemized_loss) }} · {{ cat.item_count }} 题）
                  </span>
                </div>
                <div class="error-bar-track" aria-hidden="true">
                  <div
                    class="error-bar-fill"
                    :style="{ width: `${Math.max(4, Math.round(cat.share_of_itemized_loss * 100))}%` }"
                  />
                </div>
                <div class="muted tiny">
                  涉及题号：{{ cat.question_labels.join('、') }}
                  <button
                    v-if="cat.category === 'uncategorized'"
                    type="button"
                    class="link-btn"
                    @click="emit('switch-tab', 'items', 'list')"
                  >
                    前往补充错因标注
                  </button>
                </div>
              </li>
            </ul>

            <div class="card-footer-flow">
              <button type="button" class="ghost small" @click="emit('switch-tab', 'items', 'list')">
                ← 回第三阶段修改错因标注
              </button>
              <button type="button" class="primary small" @click="analysisStep = 'knowledge'">
                下一步：失分考点排行与交叉诊断 →
              </button>
            </div>
          </section>
        </template>

        <template #step-knowledge>
          <section v-if="errorAnalysis" class="card" aria-label="本场失分考点排行与交叉诊断">
            <div class="card-head">
              <div>
                <h3>本场失分考点排行与交叉诊断</h3>
                <p class="card-sub">
                  {{
                    errorAnalysis.has_taxonomy
                      ? '对比本次校考失分与日常练习独立首答表现'
                      : '道法科目无公共知识图谱，按手工主题归集复盘'
                  }}
                </p>
              </div>
              <span class="chip">
                {{ errorAnalysis.has_taxonomy ? '校考失分 × 平时掌握对照' : '主题失分排行' }}
              </span>
            </div>
            <ul class="attachment-list" tabindex="0" aria-label="本场失分考点排行列表">
              <li v-for="kn in errorAnalysis.by_knowledge" :key="kn.knowledge_id" class="attachment-row">
                <div class="attachment-main">
                  <b>{{ kn.knowledge_name }}</b>
                  <span class="chip bad">失 -{{ fmtPoints(kn.lost_points) }} 分</span>
                  <span class="chip subtle">占已归因 {{ fmtPct(kn.share_of_itemized_loss) }}</span>
                  <span
                    :class="['chip', DIAGNOSIS_TAG_META[kn.diagnosis_tag]?.tone || 'mid']"
                  >
                    {{ DIAGNOSIS_TAG_META[kn.diagnosis_tag]?.label || kn.diagnosis_tag }}
                  </span>
                </div>
                <div class="attachment-meta">
                  本场得分率 {{ fmtPct(kn.exam_observed_rate) }}（涉及 {{ kn.question_labels.join('、') }}）
                  <template v-if="errorAnalysis.has_taxonomy">
                    · 平时作答：{{ PRACTICE_STATUS_TEXT[kn.practice_status] || kn.practice_status }}
                    <template v-if="kn.practice_observed_rate !== null">
                      （{{ fmtPct(kn.practice_observed_rate) }} / {{ kn.practice_sample_size }} 题）
                    </template>
                  </template>
                  <template v-if="kn.categories.length > 0">
                    · 错因：{{ kn.categories.map(c => getSchoolErrorCategoryLabel(c)).join('、') }}
                  </template>
                </div>
                <p
                  v-for="(noteItem, idx) in kn.notes"
                  :key="`${kn.knowledge_id}-${idx}`"
                  class="item-error-note"
                >
                  {{ noteItem.question_label }} 复盘：{{ noteItem.note }}
                </p>
              </li>
            </ul>

            <h4 class="sub-head" style="margin: 14px 0 8px;">失分小题明细速览（点击可回明细页修改复盘）</h4>
            <ul class="attachment-list" tabindex="0" aria-label="失分小题明细列表">
              <li v-for="li in errorAnalysis.lost_items" :key="li.id" class="attachment-row">
                <div class="attachment-main">
                  <b>{{ li.question_label }}</b>
                  <span>{{ li.knowledge_name }}</span>
                  <span class="chip bad">-{{ fmtPoints(li.lost_points) }} 分</span>
                  <span :class="['chip', li.error_category ? 'mid' : 'wait']">
                    {{ getSchoolErrorCategoryLabel(li.error_category) }}
                  </span>
                  <button
                    type="button"
                    class="ghost small"
                    style="margin-left: auto;"
                    @click="jumpToEditItem(li.id)"
                  >
                    查看复盘与题干
                  </button>
                </div>
                <p v-if="li.error_note" class="item-error-note">
                  复盘备注：{{ li.error_note }}
                </p>
              </li>
            </ul>

            <div class="card-footer-flow">
              <button type="button" class="ghost small" @click="analysisStep = 'overview'">
                ← 上一步：本场失分概览
              </button>
              <button type="button" class="primary small" @click="analysisStep = 'history'">
                下一步：同科历次顽固失分点对比 →
              </button>
            </div>
          </section>
        </template>

        <template #step-history>
          <section v-if="errorAnalysis" class="card" aria-label="同科历次校考顽固失分点对比">
            <div class="card-head">
              <div>
                <h3>同科历次校考顽固失分点对比</h3>
                <p class="card-sub">
                  自动统计「{{ SCHOOL_SUBJECT_LABELS[stageSubjectFilter] }}」跨 ≥ 2 场已核对校考重复扣分的知识点
                </p>
              </div>
              <div class="card-head-tools">
                <HelpBubble compact title="校考数据诚实声明" label="诚实口径">
                  <p>{{ errorAnalysis.disclaimer }}</p>
                </HelpBubble>
                <span class="chip">
                  已统计 {{ errorAnalysis.history_summary.same_subject_exams_with_items }} / {{ errorAnalysis.history_summary.same_subject_exam_count }} 场含明细校考
                </span>
              </div>
            </div>
            <p v-if="errorAnalysis.recurring_knowledge.length === 0" class="muted">
              当前「{{ SCHOOL_SUBJECT_LABELS[stageSubjectFilter] }}」暂无跨 2 场以上重复失分的考点；连续多次录入逐题明细后，系统将自动识别顽固薄弱环节。
            </p>
            <ul v-else class="attachment-list" tabindex="0" aria-label="同科历次顽固失分考点列表">
              <li
                v-for="rk in errorAnalysis.recurring_knowledge"
                :key="rk.knowledge_id"
                class="attachment-row"
              >
                <div class="attachment-main">
                  <b>{{ rk.knowledge_name }}</b>
                  <span v-if="rk.repeat_in_current_exam" class="chip bad">本场再次失分</span>
                  <span class="chip wait">跨 {{ rk.exam_count }} 场共 {{ rk.total_item_count }} 题</span>
                  <span class="chip bad">累计失 -{{ fmtPoints(rk.total_lost_points) }} 分</span>
                </div>
                <div class="attachment-meta">
                  涉及场次：
                  {{
                    rk.exams
                      .map(ex => `${fmtExamMonth(ex.exam_date)} ${ex.title}（-${fmtPoints(ex.lost_points)} 分 / ${ex.item_count} 题）`)
                      .join('；')
                  }}
                </div>
              </li>
            </ul>

            <div class="card-footer-flow">
              <button type="button" class="ghost small" @click="analysisStep = 'knowledge'">
                ← 上一步：失分考点排行诊断
              </button>
              <button type="button" class="primary small" @click="analysisStep = 'reflection'">
                下一步：失分题干与学生复盘 →
              </button>
            </div>
          </section>
        </template>

        <template #step-reflection>
          <section v-if="errorAnalysis && selectedDetail" class="card" aria-label="失分题干与学生复盘">
            <div class="card-head">
              <div>
                <h3>失分题干与学生复盘</h3>
                <p class="card-sub">
                  集中抽取并确认失分题原题与学生作答（逐题仅 AI 识别一次），并查看学生复盘或留言退回。
                </p>
              </div>
              <div class="card-head-tools">
                <span class="chip">
                  题干已确认 {{ stemStats.confirmed }} / {{ stemStats.totalLost }}
                </span>
                <button
                  type="button"
                  class="primary small"
                  v-if="!selectedDetail.external_exam_id"
                  :disabled="extractingStems || stemStats.allRecognized || lostConfirmedItems.length === 0"
                  @click="extractStems"
                >
                  {{
                    extractingStems
                      ? extractStemProgress || '正在识别…'
                      : stemStats.allRecognized
                        ? '已全部识别'
                        : '提取失分题题干与作答（AI 识别）'
                  }}
                </button>
                <button
                  v-if="stemStats.draft > 0"
                  type="button"
                  class="ghost small"
                  :disabled="confirmingAllStems"
                  @click="confirmAllStems"
                >
                  {{ confirmingAllStems ? '确认中…' : `全部确认题干 (${stemStats.draft})` }}
                </button>
                <button type="button" class="ghost small" @click="runDuplicateAuditPreview">
                  重复草稿预检
                </button>
                <button type="button" class="ghost small" @click="goReflectionSync">
                  前往 K12100 复盘增量同步
                </button>
              </div>
            </div>

            <div
              v-if="stemExtractStatus"
              :class="[
                'stem-progress-panel',
                stemExtractStatus.errorReason ? 'has-error' : stemExtractStatus.active ? 'is-running' : 'is-done',
              ]"
              aria-live="polite"
            >
              <div class="stem-progress-head">
                <b>
                  {{
                    stemExtractStatus.errorReason
                      ? 'AI 识别中断'
                      : stemExtractStatus.active
                        ? '正在逐批识别失分题题干与作答'
                        : '本轮识别已完成'
                  }}
                </b>
                <span class="muted tiny">
                  {{ stemExtractStatus.done }} / {{ Math.max(stemExtractStatus.total, 1) }} 题
                  ({{ Math.min(100, Math.round((stemExtractStatus.done / Math.max(stemExtractStatus.total, 1)) * 100)) }}%)
                </span>
              </div>
              <div
                class="stem-progress-track"
                role="progressbar"
                :aria-valuenow="stemExtractStatus.done"
                :aria-valuemin="0"
                :aria-valuemax="Math.max(stemExtractStatus.total, 1)"
              >
                <div
                  class="stem-progress-fill"
                  :style="{
                    width: `${Math.min(100, Math.round((stemExtractStatus.done / Math.max(stemExtractStatus.total, 1)) * 100))}%`,
                  }"
                />
              </div>
              <p class="stem-progress-note">{{ stemExtractStatus.note }}</p>
              <p v-if="stemExtractStatus.errorReason" class="stem-progress-error" role="alert">
                失败原因：{{ stemExtractStatus.errorReason }}
              </p>
            </div>

            <p v-if="lostConfirmedItems.length === 0" class="muted">
              当前场次暂无已确认的失分题。
            </p>
            <ul v-else class="attachment-list" tabindex="0" aria-label="失分题干与学生复盘列表">
              <li v-for="it in lostConfirmedItems" :key="it.id" class="attachment-row admin-reflection-item-card">
                <div class="admin-reflection-block-row">
                  <b>{{ formatQuestionLabelHeading(it.question_label) }}</b>
                  <span class="chip bad">失 -{{ fmtPoints(it.max_points - it.earned_points) }} 分</span>
                </div>
                <div class="admin-reflection-block-row">
                  <span class="muted tiny">考点：</span>
                  <span>{{ displayKnowledgeName(it) }}</span>
                </div>
                <div class="admin-reflection-block-row">
                  <span :class="['chip', it.error_category ? 'mid' : 'wait']">
                    {{ getSchoolErrorCategoryLabel(it.error_category) }}
                  </span>
                  <span
                    :class="[
                      'chip',
                      it.reflection_status === 'completed'
                        ? 'good'
                        : it.reflection_status === 'needs_revision'
                          ? 'bad'
                          : 'wait',
                    ]"
                  >
                    {{
                      it.reflection_status === 'completed'
                        ? '学生已复盘'
                        : it.reflection_status === 'needs_revision'
                          ? '已退回重写'
                          : '待学生复盘'
                    }}
                  </span>
                  <span :class="['chip', stemStateLabel(it.stem_state).tone]">
                    {{ stemStateLabel(it.stem_state).text }}
                  </span>
                </div>


                <div
                  v-if="it.stuck_point || it.fix_strategy || it.error_note || it.return_reason"
                  class="admin-reflection-readonly"
                >
                  <div v-if="it.return_reason" class="admin-reflection-field">
                    <span class="admin-reflection-field-label" style="color: var(--red);">退回重写要求</span>
                    <p class="item-error-note" style="color: var(--red);">{{ it.return_reason }}</p>
                  </div>
                  <div v-if="it.stuck_point" class="admin-reflection-field">
                    <span class="admin-reflection-field-label">失分卡点</span>
                    <p class="item-error-note">{{ it.stuck_point }}</p>
                  </div>
                  <div v-if="it.fix_strategy" class="admin-reflection-field">
                    <span class="admin-reflection-field-label">改进对策</span>
                    <p class="item-error-note">{{ it.fix_strategy }}</p>
                  </div>
                  <div v-else-if="it.error_note && !it.stuck_point" class="admin-reflection-field">
                    <span class="admin-reflection-field-label">复盘备注</span>
                    <p class="item-error-note">{{ it.error_note }}</p>
                  </div>
                </div>


                <div v-if="stemEdits[it.id]" class="stem-editor-box">
                  <div class="attachment-actions" style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center;">
                    <button
                      type="button"
                      class="ghost small"
                      @click="stemEdits[it.id].expanded = !stemEdits[it.id].expanded"
                    >
                      {{ stemEdits[it.id].expanded ? '收起原题与作答' : '编辑 / 确认原题与作答' }}
                    </button>
                    <button
                      v-if="it.reflection_status === 'completed' || it.error_note"
                      type="button"
                      class="ghost small"
                      @click="returningItemId === it.id ? cancelReturnReflection() : startReturnReflection(it)"
                    >
                      {{ returningItemId === it.id ? '收起退回框' : '退回重写' }}
                    </button>
                    <button
                      v-if="(it.coach_turn_count ?? 0) > 0"
                      type="button"
                      class="ghost small"
                      @click="toggleAdminCoachView(it.id)"
                    >
                      {{
                        adminCoachOpenId === it.id
                          ? '收起书童对话'
                          : `查看书童对话过程（${it.coach_turn_count} 条）`
                      }}
                    </button>
                  </div>

                  <div v-if="adminCoachOpenId === it.id" class="admin-coach-readonly" style="margin-top: 8px;">
                    <p v-if="adminCoachLoadingId === it.id" class="muted tiny" style="margin: 0;">
                      正在加载学生与书童的复盘对话记录…
                    </p>
                    <template v-else-if="adminCoachCache[it.id]?.turns.length">
                      <div
                        v-for="t in adminCoachCache[it.id].turns"
                        :key="t.id"
                        :class="['admin-coach-turn', t.role === 'assistant' ? 'is-ai' : 'is-stu']"
                      >
                        <span class="admin-reflection-field-label">
                          {{ t.role === 'assistant' ? '我的书童' : '学生' }}
                        </span>
                        <p class="item-error-note"><RichText :text="t.content" /></p>
                      </div>
                    </template>
                    <p v-else class="muted tiny" style="margin: 0;">暂无对话记录。</p>
                  </div>

                  <div v-if="stemEdits[it.id].expanded" class="inline-analysis-editor" style="margin-top: 8px;">
                    <div class="admin-grid">
                      <label style="grid-column: 1 / -1;">
                        {{ it.question_label }} 原题题干（支持 $...$ 公式）
                        <textarea
                          v-model="stemEdits[it.id].stemText"
                          rows="3"
                          maxlength="800"
                          :aria-label="`${it.question_label} 原题题干`"
                          placeholder="可人工补录或修正原题题干（仅确认后对学生可见）"
                        />
                      </label>
                      <div v-if="stemEdits[it.id].stemText.trim()" class="stem-preview-box" style="grid-column: 1 / -1;">
                        <span class="muted tiny">公式预览：</span>
                        <RichText :text="stemEdits[it.id].stemText" />
                      </div>
                      <label style="grid-column: 1 / -1;">
                        {{ it.question_label }} 学生当时作答（可选）
                        <textarea
                          v-model="stemEdits[it.id].studentAnswerText"
                          rows="2"
                          maxlength="400"
                          :aria-label="`${it.question_label} 学生当时作答`"
                          placeholder="选填：学生在答题卡上的作答过程或答案"
                        />
                      </label>
                      <label style="grid-column: 1 / -1;">
                        {{ it.question_label }} 正确答案（核实后填写）
                        <textarea v-model="stemEdits[it.id].correctAnswerText" rows="3"
                          :aria-label="`${it.question_label} 正确答案`"
                          placeholder="仅填写已核实答案；未知则留空" />
                      </label>
                    </div>
                    <div style="display: flex; gap: 8px; margin-top: 8px; flex-wrap: wrap;">
                      <button
                        type="button"
                        class="primary small"
                        :disabled="stemEdits[it.id].saving"
                        @click="saveItemStem(it, true)"
                      >
                        {{ stemEdits[it.id].saving ? '保存中…' : it.stem_state === 'confirmed' ? '保存修改' : '确认题干' }}
                      </button>
                      <button
                        v-if="it.stem_state !== 'confirmed'"
                        type="button"
                        class="ghost small"
                        :disabled="stemEdits[it.id].saving"
                        @click="saveItemStem(it, false)"
                      >
                        暂存草稿
                      </button>
                    </div>
                  </div>
                </div>


                <div v-if="returningItemId === it.id" class="inline-analysis-editor" style="margin-top: 8px;">
                  <div class="admin-grid">
                    <label style="grid-column: 1 / -1;">
                      退回学生重写原因
                      <input
                        v-model="returnReasonInput"
                        :aria-label="`${it.question_label} 退回重写原因`"
                        maxlength="200"
                        placeholder="说明学生复盘哪里过于笼统、需要补充什么细节"
                      />
                    </label>
                  </div>
                  <div style="display: flex; gap: 8px; margin-top: 8px;">
                    <button
                      type="button"
                      class="primary small"
                      :disabled="returningSaving"
                      @click="submitReturnReflection(it)"
                    >
                      {{ returningSaving ? '退回中…' : '确认退回重写' }}
                    </button>
                    <button type="button" class="ghost small" @click="cancelReturnReflection">
                      取消
                    </button>
                  </div>
                </div>
              </li>
            </ul>

            <div class="card-footer-flow">
              <button type="button" class="ghost small" @click="analysisStep = 'history'">
                ← 上一步：历次顽固失分点
              </button>
            </div>
          </section>
        </template>
      </StepFlowWorkspace>
    </div>
</template>
