<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  describeError,
  SCHOOL_SUBJECT_LABELS,
  type ApiClient,
  type LearningContext,
  type SchoolCoachDraft,
  type SchoolErrorCategory,
  type SchoolSubject,
  type StudentSchoolReflectionItem,
} from '../api'
import { fmtPoints } from '../copy'
import { RichText } from '../rich'
import ReflectionCoachPanel from '../components/ReflectionCoachPanel.vue'
import PracticeWrongReviewPanel from '../components/PracticeWrongReviewPanel.vue'
import { getSchoolErrorCategoryLabel } from '../config/knowledge'
import {
  FIX_STARTERS,
  getOrderedCategoriesForScene,
  getStuckStarters,
  REFLECTION_SCENE_OPTIONS,
  type ReflectionScene,
} from '../config/reflectionGuide'
import {
  formatQuestionLabelHeading,
  groupSchoolReflectionsByExam,
  validateReflectionDraftLocally,
} from '../examSync'
import type { NoticeTone } from '../components/Notice.vue'

const props = defineProps<{
  client: ApiClient
  subject: SchoolSubject
  initialTab?: 'school' | 'practice'
  learningContext?: LearningContext | null
  notify: (text: string, tone?: NoticeTone) => void
}>()

const emit = defineEmits<{
  (e: 'pendingCount', total: number): void
  (e: 'goGrowth', context: LearningContext): void
  (e: 'goPractice', context: LearningContext): void
  (e: 'goPracticeFocus', code: string): void
}>()

type ReflectionFilter = 'pending' | 'all' | 'completed'
type ReflectionTabId = 'school' | 'practice'
type GuideStep = 1 | 2 | 3

interface ReflectionDraft {
  mode: 'guide' | 'coach'
  step: GuideStep
  scene: ReflectionScene | ''
  errorCategory: SchoolErrorCategory | ''
  stuckPoint: string
  fixStrategy: string
  coachDraftHint: string
  feedback: string
  submitting: boolean
  editingCompleted: boolean
}

const activeSubject = ref<SchoolSubject>(props.subject)
const reflectionTab = ref<ReflectionTabId>(props.subject === 'ethics' ? 'school' : (props.initialTab ?? 'school'))
const filterMode = ref<ReflectionFilter>('pending')
const activeExamId = ref<string | null>(null)
const activeItemId = ref<string | null>(null)
const loading = ref(false)
const items = ref<StudentSchoolReflectionItem[]>([])
const drafts = ref<Record<string, ReflectionDraft>>({})
const assetUrls = ref<Record<string, string>>({})
const zoomImageUrl = ref<string | null>(null)
const answerDraftInputs = ref<Record<string, string>>({})
const answerDraftBusy = ref<Record<string, boolean>>({})
const rubricBusy = ref<Record<string, boolean>>({})

async function loadItemAssets(item: StudentSchoolReflectionItem) {
  for (const a of item.assets || []) {
    if (a.asset_kind === 'shared_material' || assetUrls.value[a.id]) continue
    try {
      const blob = await props.client.fetchSchoolExamItemAssetBlob(item.item_id, a.id)
      assetUrls.value = { ...assetUrls.value, [a.id]: URL.createObjectURL(blob) }
    } catch {
      // 未确认题干或暂不可见时不展示图片
    }
  }
}

watch(
  () => [activeItemId.value, items.value.length],
  () => {
    const cur = items.value.find(x => x.item_id === activeItemId.value)
    if (cur) {
      void loadItemAssets(cur)
      if (answerDraftInputs.value[cur.item_id] === undefined) {
        answerDraftInputs.value[cur.item_id] = cur.correct_answer_excerpt ?? ''
      }
    }
  },
)

function isSubjectiveAnswerVerified(item: StudentSchoolReflectionItem): boolean {
  if (item.question_kind !== 'subjective') return true
  const st = item.answer_states?.correct_answer_state
  return Boolean(
    item.correct_answer_excerpt?.trim() &&
      (st === 'verified_official' || st === 'verified_ai' || st === 'verified_manual'),
  )
}

function isSubjectiveAnswerBlocked(item: StudentSchoolReflectionItem): boolean {
  return item.question_kind === 'subjective' && !isSubjectiveAnswerVerified(item)
}

function isSubjectiveCorrectionBlocked(item: StudentSchoolReflectionItem): boolean {
  if (item.question_kind !== 'subjective') return false
  return !Boolean(item.reflection_rubric?.correction_completed_at)
}

async function handleAnswerDraftAction(
  item: StudentSchoolReflectionItem,
  action: 'save_draft' | 'verify' | 'request_manual_confirm',
) {
  answerDraftBusy.value[item.item_id] = true
  try {
    const text = answerDraftInputs.value[item.item_id] ?? ''
    const res = await props.client.updateSchoolExamAnswerDraft(item.item_id, {
      correct_answer_text: text,
      action,
    })
    item.correct_answer_excerpt = res.correct_answer_text ?? null
    item.answer_states = (res.answer_states ?? null) as StudentSchoolReflectionItem['answer_states']
    const st = item.answer_states?.correct_answer_state
    if (st === 'verified_ai') props.notify('正确答案已通过双层核验', 'success')
    else if (st === 'rejected') props.notify(item.answer_states?.correct_answer_verify?.reason || '答案未通过核验，请修改', 'error')
    else if (st === 'pending_manual_confirm') props.notify('已提交管理端人工确认', 'info')
    else props.notify('正确答案草稿已暂存', 'info')
  } catch (err) {
    props.notify(describeError(err), 'error')
  } finally {
    answerDraftBusy.value[item.item_id] = false
  }
}

async function handleDiagnoseRubric(item: StudentSchoolReflectionItem) {
  rubricBusy.value[item.item_id] = true
  try {
    const res = await props.client.diagnoseSchoolExamRubric(item.item_id, {})
    item.reflection_rubric = res.reflection_rubric
    props.notify('已生成采分点对照与薄弱点纠错任务', 'success')
  } catch (err) {
    props.notify(describeError(err), 'error')
  } finally {
    rubricBusy.value[item.item_id] = false
  }
}

async function handleToggleTargetedTask(item: StudentSchoolReflectionItem, taskId: string) {
  if (!item.reflection_rubric) return
  const nextTasks = item.reflection_rubric.targeted_tasks.map(t =>
    t.id === taskId ? { ...t, completed: !t.completed } : t,
  )
  const allDone = nextTasks.length > 0 && nextTasks.every(t => t.completed)
  rubricBusy.value[item.item_id] = true
  try {
    const res = await props.client.updateSchoolExamRubricDraft(item.item_id, {
      targeted_tasks: nextTasks,
      mark_correction_completed: allDone,
    })
    item.reflection_rubric = res.reflection_rubric
    if (item.capability_boundary) {
      item.capability_boundary.targeted_correction_completed = Boolean(res.reflection_rubric.correction_completed_at)
    }
  } catch (err) {
    props.notify(describeError(err), 'error')
  } finally {
    rubricBusy.value[item.item_id] = false
  }
}
let loadVersion = 0
const useInitialContext = ref(true)
const matchingContext = computed(() => useInitialContext.value && props.learningContext?.subject === activeSubject.value ? props.learningContext : null)

function createInitialDraft(row: StudentSchoolReflectionItem): ReflectionDraft {
  const initialStep: GuideStep =
    row.reflection_status === 'completed'
      ? 3
      : row.reflection_status === 'needs_revision'
        ? 2
        : 1
  return {
    mode: 'guide',
    step: initialStep,
    scene: '',
    errorCategory: row.error_category ?? '',
    stuckPoint: row.stuck_point ?? '',
    fixStrategy: row.fix_strategy ?? '',
    coachDraftHint: '',
    feedback: '',
    submitting: false,
    editingCompleted: false,
  }
}

function initDrafts(rows: StudentSchoolReflectionItem[]) {
  const next: Record<string, ReflectionDraft> = {}
  for (const row of rows) {
    const prev = drafts.value[row.item_id]
    if (prev && row.reflection_status !== 'completed') {
      next[row.item_id] = prev
    } else if (prev && row.reflection_status === 'completed' && prev.editingCompleted) {
      next[row.item_id] = prev
    } else {
      next[row.item_id] = createInitialDraft(row)
    }
  }
  drafts.value = next
}

async function loadReflections() {
  const version = ++loadVersion
  loading.value = true
  items.value = []
  try {
    const res = await props.client.schoolExamReflections(activeSubject.value)
    if (version !== loadVersion) return
    items.value = res.items
    if (matchingContext.value?.examId) {
      filterMode.value = 'all'
      activeExamId.value = matchingContext.value.examId
      activeItemId.value = matchingContext.value.itemId ?? null
    }
    emit('pendingCount', res.total_pending)
    initDrafts(res.items)
  } catch (e) {
    if (version !== loadVersion) return
    props.notify(`加载校考复盘失败：${describeError(e)}`, 'error')
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

const scopedItems = computed(() => items.value.filter(it => it.subject === activeSubject.value))

const examGroups = computed(() => groupSchoolReflectionsByExam(scopedItems.value))

const activeExamGroup = computed(() =>
  activeExamId.value ? examGroups.value.find(g => g.examId === activeExamId.value) ?? null : null,
)

const activeExamCounts = computed(() => {
  const list = activeExamGroup.value?.items ?? []
  let pending = 0
  let completed = 0
  for (const it of list) {
    if (it.reflection_status === 'completed') completed += 1
    else pending += 1
  }
  return { all: list.length, pending, completed }
})

const activeExamFilteredItems = computed(() => {
  const list = activeExamGroup.value?.items ?? []
  if (filterMode.value === 'pending') {
    return list.filter(it => it.reflection_status === 'pending' || it.reflection_status === 'needs_revision')
  }
  if (filterMode.value === 'completed') {
    return list.filter(it => it.reflection_status === 'completed')
  }
  return list
})

const activeReflectionItem = computed(() => {
  const list = activeExamFilteredItems.value
  if (list.length === 0) return null
  return list.find(it => it.item_id === activeItemId.value) ?? list[0]
})

watch(
  activeExamFilteredItems,
  list => {
    if (list.length === 0) {
      activeItemId.value = null
    } else if (!list.some(it => it.item_id === activeItemId.value)) {
      activeItemId.value = list[0].item_id
    }
  },
  { immediate: true },
)

function enterExam(examId: string) {
  activeExamId.value = examId
  const group = examGroups.value.find(g => g.examId === examId)
  filterMode.value = group && group.pendingCount > 0 ? 'pending' : 'all'
  activeItemId.value = null
}

function chooseScene(itemId: string, scene: ReflectionScene) {
  const d = drafts.value[itemId]
  if (!d) return
  d.scene = scene
  d.feedback = ''
  d.step = 2
}

function appendStarter(target: 'stuckPoint' | 'fixStrategy', itemId: string, starter: string) {
  const d = drafts.value[itemId]
  if (!d) return
  const current = d[target].trim()
  d[target] = current ? `${current}\n${starter}` : starter
  d.feedback = ''
}

function goStep(itemId: string, nextStep: GuideStep) {
  const d = drafts.value[itemId]
  if (!d) return
  if (nextStep === 3 && (!d.errorCategory || !d.stuckPoint.trim())) {
    d.feedback = !d.errorCategory
      ? '先选一下这题更像哪一类卡点，再写给下次的提醒。'
      : '先写下你在哪一步卡住了，再进入下一步。'
    d.step = 2
    return
  }
  d.feedback = ''
  d.step = nextStep
}

function applyCoachDraft(itemId: string, draft: SchoolCoachDraft) {
  const d = drafts.value[itemId]
  if (!d) return
  if (draft.error_category) d.errorCategory = draft.error_category
  if (draft.stuck_point) d.stuckPoint = draft.stuck_point
  if (draft.fix_strategy) d.fixStrategy = draft.fix_strategy
  d.mode = 'guide'
  d.step = d.errorCategory && d.stuckPoint ? 3 : 2
  d.feedback = ''
  d.coachDraftHint = '书童按你刚才聊的内容起草了草稿，看看要不要改一改，再点「收好提醒卡 ✓」吧！'
}

function updateCoachTurnCount(itemId: string, count: number) {
  const target = items.value.find(it => it.item_id === itemId)
  if (target) target.coach_turn_count = count
}

async function submitReflection(item: StudentSchoolReflectionItem) {
  const d = drafts.value[item.item_id]
  if (!d || d.submitting) return
  if (!d.errorCategory) {
    d.step = 2
    d.feedback = '先选一下这题更像哪一类卡点吧。'
    return
  }
  const localErr = validateReflectionDraftLocally(d.stuckPoint, d.fixStrategy)
  if (localErr) {
    d.feedback = localErr
    return
  }
  d.submitting = true
  d.feedback = ''
  try {
    const updated = await props.client.submitSchoolExamReflection(item.item_id, {
      errorCategory: d.errorCategory,
      stuckPoint: d.stuckPoint.trim(),
      fixStrategy: d.fixStrategy.trim(),
    })
    d.stuckPoint = updated.stuck_point
    d.fixStrategy = updated.fix_strategy
    d.errorCategory = updated.error_category ?? ''
    d.editingCompleted = false
    d.feedback = ''
    props.notify(`「${formatQuestionLabelHeading(item.question_label)}」的提醒卡已收好 ✓`, 'success')
    await loadReflections()
  } catch (e) {
    const msg = describeError(e)
    d.feedback = msg
      .replace(/^REFLECTION_TOO_PERFUNCTORY:\s*/i, '')
      .replace(/^REFLECTION_AI_COACH_REJECTED:\s*/i, '书童想再追问一句：')
  } finally {
    d.submitting = false
  }
}

watch(
  () => props.initialTab,
  tab => {
    if (!tab) return
    reflectionTab.value = activeSubject.value === 'ethics' ? 'school' : tab
  },
)

watch(
  () => props.subject,
  sub => {
    activeSubject.value = sub
    if (sub === 'ethics') reflectionTab.value = 'school'
  },
)

watch(
  [() => props.client, () => activeSubject.value],
  () => {
    activeExamId.value = null
    activeItemId.value = null
    drafts.value = {}
    void loadReflections()
  },
  { immediate: true },
)
</script>

<template>
  <div class="view-stack">
    <div v-if="activeSubject !== 'ethics'" class="review-mode-tabs" role="tablist" aria-label="复盘类型切换">
      <button
        type="button"
        role="tab"
        :aria-selected="reflectionTab === 'school'"
        :class="['review-mode-tab', reflectionTab === 'school' ? 'active' : '']"
        @click="reflectionTab = 'school'"
      >
        <b>学校考试复盘</b>
        <small>失分反思、书童陪你想与提醒卡</small>
      </button>
      <button
        type="button"
        role="tab"
        :aria-selected="reflectionTab === 'practice'"
        :class="['review-mode-tab', reflectionTab === 'practice' ? 'active' : '']"
        @click="reflectionTab = 'practice'"
      >
        <b>近期错题回顾</b>
        <small>日常练习错题、书童引导与改进建议</small>
      </button>
    </div>

    <PracticeWrongReviewPanel
      v-if="reflectionTab === 'practice' && activeSubject !== 'ethics'"
      :client="client"
      :subject="activeSubject"
      :notify="notify"
      @goPracticeFocus="emit('goPracticeFocus', $event)"
      @goPractice="emit('goPractice', { subject: activeSubject })"
    />

    <section v-else class="card" aria-label="校考复盘工作台">
      <div class="card-head">
        <div>
          <h2>学校考试复盘</h2>
          <p class="card-sub">从学校考试失分出发，梳理错因与提醒卡，衔接下一步针对性练习。</p>
        </div>
      </div>

      <!-- 第一屏：校考台账目录（绝不把多场题目平铺在同一页） -->
      <template v-if="!activeExamGroup">
        <p v-if="!loading && examGroups.length === 0" class="muted" style="margin-top: 12px;">
          {{ SCHOOL_SUBJECT_LABELS[activeSubject] }}暂无需要复盘的校考失分记录。
        </p>

        <div v-else class="reflection-exam-catalog" aria-label="校考台账目录">
          <article
            v-for="eg in examGroups"
            :key="eg.examId"
            :class="['reflection-exam-tile', eg.pendingCount > 0 ? 'has-pending' : 'is-done']"
          >
            <div class="reflection-exam-tile-head">
              <b>{{ eg.examTitle }}</b>
              <span class="muted tiny">{{ eg.examDate }}</span>
            </div>
            <div class="reflection-exam-tile-stats">
              <span v-if="eg.pendingCount > 0" class="chip wait">
                待复盘 {{ eg.pendingCount }} 题
              </span>
              <span v-else class="chip good">本场已全部复盘 ✓</span>
              <span v-if="eg.needsRevisionCount > 0" class="chip wait">
                待再聊聊 {{ eg.needsRevisionCount }}
              </span>
              <span v-if="eg.completedCount > 0" class="chip subtle">
                已收好提醒卡 {{ eg.completedCount }} 题
              </span>
            </div>
            <div class="reflection-exam-tile-foot">
              <button
                type="button"
                :class="eg.pendingCount > 0 ? 'primary small' : 'ghost small'"
                @click="enterExam(eg.examId)"
              >
                {{ eg.pendingCount > 0 ? '进入本场复盘 →' : '查看提醒卡' }}
              </button>
            </div>
          </article>
        </div>
      </template>

      <!-- 第二屏：单场校考复盘专注页 -->
      <template v-else>
        <div class="reflection-breadcrumb">
          <button type="button" class="ghost small" @click="activeExamId = null">
            ← 返回校考台账
          </button>
          <div class="reflection-exam-meta">
            <b>{{ activeExamGroup.examTitle }}</b>
            <span class="muted tiny">{{ activeExamGroup.examDate }}</span>
            <span v-if="activeExamGroup.pendingCount > 0" class="chip wait">
              待复盘 {{ activeExamGroup.pendingCount }} 题
            </span>
            <span v-else class="chip good">本场已全部复盘 ✓</span>
          </div>
        </div>

        <div class="draft-toolbar">
          <div class="draft-filter-pills" role="group" aria-label="筛选复盘状态">
            <button
              type="button"
              :class="['chip-btn', filterMode === 'pending' ? 'selected' : '']"
              @click="filterMode = 'pending'"
            >
              待复盘 ({{ activeExamCounts.pending }})
            </button>
            <button
              type="button"
              :class="['chip-btn', filterMode === 'completed' ? 'selected' : '']"
              @click="filterMode = 'completed'"
            >
              已收好提醒卡 ({{ activeExamCounts.completed }})
            </button>
            <button
              type="button"
              :class="['chip-btn', filterMode === 'all' ? 'selected' : '']"
              @click="filterMode = 'all'"
            >
              全部失分题 ({{ activeExamCounts.all }})
            </button>
          </div>
        </div>

        <p v-if="activeExamFilteredItems.length === 0" class="muted" style="margin-top: 12px;">
          {{
            filterMode === 'pending'
              ? '本场错题都收好提醒卡了，可以切换「已收好提醒卡」回看或返回校考台账。'
              : '当前筛选下暂无失分记录。'
          }}
        </p>

        <div v-else-if="activeReflectionItem" class="wb-split-panel reflection-split">
          <div class="wb-list-col" role="tablist" aria-label="错题切换">
            <button
              v-for="tabItem in activeExamFilteredItems"
              :key="tabItem.item_id"
              type="button"
              role="tab"
              :aria-selected="activeReflectionItem.item_id === tabItem.item_id"
              :class="['wb-list-item', activeReflectionItem.item_id === tabItem.item_id ? 'active' : '']"
              @click="activeItemId = tabItem.item_id"
            >
              <div class="wb-list-item-top">
                <b>{{ formatQuestionLabelHeading(tabItem.question_label) }}</b>
                <span
                  :class="[
                    'reflection-tab-dot',
                    tabItem.reflection_status === 'completed'
                      ? 'is-done'
                      : tabItem.reflection_status === 'needs_revision'
                        ? 'is-chat'
                        : 'is-wait',
                  ]"
                  aria-hidden="true"
                />
              </div>
              <div class="wb-list-item-sub">
                <span>{{ tabItem.topic }}</span>
                <span class="bad-txt">失 {{ fmtPoints(tabItem.lost_points) }} 分</span>
              </div>
            </button>
          </div>

          <ul class="reflection-card-list wb-detail-col" aria-label="校考待复盘错题列表">
            <li
              v-for="it in [activeReflectionItem]"
              :key="it.item_id"
              :class="['reflection-card', `status-${it.reflection_status}`]"
            >
            <div class="reflection-card-head">
              <div class="reflection-title-group">
                <b>{{ formatQuestionLabelHeading(it.question_label) }}</b>
                <span class="chip">{{ it.topic }}</span>
                <span class="chip bad">
                  实得 {{ fmtPoints(it.earned_points) }} / {{ fmtPoints(it.max_points) }}（失 {{ fmtPoints(it.lost_points) }} 分）
                </span>
              </div>
              <span
                :class="[
                  'chip',
                  it.reflection_status === 'completed' ? 'good' : 'wait',
                ]"
              >
                {{
                  it.reflection_status === 'completed'
                    ? '提醒卡已收好 ✓'
                    : it.reflection_status === 'needs_revision'
                      ? '家长想和你再聊聊这题'
                      : '待复盘'
                }}
              </span>
            </div>

            <p v-if="it.return_reason" class="reflection-return-banner" role="alert">
              家长留言：{{ it.return_reason }}
            </p>

            <div class="reflection-stem-box">
              <details v-if="it.structured_content?.shared_material_text" class="reflection-shared-material">
                <summary class="tiny">展开共用阅读材料（{{ it.structured_content.shared_material_group || '材料' }}）</summary>
                <div class="reflection-stem-body"><RichText :text="it.structured_content.shared_material_text" /></div>
              </details>
              <div class="reflection-stem-row">
                <span class="reflection-stem-tag">题目内容</span>
                <div v-if="it.stem_excerpt" class="reflection-stem-body"><RichText :text="it.stem_excerpt" /></div>
                <p v-else class="reflection-stem-placeholder muted tiny">
                  对照纸质原卷 {{ formatQuestionLabelHeading(it.question_label) }}
                </p>
                <ul v-if="it.structured_content?.options?.length" class="reflection-options-list">
                  <li v-for="(opt, idx) in it.structured_content.options" :key="idx" class="tiny">
                    <RichText :text="opt" />
                  </li>
                </ul>
              </div>
              <div v-if="(it.assets || []).some(a => assetUrls[a.id])" class="reflection-asset-gallery">
                <button
                  v-for="a in (it.assets || []).filter(x => assetUrls[x.id])"
                  :key="a.id"
                  type="button"
                  class="reflection-asset-thumb"
                  @click="zoomImageUrl = assetUrls[a.id]"
                >
                  <img :src="assetUrls[a.id]" :alt="a.asset_kind" />
                  <span class="tiny muted">{{ a.asset_kind === 'handwriting_crop' ? '手写作答（点击放大）' : a.asset_kind === 'masked_sheet_fallback' ? '脱敏答题卡整页' : a.asset_kind === 'stem_fallback_crop' ? '原题完整截图（点击放大）' : '原题配图（点击放大）' }}</span>
                </button>
              </div>
              <div class="reflection-answer-compare">
                <div class="answer-panel correct">
                  <span class="reflection-stem-tag correct">✓ 正确答案</span>
                  <div v-if="it.correct_answer_excerpt" class="reflection-stem-body">
                    <RichText :text="it.correct_answer_excerpt" />
                  </div>
                  <p v-else class="reflection-stem-placeholder muted tiny">待补充或核对</p>
                  <div v-if="it.question_kind === 'subjective' && it.answer_states?.correct_answer_source !== 'k12100'" class="answer-draft-editor">
                    <textarea
                      v-model="answerDraftInputs[it.item_id]"
                      rows="2"
                      placeholder="填写你的规范解答或参考答案…"
                    />
                    <div class="reflection-actions">
                      <button type="button" class="ghost small" :disabled="answerDraftBusy[it.item_id]" @click="handleAnswerDraftAction(it, 'save_draft')">暂存草稿</button>
                      <button type="button" class="primary small" :disabled="answerDraftBusy[it.item_id]" @click="handleAnswerDraftAction(it, 'verify')">书童核验</button>
                      <button type="button" class="ghost small" :disabled="answerDraftBusy[it.item_id]" @click="handleAnswerDraftAction(it, 'request_manual_confirm')">申请人工确认</button>
                    </div>
                    <p v-if="it.answer_states?.correct_answer_verify?.reason" class="tiny muted">
                      {{ it.answer_states.correct_answer_verify.reason }}
                    </p>
                  </div>
                </div>
                <div class="answer-panel wrong">
                  <span class="reflection-stem-tag wrong">✗ 我的作答</span>
                  <div v-if="it.student_answer_excerpt" class="reflection-stem-body">
                    <RichText :text="it.student_answer_excerpt" />
                  </div>
                  <p v-else class="reflection-stem-placeholder muted tiny">未作答 / 见上方手写裁剪图</p>
                </div>
              </div>

              <!-- 主观题 Step Rubric 采分点对照与针对性纠错 -->
              <div v-if="it.question_kind === 'subjective'" class="reflection-rubric-box">
                <div class="space-between">
                  <span class="tiny"><strong>主观题采分点对照</strong></span>
                  <button type="button" class="ghost small" :disabled="rubricBusy[it.item_id] || isSubjectiveAnswerBlocked(it)" @click="handleDiagnoseRubric(it)">
                    {{ it.reflection_rubric ? '重新生成采分点' : '生成采分点对照' }}
                  </button>
                </div>
                <template v-if="it.reflection_rubric">
                  <p class="tiny muted">{{ it.reflection_rubric.ai_disclaimer }}</p>
                  <div v-if="it.reflection_rubric.ethics_breakdown" class="tiny">
                    <p>教材定位：{{ it.reflection_rubric.ethics_breakdown.textbook_location }}</p>
                    <p>知识运用：{{ it.reflection_rubric.ethics_breakdown.knowledge_application }}</p>
                  </div>
                  <ul class="reflection-rubric-steps">
                    <li v-for="st in it.reflection_rubric.step_evaluations" :key="st.step_id" class="tiny">
                      <strong>[{{ st.max_points }}分]</strong> {{ st.requirement }}
                    </li>
                  </ul>
                  <div v-for="tk in it.reflection_rubric.targeted_tasks" :key="tk.id" class="tiny">
                    <label>
                      <input type="checkbox" :checked="tk.completed" :disabled="rubricBusy[it.item_id]" @change="handleToggleTargetedTask(it, tk.id)" />
                      {{ tk.label }}
                    </label>
                  </div>
                </template>
              </div>

              <!-- 四态能力边界提示 -->
              <div v-if="it.capability_boundary" class="reflection-boundary-bar tiny">
                <span class="chip subtle">{{ it.capability_boundary.reflection_completed ? '① 复盘完成' : '① 待复盘' }}</span>
                <span class="chip subtle">{{ it.capability_boundary.targeted_correction_completed ? '② 纠错完成' : '② 待纠错' }}</span>
                <span class="chip subtle">{{ it.capability_boundary.boundary_label }}</span>
              </div>
              <p v-if="isSubjectiveAnswerBlocked(it)" class="reflection-reject-alert tiny" role="alert">
                主观题需先完成正确答案核验（或等待管理端人工确认），才能生成采分点与提交正式复盘（当前可先暂存草稿）。
              </p>
              <p v-else-if="isSubjectiveCorrectionBlocked(it)" class="reflection-reject-alert tiny" role="alert">
                请先生成采分点对照并勾选完成针对性纠错任务，再提交本题正式复盘。
              </p>
            </div>

            <!-- 已完成且未开启编辑：展示清爽的「给下次的提醒卡」 -->
            <div
              v-if="it.reflection_status === 'completed' && drafts[it.item_id] && !drafts[it.item_id].editingCompleted"
              class="reflection-reminder-card"
            >
              <div class="reflection-reminder-head">
                <span class="chip subtle">{{ getSchoolErrorCategoryLabel(it.error_category) }}</span>
              </div>
              <div class="reflection-reminder-block">
                <span class="reflection-label">给下次的提醒</span>
                <p class="reflection-reminder-fix">{{ it.fix_strategy }}</p>
              </div>
              <div class="reflection-reminder-block">
                <span class="muted tiny">当时卡点</span>
                <p class="reflection-reminder-stuck muted tiny">{{ it.stuck_point }}</p>
              </div>
            </div>

            <!-- 三步引导 / 书童陪你想 双轨工作区 -->
            <div v-else-if="drafts[it.item_id]" class="reflection-form">
              <div class="reflection-mode-bar" role="group" :aria-label="`${formatQuestionLabelHeading(it.question_label)} 复盘方式`">
                <button
                  type="button"
                  :class="['chip-btn', drafts[it.item_id].mode === 'guide' ? 'selected' : '']"
                  @click="drafts[it.item_id].mode = 'guide'"
                >
                  三步引导卡片
                </button>
                <button
                  type="button"
                  :class="['chip-btn coach-toggle', drafts[it.item_id].mode === 'coach' ? 'selected' : '']"
                  @click="drafts[it.item_id].mode = 'coach'"
                >
                  <img class="coach-mini-icon" src="/icons/apple-touch-icon.png" alt="" aria-hidden="true" width="16" height="16" />
                  <span>
                    书童陪你想{{ (it.coach_turn_count ?? 0) > 0 ? `（${it.coach_turn_count} 条对话）` : '' }}
                  </span>
                </button>
              </div>

              <ReflectionCoachPanel
                v-if="drafts[it.item_id].mode === 'coach'"
                :client="client"
                :item-id="it.item_id"
                :question-heading="formatQuestionLabelHeading(it.question_label)"
                :scene-hint="drafts[it.item_id].scene"
                @back-to-guide="drafts[it.item_id].mode = 'guide'"
                @apply-draft="draft => applyCoachDraft(it.item_id, draft)"
                @turns-updated="cnt => updateCoachTurnCount(it.item_id, cnt)"
              />

              <template v-else>
                <p v-if="drafts[it.item_id].coachDraftHint" class="reflection-coach-hint">
                  {{ drafts[it.item_id].coachDraftHint }}
                </p>

                <div class="reflection-step-bar" role="group" :aria-label="`${formatQuestionLabelHeading(it.question_label)} 复盘步骤`">
                <button
                  type="button"
                  :class="['reflection-step-pill', drafts[it.item_id].step === 1 ? 'active' : 'done']"
                  @click="goStep(it.item_id, 1)"
                >
                  ① 回到考场
                </button>
                <button
                  type="button"
                  :class="[
                    'reflection-step-pill',
                    drafts[it.item_id].step === 2 ? 'active' : drafts[it.item_id].step > 2 ? 'done' : '',
                  ]"
                  @click="goStep(it.item_id, 2)"
                >
                  ② 找到那一步
                </button>
                <button
                  type="button"
                  :class="['reflection-step-pill', drafts[it.item_id].step === 3 ? 'active' : '']"
                  @click="goStep(it.item_id, 3)"
                >
                  ③ 给下次的提醒
                </button>
              </div>

              <!-- 第 1 步：回到考场 -->
              <div v-if="drafts[it.item_id].step === 1" class="reflection-guide-step">
                <p class="reflection-label">做这题时，当时更像哪种情况？</p>
                <div class="reflection-scene-grid">
                  <button
                    v-for="sc in REFLECTION_SCENE_OPTIONS"
                    :key="sc.value"
                    type="button"
                    :class="['reflection-scene-btn', drafts[it.item_id].scene === sc.value ? 'selected' : '']"
                    @click="chooseScene(it.item_id, sc.value)"
                  >
                    <b>{{ sc.label }}</b>
                    <span>{{ sc.hint }}</span>
                  </button>
                </div>
              </div>

              <!-- 第 2 步：找到那一步 -->
              <div v-else-if="drafts[it.item_id].step === 2" class="reflection-guide-step">
                <div class="reflection-cat-group">
                  <span class="reflection-label">更像哪一类卡点？（选一项）</span>
                  <div class="reflection-cat-pills" role="group" :aria-label="`${formatQuestionLabelHeading(it.question_label)} 错因分类`">
                    <button
                      v-for="entry in getOrderedCategoriesForScene(drafts[it.item_id].scene)"
                      :key="entry.category"
                      type="button"
                      :class="[
                        'chip-btn',
                        drafts[it.item_id].errorCategory === entry.category ? 'selected' : '',
                        entry.recommended ? 'recommended' : '',
                      ]"
                      @click="drafts[it.item_id].errorCategory = entry.category; drafts[it.item_id].feedback = ''"
                    >
                      {{ getSchoolErrorCategoryLabel(entry.category) }}
                      <em v-if="entry.recommended" class="reflection-rec-tag">常见</em>
                    </button>
                  </div>
                </div>

                <div v-if="drafts[it.item_id].errorCategory" class="reflection-starter-box">
                  <span class="muted tiny">不知道怎么开头？点一句接下去写（可自由修改）：</span>
                  <div class="reflection-starter-chips">
                    <button
                      v-for="st in getStuckStarters(drafts[it.item_id].errorCategory)"
                      :key="st"
                      type="button"
                      class="chip-btn starter"
                      @click="appendStarter('stuckPoint', it.item_id, st)"
                    >
                      + {{ st }}
                    </button>
                  </div>
                </div>

                <label class="reflection-field">
                  <span>说说当时卡在哪一步</span>
                  <textarea
                    v-model="drafts[it.item_id].stuckPoint"
                    rows="2"
                    maxlength="300"
                    :aria-label="`${formatQuestionLabelHeading(it.question_label)} 当时卡在哪一步`"
                    placeholder="用自己的话写下具体漏了哪个条件、或哪一步算岔了…"
                    @input="drafts[it.item_id].feedback = ''"
                  />
                </label>

                <p v-if="drafts[it.item_id].feedback" class="reflection-reject-alert" role="alert">
                  {{ drafts[it.item_id].feedback }}
                </p>

                <div class="reflection-actions space-between">
                  <button type="button" class="ghost small" @click="goStep(it.item_id, 1)">
                    ← 回到考场
                  </button>
                  <button type="button" class="primary small" @click="goStep(it.item_id, 3)">
                    下一步：写给下次的自己 →
                  </button>
                </div>
              </div>

              <!-- 第 3 步：给下次的自己一张提醒卡 -->
              <div v-else class="reflection-guide-step">
                <div class="reflection-starter-box">
                  <span class="muted tiny">用「如果…我就先…」定一个下次能直接用上的小动作：</span>
                  <div class="reflection-starter-chips">
                    <button
                      v-for="st in FIX_STARTERS"
                      :key="st"
                      type="button"
                      class="chip-btn starter"
                      @click="appendStarter('fixStrategy', it.item_id, st)"
                    >
                      + {{ st }}
                    </button>
                  </div>
                </div>

                <label class="reflection-field">
                  <span>给下次遇到同类题的自己留一句提醒</span>
                  <textarea
                    v-model="drafts[it.item_id].fixStrategy"
                    rows="2"
                    maxlength="300"
                    :aria-label="`${formatQuestionLabelHeading(it.question_label)} 给下次的提醒`"
                    placeholder="如果再看到…，我就先…；做完后我用…检查。"
                    @input="drafts[it.item_id].feedback = ''"
                  />
                </label>

                <p v-if="drafts[it.item_id].feedback" class="reflection-reject-alert" role="alert">
                  {{ drafts[it.item_id].feedback }}
                </p>

                <div class="reflection-actions space-between">
                  <button type="button" class="ghost small" @click="goStep(it.item_id, 2)">
                    ← 上一步
                  </button>
                  <div class="reflection-actions">
                    <button
                      v-if="it.reflection_status === 'completed'"
                      type="button"
                      class="ghost small"
                      @click="drafts[it.item_id].editingCompleted = false"
                    >
                      取消
                    </button>
                    <button
                      type="button"
                      class="primary small"
                      :disabled="drafts[it.item_id].submitting || isSubjectiveAnswerBlocked(it) || isSubjectiveCorrectionBlocked(it)"
                      @click="submitReflection(it)"
                    >
                      {{
                        drafts[it.item_id].submitting
                          ? '正在收好…'
                          : it.reflection_status === 'completed'
                            ? '更新提醒卡 ✓'
                            : '收好提醒卡 ✓'
                      }}
                    </button>
                  </div>
                </div>
              </div>
              </template>
            </div>
            </li>
          </ul>
        </div>
      </template>
    </section>
    <div v-if="zoomImageUrl" class="reflection-zoom-backdrop" role="dialog" aria-modal="true" @click.self="zoomImageUrl = null">
      <div class="reflection-zoom-dialog">
        <img :src="zoomImageUrl" alt="题目或作答放大图" />
        <button type="button" class="primary small" @click="zoomImageUrl = null">关闭大图</button>
      </div>
    </div>
  </div>
</template>
