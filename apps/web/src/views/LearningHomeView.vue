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
import { isP2SessionResumable } from '../p2State'
import type { NoticeTone } from '../components/Notice.vue'

const props = defineProps<{
  client: ApiClient
  subject: LearningSubject
  notify: (text: string, tone?: NoticeTone) => void
}>()

const emit = defineEmits<{
  (e: 'selectSubject', subject: LearningSubject): void
  (e: 'goView', view: ViewId, extra?: { workMode?: 'special' | 'ordinary' | 'diagnostic' | 'review'; growthTab?: 'exam' | 'training' | 'test' | 'knowledge'; openGoal?: boolean; autoRestoreP2Id?: string | null }): void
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

function subjectSummaryText(s: LearningSubject): string {
  const g = allGrowth.value[s]
  if (!g) return '加载中'
  const exam = (g.school_exams ?? []).find(e => e.earned_points !== null && e.max_points !== null)
  const scoreTxt = exam ? `${exam.earned_points}` : '待核对'
  const goalTxt = g.current_goal ? `${g.current_goal.target_points}` : '未设目标'
  return `${scoreTxt} → ${goalTxt}`
}

const goalGapText = computed(() => {
  const goal = currentGrowth.value?.current_goal
  const exam = confirmedLatestExam.value
  if (!goal) return '尚未设定该科学科目标'
  if (!exam || exam.earned_points === null || exam.max_points === null) {
    return '最近校考成绩待核对，暂不计算目标差距'
  }
  if (Math.abs(exam.max_points - goal.max_points) > 0.01) {
    return '最近校考满分与目标满分不同，暂不可直接比较'
  }
  const diff = Number((goal.target_points - exam.earned_points).toFixed(1))
  return diff > 0 ? `还差 ${diff} 分` : '当前已达到或超过目标分'
})

const resumableP2 = computed(() => p2List.value.find(s => isP2SessionResumable(s)) ?? null)

const pendingReflectionItems = computed(() => {
  return reflectionItems.value.filter(it => it.subject === props.subject && it.lost_points > 0 && it.reflection_status !== 'completed')
})

const primaryOpportunity = computed(() => (currentGrowth.value?.opportunities ?? [])[0] ?? null)

/** 4 级最小推荐优先顺序（复用现有数据，不新增复杂算法）：
 *  1. 恢复未完成任务（含已封卷待自检会话与未答诊断曝光）
 *  2. 处理已确认重点失分问题（待复盘校考失分）
 *  3. 对应专项训练或独立检验
 *  4. 证据不足时引导复盘或诊断 */
const recommendation = computed(() => {
  if (loading.value) {
    return {
      tier: 0,
      eyebrow: `学习状态同步中 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
      title: '正在读取当前学科学习状态…',
      desc: '正在核对校考记录、学习目标与未完成会话，请稍候。',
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
    const stageTxt = P2_STAGE_LABELS[s.stage] ?? s.stage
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
      eyebrow: `当前学习重点 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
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
    const isFuncTopic = (topic: string) => /函数|一次函数|二次函数|反比例|math\.func/i.test(topic)
    const opFuncItemIds = new Set(
      op?.knowledge_id?.startsWith('math.func.') ? op.records.map(r => r.item_id) : [],
    )
    const eligibleMathFuncItems = mathLostSources.filter(it =>
      Boolean(it.stem_excerpt && it.stem_excerpt.trim()) &&
      (isFuncTopic(it.topic) || opFuncItemIds.has(it.item_id)),
    )
    const matchedFuncItem =
      eligibleMathFuncItems.find(it => opFuncItemIds.has(it.item_id)) ??
      eligibleMathFuncItems[0] ??
      null
    if (matchedFuncItem && mathTrainingPoolCount.value > 0) {
      const opMatchesFunc = Boolean(op?.knowledge_id?.startsWith('math.func.') && opFuncItemIds.has(matchedFuncItem.item_id))
      return {
        tier: 3,
        eyebrow: '当前学习重点 · 数学',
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
      eyebrow: '当前学习重点 · 道法',
      title: op ? op.knowledge_name : '道法九上开卷专项训练',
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
      eyebrow: `当前学习重点 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
      title: op.knowledge_name,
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
      eyebrow: `当前学习重点 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
      title: '校考档案待核实',
      desc: '存在尚未确认总分的校考记录，核实后即可形成更准确的学习重点建议。',
      cta: '查看真实校考 →',
      disabled: false,
      run: () => emit('goView', 'growth', { growthTab: 'exam' }),
    }
  }
  return {
    tier: 4,
    eyebrow: `当前学习重点 · ${SCHOOL_SUBJECT_LABELS[props.subject]}`,
    title: isEthics.value ? '查阅教材索引与开卷训练' : '当前学习证据不足',
    desc: isEthics.value
      ? '可先查阅九年级上册教材索引并记录个人标注，或开始一轮开卷训练。'
      : '尚无满足专项条件的已确认校考失分记录，建议先做一次未见题诊断或查看复盘。',
    cta: isEthics.value ? '打开教材索引 →' : '开始独立诊断 →',
    disabled: false,
    run: () => emit('goView', isEthics.value ? 'knowledge' : 'practice', isEthics.value ? undefined : { workMode: 'diagnostic' }),
  }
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
  <div class="view-stack">
    <div class="home-heading">
      <div>
        <h1>我的学习</h1>
        <p class="muted">看清目标，找到下一步，按自己的节奏前进。</p>
      </div>
    </div>

    <p v-if="error" class="form-error" role="alert">{{ error }}</p>

    <section class="card learning-overview" aria-label="学习概览" :aria-busy="loading">
      <p class="small muted" style="margin-bottom: 6px;">五科概览 · 最近已确认校考 → 我的目标</p>
      <div class="subject-summary" role="group" aria-label="五科学习概览">
        <button
          v-for="s in SCHOOL_SUBJECTS"
          :key="s"
          type="button"
          :class="['subject-summary-btn', s === subject ? 'on' : '']"
          :aria-pressed="s === subject"
          @click="emit('selectSubject', s)"
        >
          <b>{{ SCHOOL_SUBJECT_LABELS[s] }}</b>
          <small>{{ subjectSummaryText(s) }}</small>
        </button>
      </div>

      <div class="overview-grid">
        <div class="overview-cell">
          <div class="eyebrow">{{ recommendation.eyebrow }}</div>
          <h2>{{ recommendation.title }}</h2>
          <p class="muted">{{ recommendation.desc }}</p>
          <button type="button" class="primary" :disabled="recommendation.disabled" @click="recommendation.run">
            {{ recommendation.cta }}
          </button>
        </div>

        <div class="overview-cell">
          <div class="eyebrow">我的目标</div>
          <template v-if="confirmedLatestExam && confirmedLatestExam.earned_points !== null && confirmedLatestExam.max_points !== null">
            <div class="home-score">{{ confirmedLatestExam.earned_points }}<small class="muted"> / {{ confirmedLatestExam.max_points }}</small></div>
            <p class="muted">最近已确认校考 · {{ confirmedLatestExam.title }}</p>
          </template>
          <template v-else>
            <div class="home-score muted">待核对</div>
            <p class="muted">尚无已确认的校考成绩</p>
          </template>

          <div v-if="currentGrowth?.current_goal" class="home-score sub">{{ currentGrowth.current_goal.target_points }}<small class="muted"> / {{ currentGrowth.current_goal.max_points }} 分</small></div>
          <p class="muted">{{ goalGapText }}</p>
          <button
            type="button"
            class="link-btn"
            @click="emit('goView', 'growth', { growthTab: 'exam', openGoal: true })"
          >
            查看或调整目标
          </button>
        </div>

        <div class="overview-cell">
          <div class="eyebrow">我的进步</div>
          <template v-if="verifiedComparable">
            <div class="progress-text">
              {{ verifiedComparable.previous.earned_points }}/{{ verifiedComparable.previous.max_points }} →
              {{ verifiedComparable.later.earned_points }}/{{ verifiedComparable.later.max_points }}
            </div>
            <p>已核实可比小问</p>
            <p class="muted">仅代表该小问表现，不等同于总分变化或训练因果效果。</p>
          </template>
          <template v-else>
            <div class="progress-text muted">等待验证</div>
            <p class="muted">后续考试的可比证据尚不足，不作成绩变化判断。</p>
          </template>
          <button
            type="button"
            class="link-btn"
            @click="emit('goView', 'growth', { growthTab: 'exam' })"
          >
            查看成长记录
          </button>
        </div>
      </div>

      <div class="overview-path">
        <b class="small">学习路径</b>
        <div class="path-strip">
          <template v-for="(st, i) in pathSteps" :key="st.label">
            <span v-if="i > 0" class="path-sep" aria-hidden="true">›</span>
            <span :class="['path-node', st.state]">{{ st.state === 'passed' ? '✓ ' : '' }}{{ st.label }}</span>
          </template>
        </div>
        <button type="button" class="link-btn" @click="emit('goView', 'reflection')">
          查看原题与失分依据
        </button>
      </div>
    </section>

    <div class="home-support">
      <section class="card" aria-label="学习工具">
        <div class="section-title">
          <h3>学习工具</h3>
          <small class="muted">按需使用</small>
        </div>
        <template v-if="isEthics">
          <button type="button" class="queue-btn" @click="emit('goView', 'knowledge')">
            <span><b>教材索引</b><small>查找九年级上册页码与个人标注</small></span>
            <span class="arr" aria-hidden="true">›</span>
          </button>
        </template>
        <template v-else>
          <button type="button" class="queue-btn" @click="emit('goView', 'practice', { workMode: 'ordinary' })">
            <span><b>自由练习</b><small>按知识点或当前薄弱项练习</small></span>
            <span class="arr" aria-hidden="true">›</span>
          </button>
          <button type="button" class="queue-btn" @click="emit('goView', 'practice', { workMode: 'diagnostic' })">
            <span><b>独立诊断</b><small>使用未见题，不使用提示</small></span>
            <span class="arr" aria-hidden="true">›</span>
          </button>
          <button type="button" class="queue-btn" @click="emit('goView', 'knowledge')">
            <span><b>知识点图谱</b><small>查看知识关系、前置基础与探索游戏</small></span>
            <span class="arr" aria-hidden="true">›</span>
          </button>
        </template>
      </section>

      <section class="card" aria-label="学习记录">
        <div class="section-title">
          <h3>学习记录</h3>
          <small class="muted">按需查看</small>
        </div>
        <button type="button" class="queue-btn" @click="emit('goView', 'reflection')">
          <span>
            <b>校考复盘</b>
            <small>{{ pendingReflectionItems.length > 0 ? `当前学科有 ${pendingReflectionItems.length} 道待复盘` : '查看已确认失分与提醒卡' }}</small>
          </span>
          <span class="arr" aria-hidden="true">›</span>
        </button>
        <button v-if="!isEthics" type="button" class="queue-btn" @click="emit('goView', 'practice', { workMode: 'review' })">
          <span><b>近期错题</b><small>查看日常练习中的错题与 AI 引导</small></span>
          <span class="arr" aria-hidden="true">›</span>
        </button>
        <button type="button" class="queue-btn" @click="emit('goView', 'growth', { growthTab: 'training' })">
          <span><b>成长记录</b><small>真实考试、训练与独立复测分别查看</small></span>
          <span class="arr" aria-hidden="true">›</span>
        </button>
      </section>
    </div>
  </div>
</template>
