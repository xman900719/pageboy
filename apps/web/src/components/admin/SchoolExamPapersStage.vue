<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import {
  describeError,
  type ApiClient,
  type SchoolErrorCategory,
  type SchoolExam,
  type SchoolExamDetail,
  type SchoolExamItem,
  type SchoolPaperAttachment,
  type SchoolSubject,
} from '../../api'
import { fmtPoints } from '../../copy'
import {
  getKnowledgeLabel,
  getMediaTypeLabel,
  resolveKnowledgeCodeInput,
} from '../../config/knowledge'
import {
  formatQuestionLabelHeading,
  isSchoolItemFullScore,
  parseDraftBasisTags,
  summarizeSchoolExamItemScores,
} from '../../examSync'
import HelpBubble from '../HelpBubble.vue'
import StepFlowWorkspace from './StepFlowWorkspace.vue'
import type { StepDefinition, StepFlowContext } from './stepFlow'
import {
  fmtExamMonth,
  DRAFT_CONFIDENCE_META,
  PARSEABLE_MEDIA_TYPES,
  type DraftFilterId,
  type Notify,
  type PaperStepId,
} from './schoolExamCardHelpers'

const props = defineProps<{
  client: ApiClient
  subject: SchoolSubject
  notify: Notify
  exams: SchoolExam[] | null
  selectedExamId: string | null
  selectedDetail: SchoolExamDetail | null
  examContext: StepFlowContext | null
  parseableAttachments: SchoolPaperAttachment[]
  unconfirmedDrafts: SchoolExamItem[]
  confirmedItems: SchoolExamItem[]
  subjectKnowledgeOptions: Array<{ code: string; label: string }>
  loadingDetail: boolean
  hasAnswerCard: boolean
  scoreSummary: ReturnType<typeof summarizeSchoolExamItemScores>
  currentSubjectPaperTotals?: { earned_points: number; max_points: number; confirmed_by_user: boolean }
  paperStep: PaperStepId
  autoAssociatingDrafts: boolean
  reloadDetailFn?: (examId: string) => Promise<void>
}>()

const emit = defineEmits<{
  (e: 'update:paperStep', step: PaperStepId): void
  (e: 'reload-detail', examId: string): void
  (e: 'select-exam', examId: string): void
  (e: 'go-reflection-sync'): void
  (e: 'switch-tab', tab: 'scores' | 'papers' | 'items' | 'analysis', step?: string): void
  (e: 'run-auto-associate', options?: { overwrite?: boolean; silent?: boolean }): void
}>()

const exams = computed(() => props.exams)
const selectedExamId = computed({
  get: () => props.selectedExamId,
  set: (v: string | null) => {
    if (v) emit('select-exam', v)
  },
})
const selectedDetail = computed(() => props.selectedDetail)
const examContext = computed(() => props.examContext)
const hasAnswerCard = computed(() => props.hasAnswerCard)
const scoreSummary = computed(() => props.scoreSummary)
const currentSubjectPaperTotals = computed(() => props.currentSubjectPaperTotals)
const parseableAttachments = computed(() => props.parseableAttachments)
const unconfirmedDrafts = computed(() => props.unconfirmedDrafts)
const confirmedItems = computed(() => props.confirmedItems)
const autoAssociatingDrafts = computed(() => props.autoAssociatingDrafts)
const paperStep = computed({
  get: () => props.paperStep,
  set: (v: PaperStepId) => emit('update:paperStep', v),
})

const selectedParseAttachmentIds = ref<string[]>([])
const knownParseAttachmentIds = ref<Set<string>>(new Set())
const lastParseInitExamId = ref<string | null>(null)
const parseMode = ref<'auto' | 'skeleton_only'>('auto')
const maskStudentHeader = ref(true)
const replaceUnconfirmedDrafts = ref(false)
const parsingDrafts = ref(false)
const parseProgress = ref(0)
const parseStageText = ref('')
let parseProgressTimer: number | null = null
const parseDraftError = ref('')
const lastParseSummary = ref('')
const discardingItemId = ref<string | null>(null)
const confirmingItemId = ref<string | null>(null)
const batchConfirming = ref(false)
const draftFilter = ref<DraftFilterId>('all')
const draftErrorItemId = ref<string | null>(null)
const draftListRef = ref<HTMLUListElement | null>(null)
const draftEdits = ref<
  Record<
    string,
    {
      knowledgeId: string
      errorCategory: SchoolErrorCategory | ''
      errorNote: string
    }
  >
>({})


const allParseAttachmentsSelected = computed(
  () =>
    parseableAttachments.value.length > 0 &&
    parseableAttachments.value.every(a => selectedParseAttachmentIds.value.includes(a.id)),
)

const paperSteps = computed<StepDefinition[]>(() => {
  const hasExam = props.selectedDetail !== null
  const hasParseable = props.parseableAttachments.length > 0
  const hasDraftsOrConfirmed = props.unconfirmedDrafts.length > 0 || props.confirmedItems.length > 0
  return [
    {
      id: 'parse',
      title: '1. 自动提取待核对明细',
      subtitle: hasParseable ? `可选 ${props.parseableAttachments.length} 份附件` : '须先在第一阶段上传原卷',
      done: hasDraftsOrConfirmed,
      prereqMet: hasExam && hasParseable,
      lockReason: '请先在「第一阶段 · 第 2 步 上传原卷」上传可解析的原卷；若已从「全科校考同步」生成待核对明细，可直接点击第 2 步核对台。',
    },
    {
      id: 'drafts',
      title: '2. 逐题明细核对台',
      subtitle:
        props.unconfirmedDrafts.length > 0
          ? `待核对 ${props.unconfirmedDrafts.length} 题`
          : props.confirmedItems.length > 0
            ? '本页明细已全部入账'
            : '待第 1 步或全科同步生成明细',
      badge: `${props.unconfirmedDrafts.length} 题`,
      badgeTone: props.unconfirmedDrafts.length > 0 ? 'wait' : 'good',
      done: hasExam && props.unconfirmedDrafts.length === 0 && props.confirmedItems.length > 0,
      prereqMet: hasExam && hasDraftsOrConfirmed,
      lockReason: '当前场次还没有待核对明细：请先在第 1 步提取原卷，或从第一阶段第 3 步「全科校考同步」生成逐题待核对明细。',
    },
  ]
})

async function loadDetail(examId: string) {
  if (props.reloadDetailFn) {
    await props.reloadDetailFn(examId)
  } else {
    emit('reload-detail', examId)
  }
}

function selectExam(examId: string) {
  emit('select-exam', examId)
}


function runAutoAssociateDrafts(options?: { overwrite?: boolean; silent?: boolean }) {
  emit('run-auto-associate', options)
}

function syncDraftStateFromDetail(detail: SchoolExamDetail) {
  const validAttachIds = detail.attachments
    .filter(a => PARSEABLE_MEDIA_TYPES.has(a.media_type))
    .map(a => a.id)
  if (lastParseInitExamId.value !== detail.id) {
    selectedParseAttachmentIds.value = [...validAttachIds]
    knownParseAttachmentIds.value = new Set(validAttachIds)
    lastParseInitExamId.value = detail.id
    parseDraftError.value = ''
    lastParseSummary.value = ''
    draftFilter.value = 'all'
    draftErrorItemId.value = null
  } else {
    const existingSet = new Set(validAttachIds)
    const kept = selectedParseAttachmentIds.value.filter(id => existingSet.has(id))
    const newlyAdded = validAttachIds.filter(id => !knownParseAttachmentIds.value.has(id))
    selectedParseAttachmentIds.value = [...kept, ...newlyAdded]
    knownParseAttachmentIds.value = existingSet
  }

  const nextEdits: typeof draftEdits.value = {}
  for (const it of detail.items) {
    if (it.confirmed_by_user) continue
    const isUnmapped = !it.knowledge_id || it.knowledge_id === 'unmapped'
    const label = isUnmapped ? '' : getKnowledgeLabel(it.knowledge_id)
    const displayKnowledge = isUnmapped
      ? ''
      : label !== it.knowledge_id
        ? label
        : (it.knowledge_name || it.knowledge_id)
    const lost = !isSchoolItemFullScore(it.earned_points, it.max_points)
    const prev = draftEdits.value[it.id]
    nextEdits[it.id] = prev
      ? {
          ...prev,
          knowledgeId: prev.knowledgeId.trim() ? prev.knowledgeId : displayKnowledge,
        }
      : {
          knowledgeId: displayKnowledge,
          errorCategory: lost ? (it.error_category ?? '') : '',
          errorNote: lost ? (it.error_note ?? '') : '',
        }
  }
  draftEdits.value = nextEdits
}


function resolveDraftKnowledgeHint(it: SchoolExamItem, currentCode: string): string {
  const trimmed = currentCode.trim()
  if (!trimmed) return ''
  const cand = it.draft_knowledge_candidates?.find(c => c.knowledge_id === trimmed)
  const local = getKnowledgeLabel(trimmed)
  const label =
    cand?.title ||
    (local !== trimmed ? local : null) ||
    (trimmed === it.knowledge_id && it.knowledge_name && it.knowledge_name !== trimmed ? it.knowledge_name : null) ||
    trimmed
  return it.draft_confidence === 'auto_matched' ? `系统自动匹配：${label}（待确认）` : label
}

function toggleParseAttachment(attachmentId: string) {
  const list = selectedParseAttachmentIds.value
  selectedParseAttachmentIds.value = list.includes(attachmentId)
    ? list.filter(id => id !== attachmentId)
    : [...list, attachmentId]
}

function toggleSelectAllParseAttachments() {
  if (allParseAttachmentsSelected.value) {
    selectedParseAttachmentIds.value = []
    return
  }
  selectedParseAttachmentIds.value = parseableAttachments.value.map(a => a.id)
}

function stopParseProgressTimer() {
  if (parseProgressTimer !== null) {
    clearInterval(parseProgressTimer)
    parseProgressTimer = null
  }
}

async function runParseDrafts() {
  if (!selectedDetail.value) return
  if (selectedParseAttachmentIds.value.length === 0) {
    parseDraftError.value = '请至少勾选一份原卷或答题卡附件。'
    return
  }
  parsingDrafts.value = true
  parseDraftError.value = ''
  parseProgress.value = 10
  parseStageText.value =
    parseMode.value === 'auto'
      ? `正在准备 ${selectedParseAttachmentIds.value.length} 份附件并执行隐私脱敏遮罩…`
      : `正在本地读取 ${selectedParseAttachmentIds.value.length} 份附件并提取题号骨架…`
  stopParseProgressTimer()
  parseProgressTimer = window.setInterval(() => {
    if (parseProgress.value < 45) {
      parseProgress.value += 6
      if (parseProgress.value >= 35) {
        parseStageText.value =
          parseMode.value === 'auto'
            ? '正在调用识别模型解析逐题得分与错因线索…'
            : '正在解析文本结构与题号分值…'
      }
    } else if (parseProgress.value < 78) {
      parseProgress.value += 3
      if (parseProgress.value >= 70) {
        parseStageText.value = '正在匹配候选知识点并生成待核对明细…'
      }
    } else if (parseProgress.value < 92) {
      parseProgress.value += 1
    }
  }, 350)
  try {
    const res = await props.client.parseSchoolExamDrafts(selectedDetail.value.id, {
      attachmentIds: selectedParseAttachmentIds.value,
      mode: parseMode.value,
      maskStudentHeader: maskStudentHeader.value,
      replaceUnconfirmedDrafts: replaceUnconfirmedDrafts.value,
    })
    parseProgress.value = 100
    parseStageText.value = '提取完成，正在刷新待核对明细…'
    const modeLabel = res.parser_mode_used.startsWith('deepseek_vision')
      ? `智能多模态识别（送检 ${res.meta.pages_sent ?? 0} 页，脱敏 ${res.meta.masked_pages ?? 0} 页）`
      : '本地规则文字骨架提取'
    const skippedMsg =
      res.skipped_labels.length > 0 ? `；已跳过 ${res.skipped_labels.length} 道既有题目` : ''
    lastParseSummary.value = `${modeLabel}：生成 ${res.created_items.length} 条待核对明细${skippedMsg}`
    props.notify(lastParseSummary.value, 'success')
    draftEdits.value = {}
    draftFilter.value = 'all'
    draftErrorItemId.value = null
    await loadDetail(selectedDetail.value.id)
    if (unconfirmedDrafts.value.length > 0) {
      paperStep.value = 'drafts'
    }
  } catch (e) {
    parseDraftError.value = describeError(e)
  } finally {
    stopParseProgressTimer()
    parsingDrafts.value = false
  }
}

function resolveDraftKnowledgeCode(it: SchoolExamItem, rawInput: string): string {
  const trimmed = rawInput.trim()
  if (!trimmed) return ''
  const matchedCand = it.draft_knowledge_candidates?.find(
    c => c.knowledge_id === trimmed || c.title === trimmed
  )
  if (matchedCand) return matchedCand.knowledge_id
  return resolveKnowledgeCodeInput(trimmed, props.subject)
}

function isDraftKnowledgeReady(it: SchoolExamItem): boolean {
  const edit = draftEdits.value[it.id]
  const raw = edit ? edit.knowledgeId : (it.knowledge_id === 'unmapped' ? '' : it.knowledge_id)
  const kid = resolveDraftKnowledgeCode(it, raw)
  return Boolean(kid && kid !== 'unmapped')
}

const draftFilterCounts = computed(() => {
  const list = unconfirmedDrafts.value
  let unmapped = 0
  let lost = 0
  let correct = 0
  let ready = 0
  for (const it of list) {
    const isReady = isDraftKnowledgeReady(it)
    if (isReady) ready += 1
    else unmapped += 1
    if (isSchoolItemFullScore(it.earned_points, it.max_points)) correct += 1
    else lost += 1
  }
  return { all: list.length, unmapped, lost, correct, ready }
})

const filteredDrafts = computed(() => {
  const list = unconfirmedDrafts.value
  if (draftFilter.value === 'unmapped') return list.filter(it => !isDraftKnowledgeReady(it))
  if (draftFilter.value === 'lost') return list.filter(it => !isSchoolItemFullScore(it.earned_points, it.max_points))
  if (draftFilter.value === 'correct') return list.filter(it => isSchoolItemFullScore(it.earned_points, it.max_points))
  if (draftFilter.value === 'ready') return list.filter(isDraftKnowledgeReady)
  return list
})

const readyDrafts = computed(() => unconfirmedDrafts.value.filter(isDraftKnowledgeReady))

const hasCandidateSuggestions = computed(() =>
  unconfirmedDrafts.value.some(
    it => !isDraftKnowledgeReady(it) && ((it.draft_knowledge_candidates?.length ?? 0) > 0 || props.subject === 'ethics'),
  ),
)

function applyCandidateKnowledge(itemId: string, knowledgeId: string, title?: string) {
  const edit = draftEdits.value[itemId]
  if (edit) {
    const label = getKnowledgeLabel(knowledgeId)
    edit.knowledgeId = label !== knowledgeId ? label : (title || knowledgeId)
    if (draftErrorItemId.value === itemId) draftErrorItemId.value = null
  }
}

function applyAllTopCandidates() {
  let applied = 0
  for (const it of unconfirmedDrafts.value) {
    if (isDraftKnowledgeReady(it)) continue
    const top = it.draft_knowledge_candidates?.[0]
    if (top) {
      applyCandidateKnowledge(it.id, top.knowledge_id, top.title)
      applied += 1
    } else if (props.subject === 'ethics' && draftEdits.value[it.id]) {
      draftEdits.value[it.id].knowledgeId = '道法综合主题'
      applied += 1
    }
  }
  if (applied > 0) {
    props.notify(`已为 ${applied} 道待核对明细填入推荐考点，请抽检后确认入账。`, 'success')
  }
}

function findPrevReadyKnowledge(itemId: string): string | null {
  const list = unconfirmedDrafts.value
  const idx = list.findIndex(it => it.id === itemId)
  if (idx <= 0) return null
  for (let i = idx - 1; i >= 0; i -= 1) {
    const prev = list[i]
    if (isDraftKnowledgeReady(prev)) {
      const val = draftEdits.value[prev.id]?.knowledgeId.trim()
      if (val) return val
    }
  }
  return null
}

function copyPrevDraftKnowledge(itemId: string) {
  const prevLabel = findPrevReadyKnowledge(itemId)
  const edit = draftEdits.value[itemId]
  if (prevLabel && edit) {
    edit.knowledgeId = prevLabel
    if (draftErrorItemId.value === itemId) draftErrorItemId.value = null
  }
}

async function focusDraftItem(itemId: string) {
  draftErrorItemId.value = itemId
  if (draftFilter.value !== 'all') {
    draftFilter.value = 'all'
    await nextTick()
  }
  const el = draftListRef.value?.querySelector<HTMLElement>(`[data-draft-item-id="${itemId}"]`)
  if (el) {
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    const input = el.querySelector<HTMLInputElement>('input[data-knowledge-input]')
    input?.focus({ preventScroll: true })
  }
}

function buildDraftConfirmEntry(it: SchoolExamItem) {
  const edit = draftEdits.value[it.id]
  const earnedNum = it.earned_points
  const maxNum = it.max_points
  const rawKnowledge = edit ? edit.knowledgeId : (it.knowledge_id === 'unmapped' ? '' : it.knowledge_id)
  const kid = resolveDraftKnowledgeCode(it, rawKnowledge)
  const heading = formatQuestionLabelHeading(it.question_label)
  if (Number.isNaN(earnedNum) || Number.isNaN(maxNum) || maxNum <= 0 || maxNum > 100 || earnedNum < 0 || earnedNum > maxNum) {
    return { error: `「${heading}」卷面分值异常（${earnedNum}/${maxNum}），请移除或重新解析。` }
  }
  if (!kid || kid === 'unmapped') {
    return { error: `「${heading}」请先选择或填写所属知识点后再确认入账。` }
  }
  const lost = !isSchoolItemFullScore(earnedNum, maxNum)
  return {
    payload: {
      itemId: it.id,
      earnedPoints: earnedNum,
      maxPoints: maxNum,
      knowledgeId: kid,
      errorCategory: lost && edit?.errorCategory ? edit.errorCategory : null,
      errorNote: lost && edit?.errorNote.trim() ? edit.errorNote.trim() : null,
    },
  }
}

async function confirmDraftItemWithEdits(it: SchoolExamItem) {
  if (!selectedDetail.value) return
  const built = buildDraftConfirmEntry(it)
  if ('error' in built && built.error) {
    props.notify(built.error, 'caution')
    await focusDraftItem(it.id)
    return
  }
  const p = built.payload!
  const confirmInput = {
    earnedPoints: p.earnedPoints,
    maxPoints: p.maxPoints,
    knowledgeId: p.knowledgeId,
    errorCategory: p.errorCategory,
    errorNote: p.errorNote,
  }
  confirmingItemId.value = it.id
  try {
    await props.client.confirmSchoolExamItem(selectedDetail.value.id, it.id, confirmInput)
    if (draftErrorItemId.value === it.id) draftErrorItemId.value = null
    props.notify(`「${formatQuestionLabelHeading(it.question_label)}」已完成人工核对并正式入账。`, 'success')
    await loadDetail(selectedDetail.value.id)
  } catch (e) {
    props.notify(describeError(e), 'error')
  } finally {
    confirmingItemId.value = null
  }
}

async function discardDraftItem(it: SchoolExamItem) {
  if (!selectedDetail.value) return
  discardingItemId.value = it.id
  try {
    await props.client.discardSchoolExamItem(selectedDetail.value.id, it.id)
    if (draftErrorItemId.value === it.id) draftErrorItemId.value = null
    props.notify(`已移除「${formatQuestionLabelHeading(it.question_label)}」待核对明细。`, 'info')
    await loadDetail(selectedDetail.value.id)
  } catch (e) {
    props.notify(describeError(e), 'error')
  } finally {
    discardingItemId.value = null
  }
}

async function confirmAllDraftsBatch() {
  if (!selectedDetail.value || unconfirmedDrafts.value.length === 0) return
  const entries = []
  for (const it of unconfirmedDrafts.value) {
    const built = buildDraftConfirmEntry(it)
    if ('error' in built && built.error) {
      props.notify(built.error, 'caution')
      await focusDraftItem(it.id)
      return
    }
    entries.push(built.payload!)
  }
  batchConfirming.value = true
  try {
    const res = await props.client.confirmSchoolExamItemsBatch(selectedDetail.value.id, entries)
    draftErrorItemId.value = null
    props.notify(`已批量确认 ${res.evidence_created} 条待核对明细并更新错误分析。`, 'success')
    await loadDetail(selectedDetail.value.id)
  } catch (e) {
    props.notify(describeError(e), 'error')
  } finally {
    batchConfirming.value = false
  }
}

async function confirmReadyDraftsBatch() {
  if (!selectedDetail.value || readyDrafts.value.length === 0) return
  const entries = []
  for (const it of readyDrafts.value) {
    const built = buildDraftConfirmEntry(it)
    if ('error' in built && built.error) {
      props.notify(built.error, 'caution')
      await focusDraftItem(it.id)
      return
    }
    entries.push(built.payload!)
  }
  batchConfirming.value = true
  try {
    const res = await props.client.confirmSchoolExamItemsBatch(selectedDetail.value.id, entries)
    draftErrorItemId.value = null
    props.notify(`已先确认 ${res.evidence_created} 条已就绪待核对明细并更新错误分析。`, 'success')
    await loadDetail(selectedDetail.value.id)
  } catch (e) {
    props.notify(describeError(e), 'error')
  } finally {
    batchConfirming.value = false
  }
}


watch(
  () => props.selectedDetail,
  detail => {
    if (detail) {
      syncDraftStateFromDetail(detail)
    } else {
      lastParseInitExamId.value = null
      selectedParseAttachmentIds.value = []
      knownParseAttachmentIds.value = new Set()
      draftEdits.value = {}
      draftErrorItemId.value = null
    }
  },
  { immediate: true },
)

function resetLocalState() {
  parseDraftError.value = ''
  lastParseSummary.value = ''
  parseProgress.value = 0
  parseStageText.value = ''
  draftFilter.value = 'all'
  draftErrorItemId.value = null
}

defineExpose({ resetLocalState })
</script>

<template>
    <div
      id="exam-panel-papers"
      role="tabpanel"
      aria-labelledby="exam-tab-papers"
    >
      <StepFlowWorkspace
        :model-value="paperStep"
        :steps="paperSteps"
        :context="examContext"
        steps-aria-label="原卷与明细核对步骤"
        @update:model-value="id => (paperStep = id as PaperStepId)"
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
          <button type="button" class="ghost small" @click="emit('switch-tab', 'scores')">
            ← 回第一阶段选场次
          </button>
        </template>

        <template #locked="{ step }">
          <section class="card" aria-label="私有原卷与答题卡">
            <div class="card-head">
              <h3>{{ step.title }}</h3>
              <span class="chip wait">前置未就绪</span>
            </div>
            <p class="muted">{{ step.lockReason || '请先完成前置步骤。' }}</p>
            <div class="card-footer-flow">
              <button
                v-if="!selectedDetail"
                type="button"
                class="primary small"
                @click="emit('switch-tab', 'scores')"
              >
                ← 前往第一阶段选定校考
              </button>
              <template v-else-if="step.id === 'parse'">
                <button type="button" class="primary small" @click="emit('switch-tab', 'scores', 'upload')">
                  ← 前往第一阶段第 2 步上传原卷
                </button>
                <button
                  v-if="unconfirmedDrafts.length > 0"
                  type="button"
                  class="ghost small"
                  @click="paperStep = 'drafts'"
                >
                  前往第 2 步核对明细 →
                </button>
              </template>
              <template v-else>
                <button
                  type="button"
                  class="primary small"
                  @click="parseableAttachments.length > 0 ? (paperStep = 'parse') : emit('switch-tab', 'scores', 'upload')"
                >
                  ← {{ parseableAttachments.length > 0 ? '前往第 1 步提取待核对明细' : '前往第一阶段第 2 步上传原卷' }}
                </button>
                <button type="button" class="ghost small" @click="emit('switch-tab', 'scores', 'sync')">
                  去「全科校考同步」同步考试与明细
                </button>
              </template>
            </div>
          </section>
        </template>

        <template #step-parse>
          <section v-if="selectedDetail" class="card" aria-label="自动提取待核对明细">
            <div class="card-head">
              <div>
                <h3>从原卷/答题卡自动提取待核对明细</h3>
                <p class="card-sub">
                  抽取题号、分值、候选考点与失分线索，所有结果均为待核对明细
                </p>
              </div>
              <span class="chip wait">未确认不进画像</span>
            </div>

            <div class="parse-attach-toolbar">
              <span class="field-label" style="margin: 0;">
                勾选参与本次解析的附件（支持多份联合识别，已选 {{ selectedParseAttachmentIds.length }} / {{ parseableAttachments.length }}）
              </span>
              <label v-if="parseableAttachments.length > 0" class="parse-select-all">
                <input
                  type="checkbox"
                  :checked="allParseAttachmentsSelected"
                  @change="toggleSelectAllParseAttachments"
                />
                <span>{{ allParseAttachmentsSelected ? '取消全选' : '全选' }}</span>
              </label>
            </div>
            <div class="parse-attach-list">
              <label
                v-for="att in parseableAttachments"
                :key="att.id"
                :class="['parse-attach-chip', selectedParseAttachmentIds.includes(att.id) ? 'selected' : '']"
              >
                <input
                  type="checkbox"
                  :checked="selectedParseAttachmentIds.includes(att.id)"
                  @change="toggleParseAttachment(att.id)"
                />
                <span>{{ att.filename }}</span>
                <small class="muted">({{ getMediaTypeLabel(att.media_type) }})</small>
              </label>
            </div>

            <div class="parse-controls-grid">
              <label>
                提取方式
                <select v-model="parseMode" class="parse-mode-select" aria-label="待核对明细提取方式">
                  <option value="auto">智能多模态联合识别（原卷 + 答题卡，识别错点与候选考点）</option>
                  <option value="skeleton_only">仅本地提取题号与分值骨架（不联网，纯文字卷适用）</option>
                </select>
              </label>
            </div>

            <div v-if="parseMode === 'auto'" class="confirm-box">
              <input id="parse-mask-header" type="checkbox" v-model="maskStudentHeader" />
              <label for="parse-mask-header">
                送检识别模型前自动遮罩答题卡顶部姓名/考场/座位号区域（隐私脱敏保护）
              </label>
            </div>

            <div class="confirm-box">
              <input id="parse-replace-unconfirmed" type="checkbox" v-model="replaceUnconfirmedDrafts" />
              <label for="parse-replace-unconfirmed">
                重生成时清理本场尚未人工确认的旧待核对明细（已人工确认题目永久锁定，绝不覆盖）
              </label>
            </div>

            <div class="attachment-actions">
              <p v-if="parseMode === 'auto' && !hasAnswerCard" class="muted tiny">
                提示：未检测到命名含「答题卡/答题纸」的附件；若仅上传了空白原卷，建议选择「仅本地提取题号与分值骨架」或先在「第一阶段第 3 步 · 全科校考同步」同步答题卡与逐题明细。
              </p>
              <button
                type="button"
                class="primary"
                :disabled="parsingDrafts || selectedParseAttachmentIds.length === 0"
                @click="runParseDrafts"
              >
                {{ parsingDrafts ? '提取中…' : '生成待核对明细' }}
              </button>
              <span v-if="lastParseSummary" class="chip good">{{ lastParseSummary }}</span>
            </div>
            <div v-if="parsingDrafts" class="exam-sync-progress" aria-live="polite" style="margin-top: 10px;">
              <div class="exam-sync-progress-head">
                <b>{{ parseStageText }}</b>
                <span class="muted tiny">{{ parseProgress }}%</span>
              </div>
              <div
                class="exam-sync-progress-bar"
                role="progressbar"
                :aria-valuenow="parseProgress"
                aria-valuemin="0"
                aria-valuemax="100"
                aria-label="待核对明细提取进度"
              >
                <span class="exam-sync-progress-fill" :style="{ width: `${parseProgress}%` }"></span>
              </div>
            </div>
            <p v-if="parseDraftError" class="form-error">{{ parseDraftError }}</p>

            <div class="card-footer-flow">
              <button type="button" class="ghost small" @click="emit('switch-tab', 'scores', 'upload')">
                ← 返回第一阶段第 2 步 · 上传原卷
              </button>
              <button
                v-if="unconfirmedDrafts.length > 0 || confirmedItems.length > 0"
                type="button"
                class="primary small"
                @click="paperStep = 'drafts'"
              >
                前往第 2 步 · 逐题明细核对台 →
              </button>
            </div>
          </section>
        </template>

        <template #step-drafts>
          <section v-if="selectedDetail" class="card" aria-label="逐题明细核对台">
            <div class="card-head">
              <div>
                <h3>逐题明细核对台（未确认前不进能力画像）</h3>
                <p class="card-sub">
                  所有分值已锁定只读；请核对所属知识点（及失分题错因），点击「确认入账」或批量确认后生效
                </p>
              </div>
              <div class="card-head-tools">
                <HelpBubble compact tone="caution" title="明细核对红线说明" label="校对口径">
                  <p>所有自动识别与同步入库的逐题结果均锁定为「待核对明细」，绝不直接修改知识点掌握状态或错误分析，须人工逐条核对或批量确认后方能入账；确认后分数与知识点永久锁定。</p>
                </HelpBubble>
                <span v-if="unconfirmedDrafts.length > 0" class="chip wait">待核对 {{ unconfirmedDrafts.length }} 题</span>
              </div>
            </div>

            <template v-if="unconfirmedDrafts.length > 0">

              <div class="draft-summary-bar" role="region" aria-label="小题分值只读汇总">
                <div class="draft-summary-main">
                  <span>
                    小题汇总（已核 + 待核）：<b>{{ fmtPoints(scoreSummary.totalEarned) }} / {{ fmtPoints(scoreSummary.totalMax) }} 分</b>
                  </span>
                  <span v-if="scoreSummary.earnedDiff !== null" :class="['chip', scoreSummary.earnedDiff === 0 ? 'good' : 'wait']">
                    {{
                      scoreSummary.earnedDiff === 0
                        ? `与卷面总分（${fmtPoints(currentSubjectPaperTotals?.earned_points ?? selectedDetail.earned_points)} 分）完全吻合 ✓`
                        : `与卷面总分差 ${scoreSummary.earnedDiff > 0 ? '+' : ''}${fmtPoints(scoreSummary.earnedDiff)} 分`
                    }}
                  </span>
                  <span v-else class="chip subtle">
                    卷面总分待核对（参考 {{ fmtPoints(currentSubjectPaperTotals?.earned_points ?? selectedDetail.earned_points) }} / {{ fmtPoints(currentSubjectPaperTotals?.max_points ?? selectedDetail.max_points) }} 分）
                  </span>
                </div>
                <div class="draft-summary-counts muted tiny">
                  <span>满分作答正确 {{ scoreSummary.correctPendingCount }} 题</span>
                  <span>·</span>
                  <span>失分待归因 {{ scoreSummary.lostPendingCount }} 题</span>
                  <span>·</span>
                  <span>已填考点 {{ readyDrafts.length }} / {{ unconfirmedDrafts.length }} 题</span>
                </div>
              </div>


              <div class="draft-toolbar">
                <div class="draft-filter-pills" role="group" aria-label="按核对状态筛选题目">
                  <button
                    type="button"
                    :class="['chip-btn', draftFilter === 'all' ? 'selected' : '']"
                    @click="draftFilter = 'all'"
                  >
                    全部 ({{ draftFilterCounts.all }})
                  </button>
                  <button
                    type="button"
                    :class="['chip-btn', draftFilter === 'unmapped' ? 'selected' : '']"
                    @click="draftFilter = 'unmapped'"
                  >
                    待补考点 ({{ draftFilterCounts.unmapped }})
                  </button>
                  <button
                    type="button"
                    :class="['chip-btn', draftFilter === 'lost' ? 'selected' : '']"
                    @click="draftFilter = 'lost'"
                  >
                    失分题 ({{ draftFilterCounts.lost }})
                  </button>
                  <button
                    type="button"
                    :class="['chip-btn', draftFilter === 'correct' ? 'selected' : '']"
                    @click="draftFilter = 'correct'"
                  >
                    满分正确 ({{ draftFilterCounts.correct }})
                  </button>
                  <button
                    type="button"
                    :class="['chip-btn', draftFilter === 'ready' ? 'selected' : '']"
                    @click="draftFilter = 'ready'"
                  >
                    已就绪 ({{ draftFilterCounts.ready }})
                  </button>
                </div>
                <div class="draft-toolbar-actions">
                  <button
                    type="button"
                    class="ghost small"
                    :disabled="autoAssociatingDrafts || batchConfirming"
                    @click="runAutoAssociateDrafts({ overwrite: false })"
                  >
                    {{ autoAssociatingDrafts ? '正在匹配候选…' : '智能补全关联' }}
                  </button>
                  <button
                    v-if="hasCandidateSuggestions"
                    type="button"
                    class="ghost small"
                    @click="applyAllTopCandidates"
                  >
                    {{ subject === 'ethics' ? '未填项设为默认主题' : '一键采纳首选候选考点' }}
                  </button>
                </div>
              </div>

              <p v-if="filteredDrafts.length === 0" class="muted" style="margin: 10px 0;">
                当前筛选条件下暂无待核对明细，可切换「全部」查看。
              </p>


              <ul v-else ref="draftListRef" class="draft-card-list" tabindex="0" aria-label="待核对明细逐题列表">
                <li
                  v-for="it in filteredDrafts"
                  :key="it.id"
                  :data-draft-item-id="it.id"
                  :class="[
                    'draft-card-item',
                    isSchoolItemFullScore(it.earned_points, it.max_points) ? 'is-correct' : 'is-lost',
                    draftErrorItemId === it.id ? 'has-error' : '',
                  ]"
                >
                  <div class="draft-card-head">
                    <b>{{ formatQuestionLabelHeading(it.question_label) }}</b>
                    <span
                      :class="['chip', DRAFT_CONFIDENCE_META[it.draft_confidence ?? '']?.tone ?? 'wait']"
                    >
                      {{ DRAFT_CONFIDENCE_META[it.draft_confidence ?? '']?.label ?? '待核对明细' }}
                    </span>
                    <span class="chip wait">未确认 · 不进画像</span>
                  </div>


                  <div
                    :class="[
                      'draft-score-banner',
                      isSchoolItemFullScore(it.earned_points, it.max_points) ? 'ok' : 'lost',
                    ]"
                    :aria-label="`${formatQuestionLabelHeading(it.question_label)} 只读分值：实得 ${fmtPoints(it.earned_points)} / 满分 ${fmtPoints(it.max_points)} 分`"
                  >
                    <span>实得 {{ fmtPoints(it.earned_points) }} / 满分 {{ fmtPoints(it.max_points) }} 分</span>
                    <span>
                      {{
                        isSchoolItemFullScore(it.earned_points, it.max_points)
                          ? '✓ 作答正确'
                          : `✗ 失 ${fmtPoints(it.max_points - it.earned_points)} 分`
                      }}
                    </span>
                  </div>


                  <div
                    v-if="parseDraftBasisTags(it.draft_reason, it.draft_confidence).length"
                    class="draft-basis-tags"
                    aria-label="识别依据"
                  >
                    <span
                      v-for="tag in parseDraftBasisTags(it.draft_reason, it.draft_confidence)"
                      :key="`${tag.kind}-${tag.label}`"
                      :class="['draft-basis-tag', `is-${tag.kind}`]"
                      :title="it.draft_reason || tag.label"
                    >
                      {{ tag.label }}
                    </span>
                  </div>


                  <div class="candidate-block" aria-label="候选考点">
                    <span class="candidate-block-label">候选考点（点击直选）：</span>
                    <div v-if="it.draft_knowledge_candidates?.length" class="candidate-chip-row">
                      <button
                        v-for="(cand, cIdx) in it.draft_knowledge_candidates"
                        :key="cand.knowledge_id"
                        type="button"
                        :title="cand.reason"
                        :class="[
                          'candidate-chip-btn',
                          resolveDraftKnowledgeCode(it, draftEdits[it.id]?.knowledgeId ?? '') === cand.knowledge_id ? 'active' : '',
                        ]"
                        @click="applyCandidateKnowledge(it.id, cand.knowledge_id, cand.title)"
                      >
                        <span class="cand-rank">{{ ['①', '②', '③'][cIdx] || `${cIdx + 1}.` }}</span>
                        <span>{{ cand.title || getKnowledgeLabel(cand.knowledge_id) }}</span>
                        <span
                          v-if="resolveDraftKnowledgeCode(it, draftEdits[it.id]?.knowledgeId ?? '') === cand.knowledge_id"
                          class="cand-check"
                          aria-hidden="true"
                        >
                          ✓
                        </span>
                      </button>
                    </div>
                    <div v-else class="muted tiny">
                      {{ autoAssociatingDrafts ? '正在匹配 Top-3 候选考点…' : '暂无候选，可点上方「智能补全关联」或直接输入' }}
                    </div>
                  </div>

                  <div v-if="draftEdits[it.id]" class="draft-stack-fields">
                    <div class="draft-field-stack">
                      <div class="draft-field-label-row">
                        <label :for="`draft-kid-${it.id}`">所属知识点（必填）</label>
                        <div class="draft-field-label-tools">
                          <span v-if="isDraftKnowledgeReady(it)" class="draft-auto-tag">已自动关联</span>
                          <button
                            v-if="findPrevReadyKnowledge(it.id)"
                            type="button"
                            class="link-btn"
                            @click="copyPrevDraftKnowledge(it.id)"
                          >
                            同上题
                          </button>
                        </div>
                      </div>
                      <input
                        :id="`draft-kid-${it.id}`"
                        data-knowledge-input
                        v-model="draftEdits[it.id].knowledgeId"
                        :list="`school-exam-knowledge-list-${subject}`"
                        :class="{ 'input-auto-linked': isDraftKnowledgeReady(it) }"
                        :aria-label="`${formatQuestionLabelHeading(it.question_label)} 所属知识点`"
                        placeholder="点击选择或输入所属知识点中文名…"
                        @input="draftErrorItemId === it.id && (draftErrorItemId = null)"
                      />
                      <small v-if="resolveDraftKnowledgeHint(it, draftEdits[it.id].knowledgeId)" class="draft-knowledge-hint">
                        {{ resolveDraftKnowledgeHint(it, draftEdits[it.id].knowledgeId) }}
                      </small>
                    </div>


                    <p v-if="!isSchoolItemFullScore(it.earned_points, it.max_points)" class="draft-lost-student-hint">
                      失分题确认入账后，将推送至学生端「校考复盘」由学生本人归因与复盘
                    </p>
                    <p v-else class="draft-correct-hint">
                      ✓ 实得分与满分一致（作答正确），无需复盘
                    </p>
                  </div>

                  <div class="attachment-actions">
                    <button
                      type="button"
                      class="primary small"
                      :disabled="confirmingItemId === it.id || batchConfirming || discardingItemId === it.id"
                      @click="confirmDraftItemWithEdits(it)"
                    >
                      {{ confirmingItemId === it.id ? '确认中…' : '确认入账' }}
                    </button>
                    <button
                      type="button"
                      class="ghost small"
                      :disabled="confirmingItemId === it.id || batchConfirming || discardingItemId === it.id"
                      @click="discardDraftItem(it)"
                    >
                      {{ discardingItemId === it.id ? '移除中…' : '移除待核项' }}
                    </button>
                  </div>
                </li>
              </ul>

              <div class="draft-card-foot">
                <span class="muted tiny">
                  共 {{ unconfirmedDrafts.length }} 题待核对（已填妥考点 {{ readyDrafts.length }} 题），批量确认整批原子提交
                </span>
                <div style="display: flex; gap: 8px; flex-wrap: wrap;">
                  <button
                    v-if="readyDrafts.length > 0 && readyDrafts.length < unconfirmedDrafts.length"
                    type="button"
                    class="ghost"
                    :disabled="batchConfirming || confirmingItemId !== null || discardingItemId !== null"
                    @click="confirmReadyDraftsBatch"
                  >
                    {{ batchConfirming ? '确认中…' : `先确认已就绪项 (${readyDrafts.length} 题)` }}
                  </button>
                  <button
                    type="button"
                    class="primary"
                    :disabled="batchConfirming || confirmingItemId !== null || discardingItemId !== null"
                    @click="confirmAllDraftsBatch"
                  >
                    {{ batchConfirming ? '批量确认中…' : '批量确认本页待核明细' }}
                  </button>
                </div>
              </div>
            </template>
            <div v-else>
              <p class="muted">
                当前场次暂无待核对明细：可返回上传或提取原卷，或进入「第三阶段 · 已核对明细与补录」查看或手工录入小题。
              </p>
            </div>

            <div class="card-footer-flow">
              <button
                type="button"
                class="ghost small"
                @click="parseableAttachments.length > 0 ? (paperStep = 'parse') : emit('switch-tab', 'scores', 'upload')"
              >
                ← {{ parseableAttachments.length > 0 ? '返回第 1 步 · 重新解析' : '前往第一阶段第 2 步 · 上传原卷' }}
              </button>
              <button type="button" class="primary small" @click="emit('switch-tab', 'items')">
                前往第三阶段 · 已核对明细与补录 →
              </button>
            </div>
          </section>
        </template>
      </StepFlowWorkspace>
    </div>

</template>
