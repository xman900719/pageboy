<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  describeError,
  SCHOOL_SUBJECTS,
  SCHOOL_SUBJECT_LABELS,
  type ApiClient,
  type GrowthObservationResponse,
  type GrowthStatus,
  type LearningContext,
  type LearningSubject,
  type P2Session,
  type StudentSchoolReflectionItem,
  type Subject,
} from '../api'
import { P2_STAGE_LABELS, P2_STATUS_LABELS, type ViewId } from '../copy'
import { formatStudentKnowledgeLabel, isMathFunctionKnowledgeCode, isMathFunctionTopic } from '../config/knowledge'
import { areExamAndGoalComparable } from '../homeSummary'
import { isP2SessionResumable } from '../specialTrainingState'
import type { NoticeTone } from '../components/Notice.vue'

const props = defineProps<{
  client: ApiClient
  subject: LearningSubject
  notify: (text: string, tone?: NoticeTone) => void
}>()

const emit = defineEmits<{
  (e: 'selectSubject', subject: LearningSubject): void
  (e: 'goView', view: ViewId, extra?: { workMode?: 'special' | 'ordinary' | 'diagnostic'; reflectionTab?: 'school' | 'practice'; growthTab?: 'exam' | 'focus' | 'observation' | 'test' | 'knowledge'; openGoal?: boolean; autoRestoreP2Id?: string | null }): void
  (e: 'navigate', view: ViewId, context: LearningContext): void
}>()

const loading = ref(false)
const error = ref('')
let loadSeq = 0
const allGrowth = ref<Partial<Record<LearningSubject, GrowthStatus>>>({})
const p2List = ref<P2Session[]>([])
const reflectionItems = ref<StudentSchoolReflectionItem[]>([])
const observations = ref<GrowthObservationResponse | null>(null)
const hasPendingDiagnostic = ref(false)
const mathTrainingPoolCount = ref(0)

const currentGrowth = computed(() => allGrowth.value[props.subject] ?? null)
const isMath = computed(() => props.subject === 'math')
const isEthics = computed(() => props.subject === 'ethics')

const confirmedLatestExam = computed(() => {
  const exams = currentGrowth.value?.school_exams ?? []
  return exams.find(e => e.earned_points !== null && e.max_points !== null) ?? null
})

const isCurrentExamGoalComparable = computed(() =>
  areExamAndGoalComparable(confirmedLatestExam.value, currentGrowth.value?.current_goal),
)

/** F01 纪律：满分不同严禁直接比较分差。 */
const goalGapInfo = computed<{ prefix: string; value?: string; suffix?: string; tone: 'gap' | 'met' | 'muted' }>(() => {
  const goal = currentGrowth.value?.current_goal
  const exam = confirmedLatestExam.value
  if (!goal) return { prefix: '尚未设定该学科目标', tone: 'muted' }
  if (!exam || exam.earned_points === null || exam.max_points === null) {
    return { prefix: '最近学校考试成绩待核对，暂不计算目标差距', tone: 'muted' }
  }
  if (Math.abs(exam.max_points - goal.max_points) > 0.01) {
    return { prefix: '最近学校考试满分与目标满分不同，暂不可直接比较', tone: 'muted' }
  }
  const diff = Number((goal.target_points - exam.earned_points).toFixed(1))
  return diff > 0
    ? { prefix: '距目标还差 ', value: String(diff), suffix: ' 分', tone: 'gap' }
    : { prefix: '当前已达到或超过目标分', tone: 'met' }
})

const resumableP2 = computed(() => p2List.value.find(s => isP2SessionResumable(s)) ?? null)

const pendingReflectionItems = computed(() => {
  return reflectionItems.value.filter(it => it.subject === props.subject && it.lost_points > 0 && it.reflection_status !== 'completed')
})

/** F01：直接复用后端按重复失分场次降序排列的 opportunities，不新增复杂评价算法。 */
const topGaps = computed(() => (currentGrowth.value?.opportunities ?? []).slice(0, 3))
const primaryOpportunity = computed(() => topGaps.value[0] ?? null)

const masterySummary = computed(() => {
  const c = currentGrowth.value?.summary_counts
  if (!c) return null
  return {
    mastered: c.mastered_count ?? 0,
    weak: c.weak_count ?? 0,
    insufficient: c.insufficient_count ?? 0,
    untested: c.untested_count ?? 0,
  }
})

/** 4 级最小推荐优先顺序（保留 PLAN-UI-01 既定优先级）：
 *  1. 恢复未完成任务（含已封卷待自检会话与未答诊断曝光）
 *  2. 处理已确认重点失分问题（待复盘学校考试失分）
 *  3. 对应专项训练或独立检验
 *  4. 证据不足时引导复盘或诊断 */
const recommendation = computed(() => {
  if (loading.value) {
    return {
      tier: 0,
      eyebrow: `学习状态同步中 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
      title: '正在读取当前学科学习状态…',
      desc: '正在核对学校考试记录、学习目标与未完成会话，请稍候。',
      cta: '加载中…',
      disabled: true,
      run: () => undefined,
    }
  }
  if (error.value) {
    return {
      tier: 0,
      eyebrow: `加载失败 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
      title: '暂未能读取该科学习数据',
      desc: error.value,
      cta: '重新加载',
      disabled: false,
      run: () => { void loadHome() },
    }
  }
  const g = currentGrowth.value
  if (resumableP2.value) {
    const s = resumableP2.value
    const stageTxt = P2_STAGE_LABELS[s.stage] ?? '专项训练'
    const awaitingSelfCheck = s.status === 'sealed'
    return {
      tier: 1,
      eyebrow: `继续未完成学习 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
      title: awaitingSelfCheck ? `${stageTxt} · 待完成采分点自检` : `${stageTxt} · ${P2_STATUS_LABELS[s.status] ?? '进行中'}`,
      desc: awaitingSelfCheck
        ? '本轮作答已封卷，还差逐采分点自检即可完成本轮闭环。'
        : '继续上次尚未完成的学习会话，自动衔接已有进度与草稿。',
      cta: awaitingSelfCheck ? '继续自检 →' : '继续学习 →',
      disabled: false,
      run: () => {
        emit('navigate', 'practice', {
          subject: props.subject,
          goalId: g?.current_goal?.id,
          specialty: isMath.value ? 'math_function' : 'ethics_open_book',
        })
        emit('goView', 'practice', { workMode: 'special', autoRestoreP2Id: s.id })
      },
    }
  }
  if (!isEthics.value && hasPendingDiagnostic.value) {
    return {
      tier: 1,
      eyebrow: `继续未完成学习 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
      title: '未完成的独立诊断题',
      desc: '你有一道尚未作答的未见题诊断会话，可直接继续作答。',
      cta: '继续诊断 →',
      disabled: false,
      run: () => emit('goView', 'practice', { workMode: 'diagnostic' }),
    }
  }
  if (pendingReflectionItems.value.length > 0) {
    const first = pendingReflectionItems.value[0]!
    return {
      tier: 2,
      eyebrow: `当前优先任务 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
      title: `${first.exam_title} · ${first.question_label}`,
      desc: `已确认失分（${first.earned_points}/${first.max_points} 分），先完成错因复盘，再衔接对应练习。`,
      cta: '去复盘这一题 →',
      disabled: false,
      run: () => emit('navigate', 'reflection', { subject: props.subject, examId: first.exam_id, itemId: first.item_id }),
    }
  }
  const op = primaryOpportunity.value
  if (isMath.value) {
    const mathLostSources = reflectionItems.value.filter(it => it.subject === 'math' && it.lost_points > 0)
    const opFuncItemIds = new Set(
      isMathFunctionKnowledgeCode(op?.knowledge_id) ? (op?.records.map(r => r.item_id) ?? []) : [],
    )
    const eligibleMathFuncItems = mathLostSources.filter(it =>
      Boolean(it.stem_excerpt && it.stem_excerpt.trim()) &&
      (isMathFunctionTopic(it.topic) || opFuncItemIds.has(it.item_id)),
    )
    const matchedFuncItem =
      eligibleMathFuncItems.find(it => opFuncItemIds.has(it.item_id)) ??
      eligibleMathFuncItems[0] ??
      null
    if (matchedFuncItem && mathTrainingPoolCount.value > 0) {
      const opMatchesFunc = Boolean(isMathFunctionKnowledgeCode(op?.knowledge_id) && opFuncItemIds.has(matchedFuncItem.item_id))
      return {
        tier: 3,
        eyebrow: '当前优先任务 · 数学',
        title: opMatchesFunc && op ? op.knowledge_name : `${matchedFuncItem.exam_title} · ${matchedFuncItem.question_label}`,
        desc: opMatchesFunc && op
          ? `${op.reason}，可通过原题纠错 → 同类变式 → 限时检验逐步巩固。`
          : `已确认「${matchedFuncItem.topic}」失分原题与题干，按纠错、同类变式与限时独立检验三步推进。`,
        cta: '进入专项训练 →',
        disabled: false,
        run: () => emit('navigate', 'practice', {
          subject: 'math',
          goalId: g?.current_goal?.id,
          itemId: matchedFuncItem.item_id,
          sourceItemIds: [matchedFuncItem.item_id],
          specialty: 'math_function',
        }),
      }
    }
  }
  if (isEthics.value) {
    return {
      tier: 3,
      eyebrow: '当前优先任务 · 道法',
      title: op ? formatStudentKnowledgeLabel(op.knowledge_name) : '道法开卷专项训练',
      desc: '围绕知识检索、知识匹配及理由、材料运用与规范答题四个环节练习。',
      cta: '开始开卷训练 →',
      disabled: false,
      run: () => emit('navigate', 'practice', {
        subject: 'ethics',
        goalId: g?.current_goal?.id,
        itemId: op?.records[0]?.item_id,
        specialty: 'ethics_open_book',
      }),
    }
  }
  if (op && op.practice_knowledge_code) {
    return {
      tier: 3,
      eyebrow: `当前优先任务 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
      title: formatStudentKnowledgeLabel(op.knowledge_name),
      desc: `${op.reason}，先围绕该薄弱点进行定向练习与独立复测。`,
      cta: '开始定向练习 →',
      disabled: false,
      run: () => emit('navigate', 'practice', {
        subject: props.subject,
        goalId: g?.current_goal?.id,
        knowledgeCode: op.practice_knowledge_code ?? undefined,
        sourceItemIds: op.records.map(r => r.item_id),
      }),
    }
  }
  if (g?.school_exams?.some(e => e.earned_points === null)) {
    return {
      tier: 4,
      eyebrow: `当前优先任务 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
      title: '学校考试档案待核实',
      desc: '存在尚未确认总分的学校考试记录，核实后即可形成更准确的学习重点建议。',
      cta: '查看学校考试 →',
      disabled: false,
      run: () => emit('goView', 'growth', { growthTab: 'exam' }),
    }
  }
  return {
    tier: 4,
    eyebrow: `当前优先任务 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
    title: isEthics.value ? '查阅教材索引与开卷训练' : '当前学习证据不足',
    desc: isEthics.value
      ? '可先查阅已核实教材索引并记录个人标注，或开始一轮开卷训练。'
      : '尚无满足专项条件的已确认学校考试失分记录，建议先做一次未见题诊断或查看复盘。',
    cta: isEthics.value ? '打开教材索引 →' : '开始独立诊断 →',
    disabled: false,
    run: () => emit('goView', isEthics.value ? 'knowledge' : 'practice', isEthics.value ? undefined : { workMode: 'diagnostic' }),
  }
})

/** 后续任务队列（最多 3 条紧凑摘要，不与当前优先任务重复） */
const followUpTasks = computed(() => {
  const list: { id: string; title: string; meta: string; cta: string; run: () => void }[] = []
  const pendingCount = pendingReflectionItems.value.length
  if (pendingCount > 0) {
    const remaining = recommendation.value.tier === 2 ? Math.max(0, pendingCount - 1) : pendingCount
    if (remaining > 0) {
      list.push({
        id: 'pending-reflections',
        title: `学校考试待复盘失分（剩余 ${remaining} 题）`,
        meta: '完成错因梳理与提醒卡后衔接针对性练习',
        cta: '进入复盘',
        run: () => emit('goView', 'reflection', { reflectionTab: 'school' }),
      })
    }
  }
  if (!isEthics.value && hasPendingDiagnostic.value && recommendation.value.tier !== 1) {
    list.push({
      id: 'pending-diag',
      title: '未完成的独立未见题诊断',
      meta: '独立作答、不看提示，用于补充客观证据',
      cta: '继续诊断',
      run: () => emit('goView', 'practice', { workMode: 'diagnostic' }),
    })
  }
  const secondOp = topGaps.value.find(op => op.practice_knowledge_code)
  if (secondOp && list.length < 3) {
    list.push({
      id: `op-${secondOp.knowledge_id}`,
      title: `定向巩固：${formatStudentKnowledgeLabel(secondOp.knowledge_name)}`,
      meta: `${secondOp.exam_count} 场学校考试 · ${secondOp.sample_count} 条失分记录`,
      cta: '去练习',
      run: () => emit('navigate', 'practice', {
        subject: props.subject,
        goalId: currentGrowth.value?.current_goal?.id,
        knowledgeCode: secondOp.practice_knowledge_code ?? undefined,
        sourceItemIds: secondOp.records.map(r => r.item_id),
      }),
    })
  }
  if (list.length < 3) {
    if (isEthics.value) {
      list.push({
        id: 'ethics-textbook',
        title: '核对道法教材目录与个人标注',
        meta: '按章节与页码检索已核实原件目录',
        cta: '教材索引',
        run: () => emit('goView', 'knowledge'),
      })
    } else {
      list.push({
        id: 'daily-wrong',
        title: '回顾日常练习错题与书童对话',
        meta: '查看家长/老师选定的改进建议与错因分析',
        cta: '看错题',
        run: () => emit('goView', 'reflection', { reflectionTab: 'practice' }),
      })
    }
  }
  return list.slice(0, 3)
})

const verifiedComparable = computed(() => {
  const fromGrowth = (currentGrowth.value?.progress_records ?? [])[0]
  if (fromGrowth) {
    return {
      previous: { earned_points: fromGrowth.previous.earned_points, max_points: fromGrowth.previous.max_points },
      later: { earned_points: fromGrowth.later.earned_points, max_points: fromGrowth.later.max_points },
    }
  }
  const threads = observations.value?.threads ?? []
  for (const th of threads) {
    const comp = th.later_comparisons.find(c => c.comparison_status === 'verified_comparable')
    if (comp) {
      return {
        previous: { earned_points: th.anchor.earned_points, max_points: th.anchor.max_points },
        later: { earned_points: comp.later_earned_points ?? 0, max_points: comp.later_max_points ?? 0 },
      }
    }
  }
  return null
})

const pathSteps = computed(() => {
  if (isMath.value) {
    const curStage = resumableP2.value?.stage ?? 'correction'
    const idx = curStage === 'correction' ? 0 : curStage === 'variation' ? 1 : 2
    return [
      { label: '纠错', state: idx === 0 ? 'current' : 'passed' },
      { label: '同类变式', state: idx === 1 ? 'current' : idx > 1 ? 'passed' : '' },
      { label: '限时检验', state: idx === 2 ? 'current' : '' },
      { label: '完成本轮', state: '' },
    ]
  }
  if (isEthics.value) {
    return [
      { label: '知识检索', state: 'current' },
      { label: '知识匹配', state: '' },
      { label: '材料运用', state: '' },
      { label: '规范答题', state: '' },
      { label: '完成本轮', state: '' },
    ]
  }
  return [
    { label: '定向练习', state: 'current' },
    { label: '独立复测', state: '' },
    { label: '完成本轮', state: '' },
  ]
})

function openGapReflection(op: NonNullable<GrowthStatus['opportunities']>[number]) {
  const row = op.records[0]
  emit('navigate', 'reflection', {
    subject: props.subject,
    knowledgeCode: op.practice_knowledge_code,
    examId: row?.exam_id,
    itemId: row?.item_id,
    goalId: currentGrowth.value?.current_goal?.id,
    sourceItemIds: op.records.map(r => r.item_id),
  })
}

function openGapPractice(op: NonNullable<GrowthStatus['opportunities']>[number]) {
  emit('navigate', 'practice', {
    subject: props.subject,
    goalId: currentGrowth.value?.current_goal?.id,
    knowledgeCode: op.practice_knowledge_code ?? undefined,
    sourceItemIds: op.records.map(r => r.item_id),
  })
}

async function loadHome() {
  const seq = ++loadSeq
  const s = props.subject
  loading.value = true
  error.value = ''
  reflectionItems.value = []
  observations.value = null
  p2List.value = []
  hasPendingDiagnostic.value = false
  mathTrainingPoolCount.value = 0
  try {
    const p2Promise = (s === 'math' || s === 'ethics')
      ? props.client.p2Sessions(s)
      : Promise.resolve([])
    const resumePromise = s !== 'ethics'
      ? props.client.resume(s as Subject)
      : Promise.resolve({ item: null })
    const mathPoolPromise = s === 'math'
      ? props.client.p2Pool('math_function')
      : Promise.resolve([])
    const [curGrowth, refl, obs, p2Rows, resumeRes, mathPool, otherGrowthPairs] = await Promise.all([
      props.client.growthStatus(s),
      props.client.schoolExamReflections(s),
      props.client.studentGrowthObservations(s),
      p2Promise,
      resumePromise,
      mathPoolPromise,
      Promise.all(
        SCHOOL_SUBJECTS
          .filter(subj => subj !== s)
          .map(async subj => [subj, await props.client.growthStatus(subj).catch(() => null)] as const),
      ),
    ])
    if (seq !== loadSeq) return
    const nextGrowth: Partial<Record<LearningSubject, GrowthStatus>> = { [s]: curGrowth }
    for (const [subj, val] of otherGrowthPairs) {
      if (val) nextGrowth[subj] = val
    }
    allGrowth.value = nextGrowth
    reflectionItems.value = refl.items
    observations.value = obs
    p2List.value = p2Rows
    hasPendingDiagnostic.value = Boolean(resumeRes?.item)
    mathTrainingPoolCount.value = mathPool.filter(q => q.pool === 'training').length
  } catch (err) {
    if (seq !== loadSeq) return
    error.value = describeError(err)
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

watch([() => props.client, () => props.subject], () => {
  void loadHome()
}, { immediate: true })
</script>

<template>
  <div class="home-workbench">
    <p v-if="error" class="form-error" role="alert">{{ error }}</p>

    <!-- 上方：五科切换 + 学习状态、目标差距、知识掌握与已核实成效 -->
    <section class="card home-top-panel" aria-label="学习概览" :aria-busy="loading">
      <div class="home-top-head">
        <div class="subject-summary home-subject-strip" role="group" aria-label="五科学习概览">
          <button
            v-for="s in SCHOOL_SUBJECTS"
            :key="s"
            type="button"
            :class="['subject-summary-btn', s === subject ? 'on' : '']"
            :aria-pressed="s === subject"
            @click="emit('selectSubject', s)"
          >
            <b>{{ SCHOOL_SUBJECT_LABELS[s] }}</b>
          </button>
        </div>
      </div>

      <div class="home-status-strip">
        <!-- 1. 成绩与目标差距 -->
        <div class="home-stat-block">
          <div class="home-stat-head">
            <span class="eyebrow">学校考试与目标</span>
            <button
              type="button"
              class="link-btn"
              @click="emit('goView', 'growth', { growthTab: 'exam', openGoal: true })"
            >
              调整目标
            </button>
          </div>
          <div class="home-score-inline">
            <template v-if="confirmedLatestExam && confirmedLatestExam.earned_points !== null && confirmedLatestExam.max_points !== null">
              <strong class="home-score-num">{{ confirmedLatestExam.earned_points }}</strong>
            </template>
            <strong v-else class="home-score-num muted">待核对</strong>
            <span class="home-score-arrow" aria-hidden="true">{{ (!confirmedLatestExam || !currentGrowth?.current_goal || isCurrentExamGoalComparable) ? '→' : '｜' }}</span>
            <span v-if="currentGrowth?.current_goal" class="home-score-target">
              <span class="home-score-tag">目标</span>
              <strong class="home-score-num sub">{{ currentGrowth.current_goal.target_points }}</strong>
            </span>
            <span v-else class="muted small">未设目标</span>
          </div>
          <div class="home-goal-meta">
            <p :class="['home-goal-gap-line', `tone-${goalGapInfo.tone}`]">
              {{ goalGapInfo.prefix }}<strong v-if="goalGapInfo.value" class="home-gap-num">{{ goalGapInfo.value }}</strong>{{ goalGapInfo.suffix ?? '' }}
            </p>
            <p v-if="confirmedLatestExam" class="home-exam-title-line">
              {{ confirmedLatestExam.title }}
            </p>
            <p v-if="confirmedLatestExam?.exam_date" class="home-exam-date-line">
              考试日期：{{ confirmedLatestExam.exam_date }}
            </p>
          </div>
        </div>

        <!-- 2. 知识掌握状态（复用成长数据） -->
        <div class="home-stat-block">
          <div class="home-stat-head">
            <span class="eyebrow">知识掌握状态</span>
            <button
              type="button"
              class="link-btn"
              @click="emit('goView', 'growth', { growthTab: 'knowledge' })"
            >
              {{ isEthics ? '教材索引' : '详情' }}
            </button>
          </div>
          <div v-if="!isEthics && masterySummary" class="home-mastery-pills" aria-label="知识掌握统计">
            <span class="hm-pill ok"><b>{{ masterySummary.mastered }}</b> 已掌握</span>
            <span class="hm-pill bad"><b>{{ masterySummary.weak }}</b> 待突破</span>
            <span class="hm-pill wait"><b>{{ masterySummary.insufficient }}</b> 证据不足</span>
            <span class="hm-pill muted-pill"><b>{{ masterySummary.untested }}</b> 暂未测验</span>
          </div>
          <p v-else-if="isEthics" class="small muted home-stat-note">
            道法以教材索引、开卷四环节训练与学校考试证据观察为主，不混用四科知识图谱。
          </p>
          <p v-else class="small muted home-stat-note">
            {{ loading ? '正在同步知识掌握状态…' : '暂无足够客观证据，暂不判断掌握情况。' }}
          </p>
        </div>

        <!-- 3. 已核实学习成效 -->
        <div class="home-stat-block">
          <div class="home-stat-head">
            <span class="eyebrow">已核实成效</span>
            <button
              type="button"
              class="link-btn"
              @click="emit('goView', 'growth', { growthTab: 'exam' })"
            >
              查看成长记录
            </button>
          </div>
          <template v-if="verifiedComparable">
            <div class="home-effect-val">
              {{ verifiedComparable.previous.earned_points }}/{{ verifiedComparable.previous.max_points }} →
              {{ verifiedComparable.later.earned_points }}/{{ verifiedComparable.later.max_points }}
              <span class="chip good">已核实可比小问</span>
            </div>
            <p class="small muted home-stat-note">仅代表该小问表现，不等同总分变化或训练因果。</p>
          </template>
          <template v-else>
            <div class="home-effect-val muted">等待验证</div>
            <p class="small muted home-stat-note">后续学校考试可比证据尚不足，不作成绩变化判断。</p>
          </template>
        </div>
      </div>

      <!-- 中部双栏：左能力短板（Top-3），右当前优先任务与后续任务 -->
      <div class="home-main-grid">
        <!-- 左侧：最需突破的前三项知识或能力 -->
        <section class="home-pane" aria-label="最需突破的能力短板">
          <div class="home-pane-head">
            <h3>优先突破短板（前 3 项）</h3>
            <span class="muted tiny">依据已确认学校考试失分场次排序</span>
          </div>

          <div v-if="topGaps.length > 0" class="home-gap-list">
            <article v-for="(op, idx) in topGaps" :key="op.knowledge_id" class="home-gap-item">
              <div class="home-gap-main">
                <div class="home-gap-title">
                  <span class="home-rank-badge">{{ idx + 1 }}</span>
                  <b>{{ formatStudentKnowledgeLabel(op.knowledge_name) }}</b>
                </div>
                <p class="tiny muted home-gap-evidence">
                  {{ op.exam_count }} 场学校考试 · {{ op.sample_count }} 条已确认失分 · {{ op.reason }}
                </p>
              </div>
              <div class="home-gap-actions">
                <button type="button" class="ghost small" @click="openGapReflection(op)">去复盘</button>
                <button
                  v-if="op.practice_knowledge_code"
                  type="button"
                  class="ghost small"
                  @click="openGapPractice(op)"
                >
                  定向练
                </button>
              </div>
            </article>
          </div>
          <div v-else class="home-empty-box">
            <b>{{ loading ? '正在核对失分证据…' : '当前暂无已确认的学校考试能力短板' }}</b>
            <p class="small muted">完成学校考试逐题核对或独立未见题诊断后，此处将按真实失分证据列出优先突破项。</p>
          </div>
        </section>

        <!-- 右侧：当前优先学习任务、路径进度与后续任务 -->
        <section class="home-pane home-task-pane" aria-label="当前优先学习任务">
          <div class="home-hero-task">
            <div class="eyebrow">{{ recommendation.eyebrow }}</div>
            <h2 class="home-hero-title">{{ recommendation.title }}</h2>
            <p class="small muted home-hero-desc">{{ recommendation.desc }}</p>
            <div class="home-hero-actions">
              <button type="button" class="primary" :disabled="recommendation.disabled" @click="recommendation.run">
                {{ recommendation.cta }}
              </button>
              <button type="button" class="link-btn" @click="emit('goView', 'reflection', { reflectionTab: 'school' })">
                查看原题与失分依据
              </button>
            </div>
          </div>

          <div class="home-path-row">
            <b class="tiny">学习路径</b>
            <div class="path-strip">
              <template v-for="(st, i) in pathSteps" :key="st.label">
                <span v-if="i > 0" class="path-sep" aria-hidden="true">›</span>
                <span :class="['path-node', st.state]">{{ st.state === 'passed' ? '✓ ' : '' }}{{ st.label }}</span>
              </template>
            </div>
          </div>

          <div v-if="followUpTasks.length > 0" class="home-next-queue">
            <div class="tiny muted home-next-label">后续任务</div>
            <button
              v-for="task in followUpTasks"
              :key="task.id"
              type="button"
              class="home-next-row"
              @click="task.run"
            >
              <span>
                <b>{{ task.title }}</b>
                <small>{{ task.meta }}</small>
              </span>
              <span class="home-next-cta">{{ task.cta }} ›</span>
            </button>
          </div>
        </section>
      </div>

      <!-- 底部：紧凑快捷功能入口（按功能分类协调配色） -->
      <nav class="home-shortcuts-bar" aria-label="学习快捷入口">
        <template v-if="isEthics">
          <button type="button" class="home-shortcut-btn tone-knowledge" @click="emit('goView', 'knowledge')">
            <b>教材索引</b>
            <small>目录页码与标注</small>
          </button>
          <button type="button" class="home-shortcut-btn tone-practice" @click="emit('navigate', 'practice', { subject: 'ethics', goalId: currentGrowth?.current_goal?.id, specialty: 'ethics_open_book' })">
            <b>开卷专项</b>
            <small>四步规范答题</small>
          </button>
        </template>
        <template v-else>
          <button type="button" class="home-shortcut-btn tone-practice" @click="emit('goView', 'practice', { workMode: 'ordinary' })">
            <b>自由练习</b>
            <small>按薄弱点练习</small>
          </button>
          <button type="button" class="home-shortcut-btn tone-practice" @click="emit('goView', 'practice', { workMode: 'diagnostic' })">
            <b>独立诊断</b>
            <small>未见题无提示</small>
          </button>
          <button type="button" class="home-shortcut-btn tone-knowledge" @click="emit('goView', 'knowledge')">
            <b>知识点图谱</b>
            <small>知识关系与探索</small>
          </button>
        </template>
        <button type="button" class="home-shortcut-btn tone-review" @click="emit('goView', 'reflection', { reflectionTab: 'school' })">
          <b>学校考试复盘</b>
          <small>{{ pendingReflectionItems.length > 0 ? `本学科待复盘 ${pendingReflectionItems.length} 题` : '失分与提醒卡' }}</small>
        </button>
        <button v-if="!isEthics" type="button" class="home-shortcut-btn tone-review" @click="emit('goView', 'reflection', { reflectionTab: 'practice' })">
          <b>近期错题</b>
          <small>日常错题与书童</small>
        </button>
        <button type="button" class="home-shortcut-btn tone-review" @click="emit('goView', 'growth', { growthTab: 'exam' })">
          <b>学校考试档案</b>
          <small>目标与成长记录</small>
        </button>
      </nav>
    </section>
  </div>
</template>
