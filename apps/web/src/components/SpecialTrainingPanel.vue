<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import {
  ApiError, describeError, type ApiClient, type LearningContext, type P2PoolItem,
  type P2Session, type P2SessionItem, type P2Stage, type StudentSchoolReflectionItem, type TextbookIndex,
} from '../api'
import {
  P2_TIMED_BUDGET_MINUTES,
  P2_TIMED_BUDGET_SECONDS,
  getMathRailStep,
  mergeP2Drafts,
  p2ElapsedLabel,
  p2NextStage,
  p2RemainingLabel,
  isP2SessionResumable,
  type P2Draft,
} from '../specialTrainingState'
import { P2_STAGE_LABELS } from '../copy'
import { RichText } from '../rich'
import TextbookIndexPanel from './TextbookIndexPanel.vue'

const props = defineProps<{
  client: ApiClient
  subject: 'math' | 'ethics'
  learningContext?: LearningContext | null
  autoRestoreSessionId?: string | null
  embeddedInWorkspace?: boolean
}>()
const emit = defineEmits<{
  (e: 'backHome'): void
  (e: 'sessionLockChange', locked: boolean): void
}>()
const specialty = computed(() => props.subject === 'math' ? 'math_function' : 'ethics_open_book')
const expanded = ref(props.embeddedInWorkspace || props.subject === 'ethics' || Boolean(props.learningContext?.specialty) || Boolean(props.autoRestoreSessionId))
const ethicsStepIdx = ref(0)
const ethicsStepKeys = ['retrieval', 'matching', 'application', 'expression'] as const
const pool = ref<P2PoolItem[]>([]), history = ref<P2Session[]>([])
const session = ref<P2Session | null>(null), stage = ref<P2Stage>(props.subject === 'math' ? 'correction' : 'open_book')
const selected = ref<string[]>([]), historyId = ref(''), sourceItemId = ref(props.learningContext?.itemId ?? props.learningContext?.sourceItemIds?.[0] ?? '')
const goalId = ref(props.learningContext?.goalId ?? null), predecessorId = ref<string | null>(null)
const sources = ref<StudentSchoolReflectionItem[]>([]), index = ref<TextbookIndex | null>(null)
const drafts = ref<Record<string, P2Draft>>({}), scores = ref<Record<string, Record<string, string>>>({})
const dirty = new Set<string>()
const transitioning = ref(false)
const busy = ref(false), loading = ref(false), error = ref(''), feedback = ref('')
let generation = 0, disposed = false
let queue: Promise<unknown> = Promise.resolve()
const stages: Record<P2Stage, string> = {
  correction: P2_STAGE_LABELS.correction,
  variation: P2_STAGE_LABELS.variation,
  timed: P2_STAGE_LABELS.timed,
  open_book: P2_STAGE_LABELS.open_book,
}
const ethicsLabels = {retrieval: '知识检索', matching: '知识匹配及理由', application: '材料运用', expression: '规范答题'}
const eligiblePool = computed(() => pool.value.filter(q => q.pool === (stage.value === 'timed' ? 'reserved' : 'training')))
const selectedBudget = computed(() => pool.value.filter(q => selected.value.includes(q.id)).reduce((sum, q) => sum + q.budget_seconds, 0))
const successor = computed(() => session.value?.status === 'sealed' ? p2NextStage(session.value.stage) : null)
const isTimed = computed(() => session.value?.stage === 'timed')
const canWrite = computed(() => session.value?.status === 'active')
const title = computed(() => props.subject === 'math' ? '数学函数专项训练' : '道法开卷专项训练')
const ethicsMetadataNote = computed(() => {
  const incomplete = (index.value?.books ?? []).filter(b => b.source_completeness === 'incomplete')
  if (incomplete.length > 0) {
    const names = incomplete.map(b => `${b.grade}年级${b.volume_label}`).join('、')
    return `${names}部分版本元数据待核实；正式知识点映射待审核。道法不与四科知识图谱混用。`
  }
  return '道法以已核实教材目录、开卷四步规范训练与学校考试证据观察为主，不与四科知识图谱混用。'
})
const sessionBudgetSeconds = computed(() =>
  session.value?.budget_ms ? Math.floor(session.value.budget_ms / 1000) : P2_TIMED_BUDGET_SECONDS,
)

function accept(next: P2Session) {
  const frozenUnsaved = next.status === 'sealed' && dirty.size > 0
  drafts.value = mergeP2Drafts(next.items, drafts.value, dirty, next.status === 'sealed')
  if (next.status === 'sealed') dirty.clear()
  for (const item of next.items) {
    if (!scores.value[item.id] || item.scores) scores.value[item.id] = {...item.scores}
  }
  session.value = next
  historyId.value = next.id
  history.value = [next, ...history.value.filter(row => row.id !== next.id)]
  if (frozenUnsaved) feedback.value = '本轮已经封卷；仅冻结截止前服务端已接收的草稿。未保存内容未计入最终作答。'
}
function edit(itemId: string) {
  dirty.add(itemId)
  feedback.value = '有修改尚未保存到服务端。'
}
function serial<T>(fn: () => Promise<T>): Promise<T> {
  const task = queue.then(fn)
  queue = task.catch(() => undefined)
  return task
}
async function handleError(cause: unknown) {
  if (disposed) return
  error.value = describeError(cause)
  if (cause instanceof ApiError && cause.status === 409 && session.value) {
    try { accept(await props.client.p2Session(session.value.id)) } catch { /* Preserve the original conflict. */ }
    error.value += '；已重新读取会话，请确认状态后重试。'
  }
}
async function flushDrafts() {
  for (const id of [...dirty]) {
    const current = session.value
    if (!current || current.status !== 'active') return
    const draft = drafts.value[id]
    if (!draft) continue
    const snapshot = JSON.stringify(draft)
    const next = await props.client.p2Draft(current.id, {
      item_id: id, answer: props.subject === 'ethics' ? draft.ethics.expression : draft.answer, expected_revision: current.revision,
      error_reason: draft.errorReason, ...(props.subject === 'ethics' ? {ethics_steps: {...draft.ethics}} : {}),
    })
    if (JSON.stringify(drafts.value[id]) === snapshot) dirty.delete(id)
    accept(next)
  }
  if (!dirty.size) feedback.value = '草稿已保存到服务端。'
}
async function save() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { await serial(flushDrafts) } catch (e) { await handleError(e) }
  finally { busy.value = false }
}
async function action(actionName: 'resume' | 'renew' | 'pause' | 'seal') {
  if (busy.value) return
  busy.value = true
  transitioning.value = true
  error.value = ''
  try {
    await serial(async () => {
      if (!session.value) return
      if (actionName !== 'resume') await flushDrafts()
      const current = session.value
      accept(await props.client.p2Action(current.id, actionName, current.revision))
      if (actionName === 'seal') feedback.value = '作答已冻结，可以开始逐采分点训练自检。'
    })
  } catch (e) { await handleError(e) }
  finally { busy.value = false; transitioning.value = false }
}
async function load() {
  const version = ++generation
  loading.value = true
  error.value = ''
  try {
    const [questions, rows] = await Promise.all([props.client.p2Pool(specialty.value), props.client.p2Sessions(props.subject)])
    if (disposed || version !== generation) return
    pool.value = questions
    history.value = rows
    historyId.value = rows[0]?.id ?? ''
    if (props.subject === 'math') {
      const result = await props.client.schoolExamReflections('math')
      if (disposed || version !== generation) return
      sources.value = result.items.filter(row => row.lost_points > 0)
    } else {
      const result = await props.client.textbookIndex()
      if (disposed || version !== generation) return
      index.value = result
    }
    if (!goalId.value) {
      const growth = await props.client.growthStatus(props.subject)
      if (!disposed && version === generation) goalId.value = growth.current_goal?.id ?? null
    }
    if (props.autoRestoreSessionId && (!session.value || session.value.id !== props.autoRestoreSessionId)) {
      const target = rows.find(r => r.id === props.autoRestoreSessionId)
      if (target) {
        historyId.value = target.id
        accept(await props.client.p2Session(target.id))
      }
    }
  } catch (e) { if (version === generation) error.value = describeError(e) }
  finally { if (version === generation) loading.value = false }
}
async function start() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await serial(async () => {
      dirty.clear()
      drafts.value = {}
      scores.value = {}
      const created = await props.client.p2Create({specialty: specialty.value, stage: stage.value,
        goal_id: goalId.value, source_item_id: sourceItemId.value || null,
        predecessor_id: predecessorId.value, question_version_ids: selected.value})
      accept(created)
      feedback.value = '会话已保存；请点击继续作答。'
    })
  } catch (e) { await handleError(e) }
  finally { busy.value = false }
}
async function restore() {
  if (busy.value || !historyId.value) return
  busy.value = true
  error.value = ''
  try {
    const id = historyId.value
    await serial(async () => {
      if (session.value?.status === 'active') {
        await flushDrafts()
        accept(await props.client.p2Action(session.value.id, 'pause', session.value.revision))
      }
      dirty.clear(); drafts.value = {}; scores.value = {}
      accept(await props.client.p2Session(id))
      feedback.value = '已恢复服务端保存的进度。限时检验须主动继续后才重新计时。'
    })
  } catch (e) { await handleError(e) }
  finally { busy.value = false }
}
function returnToPool() {
  if (session.value?.status !== 'sealed') return
  sourceItemId.value = session.value.source_item_id ?? ''
  goalId.value = session.value.goal_id
  stage.value = props.subject === 'math' ? 'correction' : 'open_book'
  predecessorId.value = null
  session.value = null
  selected.value = []
  error.value = ''; feedback.value = ''
}
function nextStage() {
  if (!session.value || !successor.value) return
  predecessorId.value = session.value.id
  sourceItemId.value = session.value.source_item_id ?? ''
  goalId.value = session.value.goal_id
  stage.value = successor.value
  session.value = null
  selected.value = []
  error.value = ''; feedback.value = ''
}
async function selfCheck(item: P2SessionItem) {
  if (busy.value || !session.value || !item.rubric_hash) return
  busy.value = true
  error.value = ''
  try {
    await serial(async () => {
      if (!session.value) return
      accept(await props.client.p2SelfCheck(session.value.id, {
        item_id: item.id, scores: {...scores.value[item.id]}, rubric_hash: item.rubric_hash!,
      }))
      feedback.value = '逐采分点训练自检已保存。'
    })
  } catch (e) { await handleError(e) }
  finally { busy.value = false }
}
function location(item: P2SessionItem) {
  const id = item.index_entry_id ?? pool.value.find(q => q.id === item.question_version_id)?.index_entry_id
  return index.value?.entries.find(entry => entry.id === id)
}
async function heartbeat() {
  if (!session.value || session.value.status !== 'active' || busy.value || disposed || document.hidden) return
  busy.value = true
  try {
    await serial(async () => {
      await flushDrafts()
      if (session.value?.status === 'active' && session.value.stage === 'timed') {
        accept(await props.client.p2Action(session.value.id, 'renew', session.value.revision))
      }
    })
  } catch (e) { await handleError(e) }
  finally { busy.value = false }
}
function visibilityChanged() {
  if (document.hidden && session.value?.status === 'active' && !busy.value) void action('pause')
}
document.addEventListener('visibilitychange', visibilityChanged)
const timer = setInterval(() => { void heartbeat() }, 5000)
watch(expanded, value => { if (value && !pool.value.length && !loading.value) void load() }, {immediate: true})
watch(
  () => [props.subject, props.autoRestoreSessionId] as const,
  ([nextSubj, nextRestore], [prevSubj]) => {
    if (nextSubj !== prevSubj) {
      session.value = null
      selected.value = []
      predecessorId.value = null
      goalId.value = props.learningContext?.subject === nextSubj ? (props.learningContext?.goalId ?? null) : null
      sourceItemId.value = props.learningContext?.subject === nextSubj
        ? (props.learningContext?.itemId ?? props.learningContext?.sourceItemIds?.[0] ?? '')
        : ''
      stage.value = nextSubj === 'math' ? 'correction' : 'open_book'
      ethicsStepIdx.value = 0
      expanded.value = true
      void load()
    } else if (nextRestore && (!session.value || session.value.id !== nextRestore)) {
      historyId.value = nextRestore
      void restore()
    }
  },
)
watch(
  session,
  s => {
    const locked = Boolean(s && s.stage === 'timed' && s.status === 'active')
    emit('sessionLockChange', locked)
  },
  { immediate: true, deep: true },
)
const mathRailStep = computed(() => getMathRailStep(stage.value, session.value))
const railSteps = computed(() => props.subject === 'math'
  ? [
      { label: '原题纠错', desc: '理解原来的错误' },
      { label: '同类变式', desc: '掌握相同方法' },
      { label: '限时检验', desc: '独立作答与自检' },
      { label: '完成本轮', desc: '等待后续考试观察' },
    ]
  : [
      { label: '知识检索', desc: '找到教材依据' },
      { label: '知识匹配', desc: '说明为什么适用' },
      { label: '材料运用', desc: '联系材料作分析' },
      { label: '规范答题', desc: '整理完整表达' },
      { label: '完成本轮', desc: '保存训练记录' },
    ])
const currentRailStep = computed(() => {
  if (props.subject === 'math') return mathRailStep.value
  if (session.value?.status === 'sealed') return 4
  return ethicsStepIdx.value
})
function goEthicsStep(idx: number) {
  ethicsStepIdx.value = Math.max(0, Math.min(3, idx))
  if (session.value?.status === 'active' && dirty.size > 0) void save()
}
onBeforeUnmount(() => {
  disposed = true
  generation++
  clearInterval(timer)
  document.removeEventListener('visibilitychange', visibilityChanged)
  // A best-effort exit pause; an interrupted request still has a server-side lease capped at 30s.
  void serial(async () => {
    if (session.value?.status !== 'active') return
    try {
      await flushDrafts()
      if (session.value?.status === 'active') await props.client.p2Action(session.value.id, 'pause', session.value.revision)
    } catch { /* A client-only draft must never be reported as persisted. */ }
  })
})
</script>

<template>
  <div class="view-stack">
    <button v-if="embeddedInWorkspace" type="button" class="back-link-btn" @click="emit('backHome')">
      ‹ 返回学习
    </button>
    <div :class="embeddedInWorkspace ? 'step-rail-layout' : ''">
      <aside v-if="embeddedInWorkspace" class="card rail-panel" aria-label="本轮学习路径">
        <h3>本轮学习路径</h3>
        <div class="rail-list">
          <div
            v-for="(st, idx) in railSteps"
            :key="st.label"
            :class="['rail-step-item', idx === currentRailStep ? 'on' : '', idx < currentRailStep ? 'done' : '']"
          >
            <span class="rail-num">{{ idx < currentRailStep ? '✓' : idx + 1 }}</span>
            <span>
              <b>{{ st.label }}</b>
              <small>{{ st.desc }}</small>
            </span>
          </div>
        </div>
      </aside>
      <section class="card p2-training" :aria-label="title" :aria-busy="loading">
        <div class="card-head">
          <div><h2>{{ title }}</h2><p class="card-sub">{{ subject === 'math' ? `纠错 → 同类变式 → ${P2_TIMED_BUDGET_MINUTES}分钟限时独立检验` : '知识检索 → 知识匹配及理由 → 材料运用 → 规范答题' }}</p></div>
          <button v-if="!session && !embeddedInWorkspace" type="button" class="ghost small" :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? '收起专项训练' : '展开专项训练' }}</button>
        </div>
        <template v-if="expanded">
          <p class="muted">训练结果标记为“训练自检”，不写入学校考试成绩或客观知识掌握证据。</p>
          <p v-if="subject === 'math'" class="small muted">累计有效作答预算{{ P2_TIMED_BUDGET_SECONDS }}秒；显式暂停，断网最多计入剩余30秒租约。此为训练计时。</p>
          <p v-else class="small muted">{{ ethicsMetadataNote }}</p>
          <p v-if="error" class="form-error" role="alert">{{ error }}</p>
          <p v-if="feedback" role="status">{{ feedback }}</p>
          <div v-if="!session && !loading">
            <template v-if="history.length">
              <label :for="`p2-history-${subject}`">已保存专项会话</label>
              <select :id="`p2-history-${subject}`" v-model="historyId"><option v-for="(row, rowIndex) in history" :key="row.id" :value="row.id">{{ stages[row.stage] }} · {{ isP2SessionResumable(row) && row.status === 'sealed' ? '已封卷 · 待完成自检' : row.status === 'sealed' ? '已封卷' : '可恢复' }} · 最近第{{ rowIndex + 1 }}轮</option></select>
              <button type="button" class="ghost small" :disabled="busy" @click="restore">恢复所选会话</button>
            </template>
        <h3>{{ stages[stage] }}</h3>
        <p v-if="goalId">已关联学科目标。</p>
        <template v-if="subject === 'math' && stage === 'correction'">
          <label for="p2-source-item">原校考失分问题</label>
          <select id="p2-source-item" v-model="sourceItemId"><option value="">请选择已确认失分问题</option><option v-for="row in sources" :key="row.item_id" :value="row.item_id">{{ row.exam_title }} · {{ row.question_label }} · {{ row.earned_points }}/{{ row.max_points }}</option></select>
        </template>
        <p v-if="subject === 'math' && stage === 'correction' && !sources.length">尚无已确认校考失分问题，请先在校考复盘核实原题。</p>
        <p v-if="stage !== 'correction' && !eligiblePool.length">题源不足：当前没有可用于本阶段的已审核题目。保留题不会用于纠错和变式。</p>
        <fieldset v-if="stage !== 'correction' && eligiblePool.length"><legend>本轮题目</legend><label v-for="row in eligiblePool" :key="row.id" class="p2-pool-row"><input v-model="selected" type="checkbox" :value="row.id" :disabled="busy" />{{ row.label }}<span v-if="stage === 'timed'"> · 预算{{ row.budget_seconds }}秒</span></label></fieldset>
        <p v-if="stage === 'timed'">所选题预算 {{ selectedBudget }} / {{ P2_TIMED_BUDGET_SECONDS }}秒。保留题仍须通过服务端跨版本未曝光核验。</p>
        <button type="button" class="primary small" :disabled="busy || (stage !== 'correction' && !selected.length) || (stage === 'correction' && !sourceItemId) || (stage === 'timed' && selectedBudget !== P2_TIMED_BUDGET_SECONDS)" @click="start">{{ stage === 'correction' ? '开始纠错训练' : `开始${stages[stage]}` }}</button>
        <button type="button" class="ghost small" :disabled="busy || loading" @click="load">刷新题池与进度</button>
      </div>
      <div v-if="session">
        <h3>{{ stages[session.stage] }} · {{ session.status === 'sealed' ? '已封卷' : session.status === 'active' ? '作答中' : '已暂停' }}</h3>
        <div v-if="isTimed" class="timer-banner" role="status">
          <span>服务端累计有效作答：{{ p2ElapsedLabel(session.used_ms) }} / {{ p2ElapsedLabel(sessionBudgetSeconds * 1000) }}</span>
          <strong class="timer-countdown">剩余 {{ p2RemainingLabel(session.used_ms, sessionBudgetSeconds) }}</strong>
        </div>
        <p v-if="session.source_item_id">原校考失分问题关联已保存。</p>
        <article v-if="session.source_question && session.status !== 'paused'" class="card" aria-label="原校考失分题依据">
          <h4>{{ session.source_question.exam_title ?? '原校考' }} · {{ session.source_question.question_label }} · {{ session.source_question.earned_points }}/{{ session.source_question.max_points }}分</h4>
          <p>以下为已确认的原校考题目及本人作答，纠错记录与其持久关联。</p>
          <RichText :text="session.source_question.stem ?? '原校考题干尚未确认，请先在校考管理中核实。'" />
          <p>本人原作答：</p><RichText :text="session.source_question.student_answer || '暂无已确认的原作答文本'" />
        </article>
        <p v-if="session.predecessor_id">前序训练阶段关联已保存。</p>
        <button v-if="session.status === 'paused'" type="button" class="primary small" :disabled="busy" @click="action('resume')">继续作答</button>
        <template v-if="session.status === 'active'">
          <button type="button" class="ghost small" :disabled="busy" @click="save">保存当前作答</button>
          <button type="button" class="ghost small" :disabled="busy" @click="action('pause')">暂停并保存</button>
          <button type="button" class="primary small" :disabled="busy" @click="action('seal')">手动封卷</button>
        </template>
        <p v-if="session.status === 'paused'">已遮蔽题面；请主动继续。只有服务端接收的草稿能在封卷时冻结。</p>
        <template v-else>
          <article v-for="(item, position) in session.items" :key="item.id" class="card" :aria-label="`专项第${position + 1}题`">
            <h4>第{{ position + 1 }}题<span v-if="isTimed"> · 预算{{ item.budget_seconds }}秒</span></h4>
            <RichText :text="item.stem" />
            <p v-if="subject === 'ethics' && location(item)">教材：{{ location(item)!.chapter }} · 印刷页{{ location(item)!.page }} · 物理页{{ location(item)!.pdf_page }} · 知识点映射待审核</p>
            <template v-if="canWrite && drafts[item.id]">
              <label v-if="subject === 'math'">{{ session.stage === 'correction' ? '原校考题修正作答' : `第${position + 1}题作答` }}<textarea v-model="drafts[item.id]!.answer" rows="6" :disabled="transitioning" @input="edit(item.id)" /></label>
              <label v-if="session.stage === 'correction'">错误原因及修正说明<textarea v-model="drafts[item.id]!.errorReason" rows="3" :disabled="transitioning" @input="edit(item.id)" /></label>
              <template v-if="subject === 'ethics'">
                <div class="p2-wizard-tabs" role="tablist" aria-label="道法开卷四步向导">
                  <button
                    v-for="(k, kIdx) in ethicsStepKeys"
                    :key="k"
                    type="button"
                    role="tab"
                    :aria-selected="ethicsStepIdx === kIdx"
                    :class="['chip-btn', ethicsStepIdx === kIdx ? 'selected' : '']"
                    @click="goEthicsStep(kIdx)"
                  >
                    {{ kIdx + 1 }}. {{ ethicsLabels[k] }}
                  </button>
                </div>
                <div v-for="(k, kIdx) in ethicsStepKeys" v-show="ethicsStepIdx === kIdx" :key="k" class="p2-wizard-step">
                  <label>{{ ethicsLabels[k] }}<textarea v-model="drafts[item.id]!.ethics[k]" rows="4" :disabled="transitioning" @input="edit(item.id)" /></label>
                  <span v-if="item.prompts?.[k]" class="muted small">{{ item.prompts[k] }}</span>
                  <div class="actions">
                    <button v-if="kIdx > 0" type="button" class="ghost small" @click="goEthicsStep(kIdx - 1)">上一步</button>
                    <button v-if="kIdx < 3" type="button" class="primary small" @click="goEthicsStep(kIdx + 1)">暂存并进入下一步 →</button>
                  </div>
                </div>
              </template>
            </template>
            <div v-if="session.status === 'sealed'" class="p2-sealed-grid">
              <div class="p2-sealed-answer">
                <p><b>冻结作答：</b></p><RichText :text="item.draft || '未作答，计零分'" />
                <dl v-if="subject === 'ethics' && item.ethics_steps"><template v-for="(label,key) in ethicsLabels" :key="key"><dt>{{ label }}</dt><dd>{{ item.ethics_steps[key] || '未填写' }}</dd></template></dl>
                <details v-if="session.stage !== 'correction'"><summary>查看参考答案与采分要求</summary><RichText :text="item.reference_answer ?? '参考答案缺失，暂不能完成自检'" /></details>
              </div>
              <div class="p2-sealed-rubric">
                <form v-if="item.rubric?.length && item.rubric_hash" @submit.prevent="selfCheck(item)">
                  <fieldset><legend>第{{ position + 1 }}题逐采分点训练自检</legend>
                    <div v-for="step in item.rubric" :key="step.id">
                      <label>{{ step.requirement }}（满分{{ step.max_points }}）<input v-model="scores[item.id]![step.id]" type="number" min="0" :max="step.max_points" step="0.01" required :disabled="busy || Boolean(item.scores)" /></label>
                      <p class="muted">典型遗漏：{{ step.omission }}；等价解法：{{ step.equivalent }}</p>
                    </div>
                  </fieldset>
                  <button type="submit" class="primary small" :disabled="busy || Boolean(item.scores)">{{ item.scores ? '本题自检已保存' : `保存第${position + 1}题自检` }}</button>
                </form>
                <p v-else-if="session.stage !== 'correction'">缺少有效采分细则，不得判定训练达标。</p>
                <p v-else>已保存原题修正及错误原因，可以继续同类变式。</p>
              </div>
            </div>
          </article>
        </template>
        <section v-if="session.status === 'sealed' && session.stage !== 'correction' && session.result" aria-label="训练自检结果">
          <h4>训练自检</h4><p>{{ session.result.message }}</p>
          <p v-if="session.result.complete">{{ session.result.earned }} / {{ session.result.max_points }} 分</p>
          <p v-else>逐项自检尚未完成，不判定训练达标。</p>
          <ul v-if="session.result.missing_steps.length"><li v-for="step in session.result.missing_steps" :key="step">{{ step }}</li></ul>
        </section>
        <button v-if="session.status === 'sealed'" type="button" class="ghost small" :disabled="busy" @click="returnToPool">{{ session.result?.complete && session.result.passed === false ? '针对失分步骤再训练' : '返回专项题池' }}</button>
        <button v-if="successor" type="button" class="primary small" :disabled="busy" @click="nextStage">{{ successor === 'variation' ? '进入同类变式' : '进入限时独立检验' }}</button>
      </div>
      <details v-if="subject === 'ethics'" class="p2-textbook-collapse">
        <summary>教材索引与个人标注（按需展开）</summary>
        <TextbookIndexPanel :client="client" />
      </details>
    </template>
      </section>
    </div>
  </div>
</template>

<style scoped>
.p2-training, .p2-training > *, .p2-training > * > * { min-width: 0; max-width: 100%; box-sizing: border-box; }
.p2-training label { display: grid; gap: .4rem; margin: .75rem 0; }
.p2-training textarea, .p2-training select, .p2-training input[type=number] { width: 100%; max-width: 100%; min-width: 0; box-sizing: border-box; }
.p2-training .p2-pool-row { display: flex; align-items: start; gap: .5rem; }
.p2-training fieldset { min-width: 0; }
.p2-training button { margin: .25rem; }
.p2-training article, .p2-training .card { min-width: 0; overflow-wrap: anywhere; }
.p2-sealed-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr); gap: 14px; align-items: start; margin-top: 8px; }
.p2-sealed-answer, .p2-sealed-rubric { max-height: clamp(320px, 52vh, 540px); overflow-y: auto; padding-right: 4px; }
@media (max-width: 900px) { .p2-sealed-grid { grid-template-columns: 1fr; } .p2-sealed-answer, .p2-sealed-rubric { max-height: none; overflow-y: visible; } }
</style>
