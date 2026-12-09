<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import {
  describeError,

  type ApiClient,
  type GrowthStatus,
  type LearningSubject,
  type LearningContext,
  SCHOOL_SUBJECT_LABELS,
  type Validation,
} from '../api'
import { formatStudentKnowledgeLabel, isMathFunctionKnowledgeCode } from '../config/knowledge'
import TextbookIndexPanel from '../components/TextbookIndexPanel.vue'
import ValidationPanel from '../components/ValidationPanel.vue'
import EffectObservationPanel from '../components/EffectObservationPanel.vue'
import Note from '../components/Note.vue'
import type { NoticeTone } from '../components/Notice.vue'

export type GrowthTabId = 'exam' | 'focus' | 'observation' | 'test' | 'knowledge'

function normalizeGrowthTab(tab: GrowthTabId | 'training' | null | undefined): GrowthTabId {
  if (!tab) return 'exam'
  if (tab === 'training') return 'focus'
  return tab
}

const props = defineProps<{
  client: ApiClient
  subject: LearningSubject
  learningContext?: LearningContext | null
  initialTab?: GrowthTabId | 'training' | null
  initialOpenGoal?: boolean
  notify: (text: string, tone?: NoticeTone) => void
}>()

const emit = defineEmits<{
  (e: 'goPracticeFocus', code: string): void
  (e: 'navigate', view: 'reflection' | 'knowledge' | 'practice', context: LearningContext): void
  (e: 'selectSubject', subject: LearningSubject): void
  (e: 'goView', view: 'practice' | 'growth' | 'knowledge'): void
}>()

const growthTabs: { id: GrowthTabId; label: string; desc: string }[] = [
  { id: 'exam', label: '学校考试', desc: '目标、成绩档案与可比进展' },
  { id: 'focus', label: '当前关注重点', desc: '优先突破与校考依据' },
  { id: 'observation', label: '效果观察闭环', desc: '训练达标与后续审核' },
  { id: 'test', label: '独立复测', desc: '未见题小样本对比' },
  { id: 'knowledge', label: '知识掌握', desc: '领域分布与教材索引' },
]

const activeTab = ref<GrowthTabId>(normalizeGrowthTab(props.initialTab))
const growth = ref<GrowthStatus | null>(null)
const validation = ref<Validation | null>(null)
let loadVersion = 0
const loading = ref(false)
const error = ref('')

const confirmedExamCount = computed(() =>
  (growth.value?.school_exams ?? []).filter(e => e.earned_points !== null && e.max_points !== null).length,
)

const subjectStateSummary = computed(() => {
  const goalText = growth.value?.current_goal
    ? `当前目标 ${growth.value.current_goal.target_points} / ${growth.value.current_goal.max_points} 分`
    : '尚未设定学科目标'
  return `${SCHOOL_SUBJECT_LABELS[props.subject]} · 已核对校考 ${confirmedExamCount.value} 场 · ${goalText}`
})

// 目标设定表单状态
const showGoalForm = ref(Boolean(props.initialOpenGoal))
const targetPoints = ref('')
const maxPoints = ref('100')
const minutesPerDay = ref('20')
const savingGoal = ref(false)
const goalError = ref('')

async function loadAll() {
  const version = ++loadVersion
  const subject = props.subject
  loading.value = true
  error.value = ''
  growth.value = null
  validation.value = null
  targetPoints.value = ''
  maxPoints.value = '100'
  minutesPerDay.value = '20'
  try {
    const g = await props.client.growthStatus(subject)
    if (version !== loadVersion) return
    growth.value = g
    if (g.current_goal) {
      targetPoints.value = String(g.current_goal.target_points)
      maxPoints.value = String(g.current_goal.max_points)
      minutesPerDay.value = String(g.current_goal.minutes_per_day)
    }
    if (subject !== 'ethics') {
      try {
        const v = await props.client.validation(subject)
        if (version === loadVersion) validation.value = v
      } catch { /* 训练验证失败不隐藏真实校考事实。 */ }
    }
  } catch (e) {
    if (version === loadVersion) error.value = describeError(e)
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

watch(() => props.initialTab, tab => { if (tab) activeTab.value = normalizeGrowthTab(tab) })
watch(() => props.initialOpenGoal, open => { if (open) { activeTab.value = 'exam'; showGoalForm.value = true } })

function navigate(view: 'reflection' | 'knowledge' | 'practice', opportunity?: NonNullable<GrowthStatus['opportunities']>[number]) {
  const row = opportunity?.records[0]
  emit('navigate', view, { subject: props.subject, knowledgeCode: opportunity?.practice_knowledge_code,
    examId: row?.exam_id, itemId: row?.item_id, goalId: growth.value?.current_goal?.id,
    sourceItemIds: opportunity?.records.map(r => r.item_id) ?? [] })
}

async function submitGoal() {
  const tgt = Number(targetPoints.value)
  const max = Number(maxPoints.value)
  const mins = Number(minutesPerDay.value)
  if (!Number.isFinite(tgt) || !Number.isFinite(max) || tgt < 0 || max <= 0 || tgt > max) {
    goalError.value = '请输入有效的目标分数（0 ≤ 目标分 ≤ 满分）。'
    return
  }
  if (!Number.isFinite(mins) || mins < 5 || mins > 240) {
    goalError.value = '每日学习时长需在 5–240 分钟之间。'
    return
  }
  goalError.value = ''
  savingGoal.value = true
  try {
    const saved = await props.client.setGoal({
      subject: props.subject,
      targetPoints: tgt,
      maxPoints: max,
      minutesPerDay: mins,
    })
    props.notify(`目标已保存（第 ${saved.version} 版）。`, 'success')
    showGoalForm.value = false
    await loadAll()
  } catch (e) {
    goalError.value = describeError(e)
  } finally {
    savingGoal.value = false
  }
}

function fmtPct(rate: number | null | undefined): string {
  if (rate === null || rate === undefined) return '样本不足'
  const val = Math.round(rate * 1000) / 10
  return `${Number.isInteger(val) ? val : val.toFixed(1)}%`
}

// 计算领域能力雷达 SVG 多边形几何
const radarGeom = computed(() => {
  const domains = growth.value?.domain_radar ?? []
  const count = domains.length
  if (count < 3) return null
  const cx = 140
  const cy = 140
  const maxR = 92
  const rings = [0.25, 0.5, 0.75, 1]
  const axes = domains.map((d, i) => {
    const angle = (-Math.PI / 2) + (2 * Math.PI * i) / count
    const ratio = d.observed_rate !== null && d.observed_rate !== undefined ? Math.max(0.08, d.observed_rate) : 0.06
    return {
      code: d.domain_code,
      name: d.domain_name,
      rate: d.observed_rate,
      tested: d.observed_rate !== null && d.observed_rate !== undefined,
      xEnd: cx + maxR * Math.cos(angle),
      yEnd: cy + maxR * Math.sin(angle),
      xLabel: cx + (maxR + 24) * Math.cos(angle),
      yLabel: cy + (maxR + 20) * Math.sin(angle),
      xVal: cx + maxR * ratio * Math.cos(angle),
      yVal: cy + maxR * ratio * Math.sin(angle),
    }
  })
  const ringPolygons = rings.map(scale =>
    domains
      .map((_, i) => {
        const angle = (-Math.PI / 2) + (2 * Math.PI * i) / count
        return `${(cx + maxR * scale * Math.cos(angle)).toFixed(1)},${(cy + maxR * scale * Math.sin(angle)).toFixed(1)}`
      })
      .join(' ')
  )
  const dataPolygon = axes.map(a => `${a.xVal.toFixed(1)},${a.yVal.toFixed(1)}`).join(' ')
  return { cx, cy, axes, ringPolygons, dataPolygon }
})

watch(
  [() => props.client, () => props.subject],
  () => {
    void loadAll()
  },
  { immediate: true }
)
</script>

<template>
  <div class="view-stack">
    <div class="home-heading">
      <div>
        <h1>我的成长 · {{ SCHOOL_SUBJECT_LABELS[subject] }}</h1>
        <p class="muted">学校考试、当前关注重点、效果观察闭环、独立复测与知识掌握分别查看，不混用评价依据。</p>
      </div>
      <button type="button" class="ghost small" @click="loadAll" :disabled="loading">
        {{ loading ? '刷新中…' : '刷新状态' }}
      </button>
    </div>

    <p v-if="error" class="form-error" role="alert">{{ error }}</p>

    <div class="step-rail-layout">
      <aside class="card rail-panel" aria-label="查看依据分类">
        <h3>查看依据</h3>
        <div class="rail-list">
          <button
            v-for="tab in growthTabs"
            :key="tab.id"
            type="button"
            :class="['rail-btn', activeTab === tab.id ? 'on' : '']"
            :aria-pressed="activeTab === tab.id"
            @click="activeTab = tab.id"
          >
            <span>
              <b>{{ tab.label }}</b>
              <small>{{ tab.desc }}</small>
            </span>
          </button>
        </div>
      </aside>

      <div class="view-stack" style="min-width: 0;">
        <!-- 1. 学校考试 -->
        <template v-if="activeTab === 'exam'">
          <section class="card" aria-label="学科目标与学校考试">
            <div class="card-head">
              <div>
                <h2>目标与学校考试</h2>
                <p v-if="growth?.current_goal" class="card-sub">
                  目标版本 v{{ growth.current_goal.version }} · 目标 {{ growth.current_goal.target_points }} / {{ growth.current_goal.max_points }} 分 · 每天 {{ growth.current_goal.minutes_per_day }} 分钟
                </p>
                <p v-else class="card-sub">尚未设定学习目标；目标只用于生成未校准的规划阈值，不作分数预测。</p>
              </div>
              <button type="button" class="ghost small" @click="showGoalForm = !showGoalForm">
                {{ showGoalForm ? '收起目标表单' : (growth?.current_goal ? '调整学习目标' : '设定学习目标') }}
              </button>
            </div>

            <form v-if="showGoalForm" class="goal-form" @submit.prevent="submitGoal">
              <label>
                科目目标分
                <input v-model="targetPoints" type="number" step="0.5" min="0" />
              </label>
              <label>
                科目满分
                <input v-model="maxPoints" type="number" step="0.5" min="1" />
              </label>
              <label>
                每天分钟数
                <input v-model="minutesPerDay" type="number" min="5" max="240" />
              </label>
              <p v-if="goalError" class="form-error">{{ goalError }}</p>
              <button type="submit" class="primary small" :disabled="savingGoal">
                {{ savingGoal ? '保存中…' : '保存目标' }}
              </button>
            </form>

            <h3 style="margin-top: 12px;">{{ SCHOOL_SUBJECT_LABELS[subject] }}学校考试记录</h3>
            <p v-if="!growth?.school_exams?.length" class="muted">不足以判断：暂无已确认的学科学校考试成绩。</p>
            <div v-else class="compact-table-wrap">
              <table class="compact-table">
                <thead>
                  <tr>
                    <th>考试日期</th>
                    <th>考试名称</th>
                    <th>成绩</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="exam in growth.school_exams" :key="exam.exam_id">
                    <td class="muted small">{{ exam.exam_date }}</td>
                    <td><b>{{ exam.title }}</b></td>
                    <td>
                      <span v-if="exam.earned_points !== null && exam.max_points !== null">{{ exam.earned_points }} / {{ exam.max_points }} 分</span>
                      <span v-else class="muted small">不足以判断：{{ exam.missing_reason }}</span>
                    </td>
                    <td>
                      <button type="button" class="ghost small" @click="emit('navigate', 'reflection', {subject, examId: exam.exam_id})">学校考试复盘</button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section class="card" aria-label="已核实可比的小问表现">
            <h2>已核实的可比进展</h2>
            <p v-if="!growth?.progress_records?.length" class="muted">不足以判断：需要后续学校考试、逐题人工确认及完整九维可比性审核。</p>
            <p class="small muted">只展示已核实可比的学校考试小问变化；训练完成、自评及练习正确率不能替代学校考试证据，也不证明训练直接造成分数变化。</p>
            <article v-for="record in growth?.progress_records ?? []" :key="record.id" class="card" style="margin-top: 12px;">
              <p><b>{{ record.previous.exam_date }}</b> {{ record.previous.earned_points }} / {{ record.previous.max_points }} 分 → <b>{{ record.later.exam_date }}</b> {{ record.later.earned_points }} / {{ record.later.max_points }} 分</p>
              <p>{{ record.change === 'improved' ? '本次表现提高' : record.change === 'declined' ? '本次表现下降' : '本次表现持平' }}</p>
              <details>
                <summary>查看九项可比性审核依据</summary>
                <p v-for="(label, key) in {subject:'学科', knowledge:'知识点', question_type:'题型', subquestion_and_skill:'小问及解题要求', scoring_rule:'评分规则', max_points:'满分', difficulty:'难度依据', exam_conditions:'开闭卷条件', paper_source:'试卷来源'}" :key="key" class="small">
                  {{ label }}：{{ record.basis[key]?.evidence }}
                </p>
              </details>
            </article>
          </section>
        </template>

        <!-- 2. 当前关注重点 -->
        <template v-else-if="activeTab === 'focus'">
          <section class="card" aria-label="当前关注重点">
            <div class="card-head">
              <div>
                <h2>当前关注重点（{{ growth?.opportunities?.length ?? 0 }}）</h2>
                <p class="card-sub">依据已确认学校考试失分记录整理的下一步练习方向，不作分数预测。</p>
                <p class="tiny muted" style="margin: 4px 0 0;">学习上下文：{{ subjectStateSummary }}</p>
              </div>
              <button v-if="subject === 'math' || subject === 'ethics'" type="button" class="primary small" @click="emit('navigate', 'practice', {subject, goalId: growth?.current_goal?.id, specialty: subject === 'math' ? 'math_function' : 'ethics_open_book'})">
                {{ subject === 'math' ? '进入函数专项训练' : '进入道法开卷训练' }}
              </button>
            </div>
            <p v-if="!growth?.opportunities?.length" class="muted">尚无已确认的知识点失分依据。</p>
            <div v-else class="growth-focus-list" style="margin-top: 8px; display: grid; gap: 10px;">
              <article v-for="op in growth.opportunities" :key="op.knowledge_id" class="home-gap-item" :aria-label="`关注问题：${op.knowledge_name}`">
                <div class="home-gap-main">
                  <p v-if="learningContext?.subject === subject && op.records.some(row => row.item_id === learningContext?.itemId)" role="status" class="tiny">从校考复盘返回的对应关注问题</p>
                  <b>{{ formatStudentKnowledgeLabel(op.knowledge_name) }}</b>
                  <p class="tiny muted" style="margin: 0;">{{ op.exam_count }} 场学校考试 · {{ op.sample_count }} 条已确认失分 · {{ op.reason }}</p>
                </div>
                <div class="home-gap-actions" style="flex-wrap: wrap;">
                  <button type="button" class="ghost small" @click="navigate('reflection', op)">对应校考复盘</button>
                  <button type="button" class="ghost small" :disabled="!op.practice_knowledge_code" @click="navigate('knowledge', op)">对应知识点</button>
                  <button type="button" class="primary small" :disabled="!op.practice_knowledge_code" @click="navigate('practice', op)">定向练习</button>
                  <button v-if="subject === 'math' && isMathFunctionKnowledgeCode(op.knowledge_id)" type="button" class="ghost small" @click="emit('navigate', 'practice', {subject, goalId: growth?.current_goal?.id, itemId: op.records[0]?.item_id, sourceItemIds: op.records.map(row => row.item_id), specialty: 'math_function'})">从原校考问题进入函数纠错</button>
                </div>
              </article>
            </div>
          </section>
        </template>

        <!-- 3. 效果观察闭环 -->
        <template v-else-if="activeTab === 'observation'">
          <p class="tiny muted" style="margin: 0 2px;">学习上下文：{{ subjectStateSummary }}</p>
          <EffectObservationPanel
            :client="client"
            :subject="subject"
            :goal-id="growth?.current_goal?.id ?? null"
            hide-objective-validation
            @navigate="(view, ctx) => emit('navigate', view, ctx)"
          />
        </template>

        <!-- 3. 独立复测 -->
        <template v-else-if="activeTab === 'test'">
          <section class="card" aria-label="独立未见题复测">
            <h2>独立未见题复测</h2>
            <p v-if="subject === 'ethics'" class="muted">道法尚无已审核发布的客观未见题复测集，请使用开卷专项训练与教材索引。</p>
            <ValidationPanel v-else-if="validation" :validation="validation" />
            <p v-else class="muted">尚未取得足够的独立未见题对比样本，暂不作对比判断。</p>
            <div v-if="subject !== 'ethics'" class="actions">
              <button type="button" class="primary small" @click="emit('goView', 'practice')">前往独立诊断 →</button>
            </div>
          </section>
        </template>

        <!-- 4. 知识掌握 -->
        <template v-else>
          <TextbookIndexPanel v-if="subject === 'ethics'" :client="client" />
          <template v-else>
            <section class="card" aria-label="成长状态总览">
              <div class="card-head">
                <div>
                  <h2>{{ SCHOOL_SUBJECT_LABELS[subject] }}知识掌握概览</h2>
                  <p class="card-sub">仅依据已有独立练习与已确认校考客观证据；证据不足时不判断掌握情况。</p>
                </div>
                <button type="button" class="primary small" @click="emit('goView', 'knowledge')">查看知识点图谱 →</button>
              </div>
              <template v-if="growth">
                <p v-if="growth.knowledge_status === 'mapping_pending'" role="status">知识点体系尚待审核，当前无法判断知识点掌握情况。</p>
                <p v-else-if="growth.knowledge_status === 'no_evidence'">已有知识点体系，尚无有效考试证据，不足以判断掌握情况。</p>
                <div v-if="growth.summary_counts" class="growth-kpis">
                  <div class="kpi-tile ok"><b>{{ growth.summary_counts.mastered_count ?? 0 }}</b><span>已掌握</span></div>
                  <div class="kpi-tile bad"><b>{{ growth.summary_counts.weak_count ?? 0 }}</b><span>待突破</span></div>
                  <div class="kpi-tile wait"><b>{{ growth.summary_counts.insufficient_count ?? 0 }}</b><span>证据不足</span></div>
                  <div class="kpi-tile neutral"><b>{{ growth.summary_counts.untested_count ?? 0 }}</b><span>暂未测验</span></div>
                </div>
                <div v-if="growth.knowledge_status !== 'mapping_pending'" class="domain-visual-grid">
                  <div v-if="radarGeom" class="radar-box" aria-label="领域能力分布雷达图">
                    <h3>知识领域能力雷达</h3>
                    <svg viewBox="-34 -10 348 300" class="radar-svg" style="max-height: 205px;" role="img" aria-label="各知识领域实测得分率雷达图">
                      <polygon v-for="(pts, idx) in radarGeom.ringPolygons" :key="idx" :points="pts" class="radar-ring" />
                      <line v-for="ax in radarGeom.axes" :key="`axis-${ax.code}`" :x1="radarGeom.cx" :y1="radarGeom.cy" :x2="ax.xEnd" :y2="ax.yEnd" class="radar-axis" />
                      <polygon :points="radarGeom.dataPolygon" class="radar-area" />
                      <circle v-for="ax in radarGeom.axes" :key="`pt-${ax.code}`" :cx="ax.xVal" :cy="ax.yVal" r="4" :class="ax.tested ? 'radar-dot tested' : 'radar-dot untested'" />
                      <text v-for="ax in radarGeom.axes" :key="`lbl-${ax.code}`" :x="ax.xLabel" :y="ax.yLabel" text-anchor="middle" class="radar-label">{{ ax.name.replace(/^（.*?）|\(.*?\)/g, '').slice(0, 6) }}</text>
                    </svg>
                  </div>
                  <div class="domain-bars-box" aria-label="分领域掌握进度条">
                    <h3>分领域掌握详情</h3>
                    <ul class="domain-bar-list">
                      <li v-for="d in growth.domain_radar" :key="d.domain_code" class="domain-bar-row">
                        <div class="domain-bar-head"><b>{{ d.domain_name }}</b><span class="domain-rate-text">{{ fmtPct(d.observed_rate) }}</span></div>
                        <div class="bar-track" aria-hidden="true"><div class="bar-fill" :style="{ width: d.observed_rate !== null && d.observed_rate !== undefined ? `${Math.round(d.observed_rate * 100)}%` : '0%' }" /></div>
                        <div class="domain-bar-meta"><span class="ok-txt">掌握 {{ d.mastered_count }}</span><span class="bad-txt">待突破 {{ d.weak_count }}</span><span class="muted">未知/未测 {{ d.insufficient_count + d.untested_count }}</span></div>
                      </li>
                    </ul>
                  </div>
                </div>
                <Note title="评价口径声明" tone="discipline">{{ growth.disclaimer }}</Note>
              </template>
            </section>

            <div v-if="growth && growth.knowledge_status !== 'mapping_pending'" class="strength-weak-grid">
              <section class="card strength-card" aria-label="当前优势知识点">
                <div class="card-head"><h2>已掌握 ({{ growth.strengths.length }})</h2><span class="chip good">稳固保持</span></div>
                <p v-if="growth.strengths.length === 0" class="muted">尚未形成达到稳定阈值（{{ Math.round(growth.planning_threshold * 100) }}% 且 ≥3 题独立样本）的知识点。</p>
                <ul v-else class="growth-topic-list wb-scroll-col" style="max-height: 165px;">
                  <li v-for="item in growth.strengths" :key="item.code" class="growth-topic-row ok">
                    <div class="topic-row-main"><b>{{ item.name }}</b><small class="muted">已验 {{ item.sample_size }} 题 · 得分率 {{ fmtPct(item.observed_rate) }}</small></div>
                  </li>
                </ul>
              </section>
              <section class="card weakness-card" aria-label="当前薄弱知识点">
                <div class="card-head"><h2>待突破 ({{ growth.weaknesses.length }})</h2><span class="chip bad">重点巩固</span></div>
                <p v-if="growth.weaknesses.length === 0" class="muted">暂未发现已确认低于阈值的薄弱知识点。</p>
                <ul v-else class="growth-topic-list wb-scroll-col" style="max-height: 165px;">
                  <li v-for="item in growth.weaknesses" :key="item.code" class="growth-topic-row bad">
                    <div class="topic-row-main"><b>{{ item.name }}</b><small class="muted">已验 {{ item.sample_size }} 题 · 得分率 {{ fmtPct(item.observed_rate) }}</small></div>
                    <button type="button" class="primary small" @click="emit('goPracticeFocus', item.code)">针对练习</button>
                  </li>
                </ul>
              </section>
            </div>
          </template>
        </template>
      </div>
    </div>
  </div>
</template>
