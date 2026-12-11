<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  describeError,
  SCHOOL_SUBJECT_LABELS,
  type ApiClient,
  type SchoolExam,
  type SchoolExamDetail,
  type SchoolExamErrorAnalysis,
  type SchoolExamRanksPayload,
  type SchoolSubject,
} from '../../api'
import { EXAM_NOTE, fmtPoints } from '../../copy'
import { getSubjectKnowledgeOptions } from '../../config/knowledge'
import {
  compareQuestionLabel,
  inferSchoolExamItemSubject,
  summarizeSchoolExamItemScores,
} from '../../examSync'
import HelpBubble from '../HelpBubble.vue'
import ComparisonReviewPanel from './ComparisonReviewPanel.vue'
import StageTabStrip from './StageTabStrip.vue'
import SchoolExamScoreStage from './SchoolExamScoreStage.vue'
import SchoolExamPapersStage from './SchoolExamPapersStage.vue'
import SchoolExamItemsStage from './SchoolExamItemsStage.vue'
import SchoolExamAnalysisStage from './SchoolExamAnalysisStage.vue'
import type { StageGroup, StepFlowContext } from './stepFlow'
import {
  PARSEABLE_MEDIA_TYPES,
  type AnalysisStepId,
  type ExamTabId,
  type ItemStepId,
  type Notify,
  type PaperStepId,
  type ScoreStepId,
} from './schoolExamCardHelpers'

export type { ExamTabId }

const props = defineProps<{
  client: ApiClient
  subject: SchoolSubject
  notify: Notify
  initialExamId?: string
  initialTab?: ExamTabId
  initialScoreStep?: ScoreStepId
  initialReportId?: string | null
  initialPairKey?: string | null
}>()

const emit = defineEmits<{
  (e: 'select-subject', subject: SchoolSubject, examId?: string, tab?: 'scores' | 'papers' | 'items'): void
}>()

const scoreStageRef = ref<InstanceType<typeof SchoolExamScoreStage> | null>(null)
const papersStageRef = ref<InstanceType<typeof SchoolExamPapersStage> | null>(null)
const analysisStageRef = ref<InstanceType<typeof SchoolExamAnalysisStage> | null>(null)

const exams = ref<SchoolExam[] | null>(null)
const selectedExamId = ref<string | null>(null)
const selectedDetail = ref<SchoolExamDetail | null>(null)
const selectedRanks = ref<SchoolExamRanksPayload | null>(null)
const errorAnalysis = ref<SchoolExamErrorAnalysis | null>(null)
const loadingDetail = ref(false)
const activeTab = ref<ExamTabId>(props.initialTab ?? 'scores')
const scoreStep = ref<ScoreStepId>(props.initialScoreStep ?? 'pick')
const paperStep = ref<PaperStepId>('parse')
const itemStep = ref<ItemStepId>('list')
const analysisStep = ref<AnalysisStepId>('overview')

const autoAssociatingDrafts = ref(false)
const autoAssociatedExamIds = ref<Set<string>>(new Set())

const subjectKnowledgeOptions = computed(() => {
  const seenLabels = new Set<string>()
  return getSubjectKnowledgeOptions(props.subject, true).filter(opt => {
    if (seenLabels.has(opt.label)) return false
    seenLabels.add(opt.label)
    return true
  })
})



const parseableAttachments = computed(
  () => selectedDetail.value?.attachments.filter(a => PARSEABLE_MEDIA_TYPES.has(a.media_type)) ?? []
)

const examPaperAttachments = computed(
  () =>
    selectedDetail.value?.attachments.filter(
      a => a.category !== 'answer_sheet' && !/答题卡|答题纸|answer.?card/i.test(a.filename),
    ) ?? [],
)
const answerCardAttachments = computed(
  () => parseableAttachments.value.filter(a => /答题卡|答题纸|answer.?card/i.test(a.filename)),
)
const hasAnswerCard = computed(() => answerCardAttachments.value.length > 0)
const unconfirmedDrafts = computed(() => {
  const detail = selectedDetail.value
  const list = detail?.items.filter(it => !it.confirmed_by_user) ?? []
  const filtered =
    detail?.subject === 'all'
      ? list.filter(it => {
          const subj = inferSchoolExamItemSubject(it)
          return subj === null || subj === props.subject
        })
      : list
  return [...filtered].sort((x, y) => compareQuestionLabel(x.question_label, y.question_label))
})
const stageSubjectFilter = computed<SchoolSubject>(() => props.subject)

const confirmedItems = computed(() => {
  const detail = selectedDetail.value
  const list = detail?.items.filter(it => it.confirmed_by_user) ?? []
  const filtered =
    detail?.subject === 'all'
      ? list.filter(it => inferSchoolExamItemSubject(it) === props.subject)
      : list
  return [...filtered].sort((x, y) => compareQuestionLabel(x.question_label, y.question_label))
})
const lostConfirmedItems = computed(() =>
  confirmedItems.value.filter(it => !it.scope_excluded && it.earned_points < it.max_points),
)

const currentSubjectPaperTotals = computed(() => {
  const detail = selectedDetail.value
  if (!detail || detail.subject !== 'all') return undefined
  const ana = errorAnalysis.value
  if (!ana || ana.exam_id !== detail.id || ana.subject !== props.subject || ana.overview.earned_points === null || ana.overview.max_points === null) return undefined
  return {
    earned_points: ana.overview.earned_points,
    max_points: ana.overview.max_points,
    confirmed_by_user: ana.confirmed_by_user,
  }
})
const scoreSummary = computed(() =>
  summarizeSchoolExamItemScores(
    selectedDetail.value,
    selectedDetail.value?.subject === 'all' ? props.subject : undefined,
    currentSubjectPaperTotals.value ?? undefined,
  ),
)
const verifiedExamsCount = computed(
  () => (exams.value ?? []).filter(e => e.confirmed_by_user).length,
)
const pendingExamsCount = computed(
  () => (exams.value ?? []).filter(e => !e.confirmed_by_user).length,
)

const selectedExamSummary = computed(
  () => exams.value?.find(e => e.id === selectedExamId.value) ?? null,
)

const examStageGroups = computed<StageGroup[]>(() => {
  const listCount = exams.value?.length ?? 0
  const ex = selectedDetail.value ?? selectedExamSummary.value
  const scoreBadge = ex ? (ex.confirmed_by_user ? '已核对' : '待补总分') : `${listCount} 场`
  const draftCount = unconfirmedDrafts.value.length
  const paperDraftBadge = draftCount > 0
    ? `${draftCount} 待核对`
    : selectedDetail.value
      ? `${selectedDetail.value.attachments.length} 份`
      : '原卷'
  const confirmedBadge = selectedDetail.value ? `${confirmedItems.value.length} 条` : '明细'
  const analysisBadge =
    errorAnalysis.value?.status === 'analyzed'
      ? `失分 ${errorAnalysis.value.overview.lost_item_count} 题`
      : errorAnalysis.value?.status === 'no_errors_recorded'
        ? '无失分'
        : '待录明细'
  const analysisWait = Boolean(
    errorAnalysis.value?.status === 'analyzed' &&
      (errorAnalysis.value.overview.uncategorized_item_count > 0 ||
        errorAnalysis.value.recurring_knowledge.some(r => r.repeat_in_current_exam)),
  )

  return [
    {
      id: 'exam-stage-1',
      title: '第一阶段 · 建档与材料',
      tabs: [
        {
          id: 'scores',
          title: '总分台账与建档',
          badge: scoreBadge,
          wait: Boolean(ex && !ex.confirmed_by_user),
          done: Boolean(ex?.confirmed_by_user),
        },
      ],
    },
    {
      id: 'exam-stage-2',
      title: '第二阶段 · 明细提取与核对',
      tabs: [
        {
          id: 'papers',
          title: '原卷提取与明细核对',
          badge: paperDraftBadge,
          wait: draftCount > 0,
          done: Boolean(selectedDetail.value && draftCount === 0 && confirmedItems.value.length > 0),
        },
      ],
    },
    {
      id: 'exam-stage-3',
      title: '第三阶段 · 明细查漏',
      tabs: [
        {
          id: 'items',
          title: '已核对明细与补录',
          badge: confirmedBadge,
          done: confirmedItems.value.length > 0,
        },
      ],
    },
    {
      id: 'exam-stage-4',
      title: '第四阶段 · 诊断终点',
      tabs: [
        {
          id: 'analysis',
          title: '错误分析与复盘',
          badge: analysisBadge,
          wait: analysisWait,
          done: errorAnalysis.value?.status === 'analyzed',
        },
      ],
    },
    {
      id: 'exam-stage-5',
      title: '第五阶段 · 可比性审核',
      tabs: [
        {
          id: 'compare',
          title: '九维可比性审核',
          badge: '九维核实',
        },
      ],
    },
  ]
})


const examContext = computed<StepFlowContext | null>(() => {
  if (!selectedDetail.value) return null
  const subjTotals = currentSubjectPaperTotals.value
  if (selectedDetail.value.subject === 'all' && subjTotals) {
    return {
      eyebrow: `当前场次 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
      title: selectedDetail.value.title,
      statusText: `${fmtPoints(subjTotals.earned_points)} / ${fmtPoints(subjTotals.max_points)} · ${subjTotals.confirmed_by_user ? '已核对' : '未核对'}`,
      statusTone: subjTotals.confirmed_by_user ? 'good' : 'wait',
    }
  }
  return {
    eyebrow: '当前场次',
    title: selectedDetail.value.title,
    statusText: `${fmtPoints(selectedDetail.value.earned_points)} / ${fmtPoints(selectedDetail.value.max_points)} · ${selectedDetail.value.confirmed_by_user ? '已核对' : '未核对'}`,
    statusTone: selectedDetail.value.confirmed_by_user ? 'good' : 'wait',
  }
})

async function loadDetail(examId: string) {
  loadingDetail.value = true
  try {
    const [detail, analysis, ranks] = await Promise.all([
      props.client.schoolExamDetail(examId),
      props.client.schoolExamErrorAnalysis(examId, stageSubjectFilter.value),
      typeof props.client.schoolExamRanks === 'function'
        ? props.client.schoolExamRanks(examId).catch(() => null)
        : Promise.resolve(null),
    ])
    selectedDetail.value = detail
    errorAnalysis.value = analysis
    selectedRanks.value = ranks
  } catch (e) {
    selectedDetail.value = null
    errorAnalysis.value = null
    selectedRanks.value = null
    props.notify(describeError(e), 'error')
  } finally {
    loadingDetail.value = false
  }
}

function examNeedsAutoAssociate(detail: SchoolExamDetail | null): boolean {
  if (!detail) return false
  const hasAttachments = Array.isArray(detail.attachments) && detail.attachments.length > 0
  return detail.items.some(
    it =>
      !it.confirmed_by_user &&
      (!it.knowledge_id ||
        it.knowledge_id === 'unmapped' ||
        !it.draft_knowledge_candidates ||
        it.draft_knowledge_candidates.length < 3 ||
        (hasAttachments && it.draft_confidence === 'type_inferred')),
  )
}

async function runAutoAssociateDrafts(options?: { overwrite?: boolean; silent?: boolean }) {
  if (!selectedDetail.value || autoAssociatingDrafts.value) return
  if (typeof props.client.autoAssociateSchoolExamItems !== 'function') return
  const examId = selectedDetail.value.id
  autoAssociatingDrafts.value = true
  try {
    const res = await props.client.autoAssociateSchoolExamItems(examId, {
      useAi: true,
      overwriteExisting: options?.overwrite ?? false,
    })
    if (res.updated > 0) {
      await loadDetail(examId)
      if (!options?.silent) {
        props.notify(`已自动补全 ${res.updated} 道明细的候选考点与初始关联（待人工核对后入账）。`, 'success')
      }
    } else if (!options?.silent) {
      props.notify('全部待核明细均已具备 3 个候选考点与初始关联。', 'info')
    }
  } catch (e) {
    if (!options?.silent) {
      props.notify(describeError(e), 'error')
    }
  } finally {
    autoAssociatingDrafts.value = false
  }
}

watch(
  [() => activeTab.value, () => paperStep.value, () => selectedDetail.value?.id],
  ([tab, step, examId]) => {
    if (tab !== 'papers' || step !== 'drafts' || !examId || !selectedDetail.value) return
    if (autoAssociatedExamIds.value.has(examId)) return
    if (!examNeedsAutoAssociate(selectedDetail.value)) return
    const nextSet = new Set(autoAssociatedExamIds.value)
    nextSet.add(examId)
    autoAssociatedExamIds.value = nextSet
    void runAutoAssociateDrafts({ overwrite: false, silent: true })
  },
)

async function refreshExams(preferId?: string, advanceToUpload = false) {
  try {
    const list = await props.client.schoolExams(props.subject)
    exams.value = list
    const targetId =
      preferId && list.some(e => e.id === preferId)
        ? preferId
        : selectedExamId.value && list.some(e => e.id === selectedExamId.value)
          ? selectedExamId.value
          : (list[0]?.id ?? null)
    selectedExamId.value = targetId
    if (targetId) {
      await loadDetail(targetId)
      if (advanceToUpload && preferId && preferId === targetId && activeTab.value === 'scores' && selectedDetail.value?.id === preferId) {
        scoreStep.value = 'upload'
      }
    } else {
      selectedDetail.value = null
      errorAnalysis.value = null
    }
  } catch {
    exams.value = null
    selectedExamId.value = null
    selectedDetail.value = null
    errorAnalysis.value = null
  }
}


function resetTransientSubjectState() {
  autoAssociatedExamIds.value = new Set()
  scoreStageRef.value?.resetLocalState()
  papersStageRef.value?.resetLocalState()
  analysisStageRef.value?.resetLocalState()
}

watch(
  () => props.client,
  () => {
    scoreStep.value = props.initialScoreStep ?? 'pick'
    paperStep.value = 'parse'
    itemStep.value = 'list'
    analysisStep.value = 'overview'
    resetTransientSubjectState()
    void refreshExams(props.initialExamId)
  },
  { immediate: true },
)

watch(
  () => props.subject,
  () => {
    resetTransientSubjectState()
    void refreshExams(selectedExamId.value ?? props.initialExamId)
  },
)

watch(
  () => [props.initialExamId, props.initialTab, props.initialScoreStep] as const,
  ([eid, tab, sStep]) => {
    if (eid) void selectExam(eid)
    if (tab) activeTab.value = tab
    if (sStep) scoreStep.value = sStep
  },
)

async function selectExam(examId: string) {
  selectedExamId.value = examId
  await loadDetail(examId)
}

function goReflectionSync() {
  activeTab.value = 'scores'
  scoreStep.value = 'sync'
}

async function openExamFromSync(examId: string, tab: 'scores' | 'papers' | 'items' | 'analysis') {
  if (examId) {
    await selectExam(examId)
    const targetSubject = selectedDetail.value?.subject
    if (targetSubject && targetSubject !== 'all' && targetSubject !== props.subject) {
      const safeTab: 'scores' | 'papers' | 'items' = tab === 'analysis' ? 'items' : tab
      emit('select-subject', targetSubject, examId, safeTab)
      return
    }
  }
  activeTab.value = tab
  if (tab === 'analysis') analysisStep.value = 'reflection'
  if (tab === 'papers' && unconfirmedDrafts.value.length > 0) {
    paperStep.value = 'drafts'
  } else if (tab === 'scores' && selectedDetail.value) {
    scoreStep.value = 'upload'
  }
}

function goAnalysisAddItems() {
  activeTab.value = 'items'
  itemStep.value = 'add'
}

function enterPapersStage() {
  activeTab.value = 'papers'
  if (unconfirmedDrafts.value.length > 0 && parseableAttachments.value.length === 0) {
    paperStep.value = 'drafts'
  } else if (parseableAttachments.value.length > 0 && unconfirmedDrafts.value.length === 0) {
    paperStep.value = 'parse'
  } else if (unconfirmedDrafts.value.length > 0) {
    paperStep.value = 'drafts'
  } else {
    paperStep.value = 'parse'
  }
}

watch(
  () => activeTab.value,
  tab => {
    if (tab === 'papers' && unconfirmedDrafts.value.length > 0 && parseableAttachments.value.length === 0) {
      paperStep.value = 'drafts'
    }
  },
)

function handleSwitchTab(tab: 'scores' | 'papers' | 'items' | 'analysis', step?: string) {
  activeTab.value = tab
  if (tab === 'scores' && step) scoreStep.value = step as ScoreStepId
  if (tab === 'papers' && step) paperStep.value = step as PaperStepId
  if (tab === 'items' && step) itemStep.value = step as ItemStepId
  if (tab === 'analysis' && step) analysisStep.value = step as AnalysisStepId
}

async function handleSyncPapersImported(examId: string) {
  await refreshExams(examId || undefined)
}
</script>

<template>
  <section class="exam-workspace admin-workspace" aria-label="学校考试总分">
    <div class="slim-tool-bar" role="region" aria-label="学校考试工作台总览">
      <div class="slim-tool-main">
        <div class="slim-tool-title-row">
          <h2>{{ SCHOOL_SUBJECT_LABELS[subject] }}学校考试工作台</h2>
          <div class="status-badges-row status-banner" role="region" aria-label="学校考试状态统计">
            <span class="badge pending">待核对: {{ pendingExamsCount }}</span>
            <span class="badge approved">已核对: {{ verifiedExamsCount }}</span>
            <span class="badge total">场次总数: {{ exams?.length ?? 0 }}</span>
            <span :class="['badge', unconfirmedDrafts.length > 0 ? 'pending' : 'clauses']">
              待核明细: {{ unconfirmedDrafts.length }} 题
            </span>
          </div>
        </div>
        <div class="sub-head">
          <span>当前科目：{{ SCHOOL_SUBJECT_LABELS[subject] }} · 私人校卷原卷与答题卡加密隔离保存，绝不进入公开题库</span>
          <span
            v-if="(exams?.length ?? 0) > 0 && pendingExamsCount === 0 && unconfirmedDrafts.length === 0"
            class="audit-note audit-ok"
          >
            当前科目已录场次均已完成人工核对，且无待核对明细。
          </span>
          <span v-else-if="unconfirmedDrafts.length > 0" class="audit-note">
            当前场次尚有 {{ unconfirmedDrafts.length }} 条待核对明细等待人工确认。
          </span>
          <span v-else-if="pendingExamsCount > 0" class="audit-note">
            尚有 {{ pendingExamsCount }} 场考试待核对实得总分或确认锁定。
          </span>
        </div>
      </div>

      <div class="slim-tool-actions">
        <HelpBubble compact title="校考录入说明" label="校考录入说明">
          <ul>
            <li>
              <strong>总分口径：</strong>由家长或管理员依据纸质答卷如实录入；<b>{{ EXAM_NOTE }}</b>
            </li>
            <li>
              <strong>先归档后补分：</strong>若仅先留存空白原卷与学生答题卡，可取消勾选人工核对；成绩公布后再补充实得总分并确认锁定。
            </li>
            <li>
              <strong>隐私与题库隔离：</strong>私人校卷原卷与学生答题卡仅在私有存储加密隔离保存，不提供公开下载入口，绝不进入公开题库或学生练习流。
            </li>
          </ul>
        </HelpBubble>
        <button type="button" class="ghost small" @click="refreshExams()">
          刷新
        </button>
      </div>
    </div>

    <StageTabStrip
      :model-value="activeTab"
      :groups="examStageGroups"
      region-label="学校考试阶段工作区"
      id-prefix="exam"
      @update:model-value="id => (activeTab = id as ExamTabId)"
    />

    <datalist :id="`school-exam-knowledge-list-${subject}`">
      <option v-for="opt in subjectKnowledgeOptions" :key="opt.code" :value="opt.label" />
    </datalist>

    <SchoolExamScoreStage
      v-if="activeTab === 'scores'"
      ref="scoreStageRef"
      :client="client"
      :subject="subject"
      :notify="notify"
      :exams="exams"
      :selected-exam-id="selectedExamId"
      :selected-detail="selectedDetail"
      :selected-ranks="selectedRanks"
      :exam-paper-attachments="examPaperAttachments"
      :loading-detail="loadingDetail"
      :exam-context="examContext"
      :score-summary="scoreSummary"
      :current-subject-paper-totals="currentSubjectPaperTotals"
      :score-step="scoreStep"
      :initial-report-id="initialReportId"
      :initial-pair-key="initialPairKey"
      :reload-detail-fn="loadDetail"
      :refresh-exams-fn="refreshExams"
      @update:score-step="step => (scoreStep = step)"
      @refresh-exams="(preferId, adv) => refreshExams(preferId, adv)"
      @select-exam="eid => selectExam(eid)"
      @reload-detail="eid => loadDetail(eid)"
      @enter-papers-stage="enterPapersStage"
      @open-exam-from-sync="(eid, tab) => openExamFromSync(eid, tab)"
      @sync-papers-imported="eid => handleSyncPapersImported(eid)"
    />

    <SchoolExamPapersStage
      v-else-if="activeTab === 'papers'"
      ref="papersStageRef"
      :client="client"
      :subject="subject"
      :notify="notify"
      :exams="exams"
      :selected-exam-id="selectedExamId"
      :selected-detail="selectedDetail"
      :exam-context="examContext"
      :parseable-attachments="parseableAttachments"
      :has-answer-card="hasAnswerCard"
      :unconfirmed-drafts="unconfirmedDrafts"
      :confirmed-items="confirmedItems"
      :subject-knowledge-options="subjectKnowledgeOptions"
      :loading-detail="loadingDetail"
      :score-summary="scoreSummary"
      :current-subject-paper-totals="currentSubjectPaperTotals"
      :paper-step="paperStep"
      :auto-associating-drafts="autoAssociatingDrafts"
      :reload-detail-fn="loadDetail"
      @update:paper-step="step => (paperStep = step)"
      @reload-detail="eid => loadDetail(eid)"
      @select-exam="eid => selectExam(eid)"
      @go-reflection-sync="goReflectionSync"
      @run-auto-associate="opts => runAutoAssociateDrafts(opts)"
      @switch-tab="(tab, step) => handleSwitchTab(tab, step)"
    />

    <SchoolExamItemsStage
      v-else-if="activeTab === 'items'"
      :unconfirmed-drafts="unconfirmedDrafts"
      :client="client"
      :subject="subject"
      :notify="notify"
      :exams="exams"
      :selected-exam-id="selectedExamId"
      :selected-detail="selectedDetail"
      :exam-context="examContext"
      :confirmed-items="confirmedItems"
      :subject-knowledge-options="subjectKnowledgeOptions"
      :loading-detail="loadingDetail"
      :item-step="itemStep"
      @update:item-step="step => (itemStep = step)"
      @reload-detail="eid => loadDetail(eid)"
      @select-exam="eid => selectExam(eid)"
      @switch-tab="(tab, step) => handleSwitchTab(tab, step)"
    />

    <SchoolExamAnalysisStage
      v-else-if="activeTab === 'analysis'"
      ref="analysisStageRef"
      :client="client"
      :subject="subject"
      :notify="notify"
      :exams="exams"
      :selected-exam-id="selectedExamId"
      :selected-detail="selectedDetail"
      :error-analysis="errorAnalysis"
      :exam-context="examContext"
      :lost-confirmed-items="lostConfirmedItems"
      :answer-card-attachments="answerCardAttachments"
      :has-answer-card="hasAnswerCard"
      :loading-detail="loadingDetail"
      :analysis-step="analysisStep"
      @update:analysis-step="step => (analysisStep = step)"
      @reload-detail="eid => loadDetail(eid)"
      @select-exam="eid => selectExam(eid)"
      @go-analysis-add-items="goAnalysisAddItems"
      @switch-tab="(tab, step) => handleSwitchTab(tab, step)"
    />

    <ComparisonReviewPanel
      v-else-if="activeTab === 'compare'"
      :client="client"
      :subject="subject"
      :initial-pair-key="initialPairKey"
    />
  </section>
</template>
