<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import {
  describeError,

  type ApiClient,
  type GrowthStatus,
  type LearningSubject,
  type LearningContext,
  SCHOOL_SUBJECTS,
  SCHOOL_SUBJECT_LABELS,
  type Validation,
} from '../api'
import TextbookIndexPanel from '../components/TextbookIndexPanel.vue'
import ValidationPanel from '../components/ValidationPanel.vue'
import EffectObservationPanel from '../components/EffectObservationPanel.vue'
import Note from '../components/Note.vue'
import type { NoticeTone } from '../components/Notice.vue'

const props = defineProps<{
  client: ApiClient
  subject: LearningSubject
  learningContext?: LearningContext | null
  notify: (text: string, tone?: NoticeTone) => void
}>()

const emit = defineEmits<{
  (e: 'goPracticeFocus', code: string): void
  (e: 'navigate', view: 'reflection' | 'knowledge' | 'practice', context: LearningContext): void
  (e: 'selectSubject', subject: LearningSubject): void
  (e: 'goView', view: 'practice' | 'growth' | 'knowledge'): void
}>()

const growth = ref<GrowthStatus | null>(null)
const validation = ref<Validation | null>(null)
const allGrowth = ref<Partial<Record<LearningSubject, GrowthStatus>>>({})
let loadVersion = 0
const loading = ref(false)
const error = ref('')

// 目标设定表单状态
const showGoalForm = ref(false)
const targetPoints = ref('')
const maxPoints = ref('100')
const minutesPerDay = ref('20')
const savingGoal = ref(false)
const goalError = ref('')

async function loadAll() {
  const version = ++loadVersion
  const subject = props.subject
  loading.value = true
  allGrowth.value = {}
  error.value = ''
  growth.value = null
  validation.value = null
  targetPoints.value = ''
  maxPoints.value = '100'
  minutesPerDay.value = '20'
  try {
    const results = await Promise.allSettled(SCHOOL_SUBJECTS.map(s => props.client.growthStatus(s)))
    if (version !== loadVersion) return
    const next: Partial<Record<LearningSubject, GrowthStatus>> = {}
    results.forEach((result, i) => { if (result.status === 'fulfilled') next[SCHOOL_SUBJECTS[i]!] = result.value })
    allGrowth.value = next
    const g = next[subject]
    if (!g) throw new Error('该学科成长证据加载失败，请重试。')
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
    <section class="card" aria-label="我的提分挑战">
      <h2>我的提分挑战</h2>
      <p>全科挑战：依据已确认的校考问题，选择下一步学习行动。</p>
      <p class="muted">五科目标独立管理；不计算全科目标增量，不预测下次考试成绩，不承诺提分结果。</p>
      <ul aria-label="五科整体努力方向">
        <li v-for="s in SCHOOL_SUBJECTS" :key="s">
          <b>{{ SCHOOL_SUBJECT_LABELS[s] }}</b>：
          <template v-if="allGrowth[s]?.opportunities?.length">
            <span v-for="op in allGrowth[s]!.opportunities" :key="op.knowledge_id">{{ op.knowledge_name }}（{{ op.reason }}）；</span>
          </template>
          <span v-else>不足以判断：{{ allGrowth[s] ? '尚无已确认的关注问题，请补齐校考与逐题依据' : '证据加载未完成或失败' }}</span>
        </li>
      </ul>
    </section>
    <section class="card" aria-label="五科学科目标">
      <h2>学科目标</h2>
      <div class="explore-chip-grid">
        <button v-for="s in SCHOOL_SUBJECTS" :key="s" type="button" class="explore-node-btn" @click="emit('selectSubject', s)">
          <b>{{ SCHOOL_SUBJECT_LABELS[s] }}</b>
          <span v-if="allGrowth[s]?.current_goal">目标 {{ allGrowth[s]!.current_goal!.target_points }} / {{ allGrowth[s]!.current_goal!.max_points }}</span>
          <span v-else>尚未设定目标</span>
          <small>{{ allGrowth[s]?.evidence_gaps?.join('；') || (allGrowth[s] ? '查看该科成绩和成长依据' : '不足以判断：加载未完成或失败') }}</small>
        </button>
      </div>
      <h3>{{ SCHOOL_SUBJECT_LABELS[subject] }}真实校考成绩</h3>
      <p v-if="!growth?.school_exams?.length">不足以判断：暂无已确认的学科校考成绩。</p>
      <p v-for="exam in growth?.school_exams ?? []" :key="exam.exam_id">
        {{ exam.title }} · {{ exam.exam_date }} ·
        <span v-if="exam.earned_points !== null && exam.max_points !== null">{{ exam.earned_points }} / {{ exam.max_points }} 分</span>
        <span v-else>不足以判断：{{ exam.missing_reason }}</span>
        <button type="button" class="ghost small" @click="emit('navigate', 'reflection', {subject, examId: exam.exam_id})">校考复盘</button>
      </p>
    </section>
    <!-- 学习目标设定 + 独立复测阶段对比 -->
    <section class="card" aria-label="学习目标与阶段验证">
      <div class="card-head">
        <div>
          <h2>学科目标与训练验证</h2>
          <p v-if="growth?.current_goal" class="card-sub">
            目标版本 v{{ growth.current_goal.version }} · 目标 {{ growth.current_goal.target_points }} / {{ growth.current_goal.max_points }} 分 · 每天 {{ growth.current_goal.minutes_per_day }} 分钟
          </p>
          <p v-else class="card-sub">尚未设定学习目标，可在此记录每日练习期望。</p>
        </div>
        <button type="button" class="ghost small" @click="showGoalForm = !showGoalForm">
          {{ showGoalForm ? '收起表单' : (growth?.current_goal ? '修改目标' : '设定目标') }}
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

      <button v-if="subject === 'math' || subject === 'ethics'" type="button" class="primary small" @click="emit('navigate', 'practice', {subject, goalId: growth?.current_goal?.id, specialty: subject === 'math' ? 'math_function' : 'ethics_open_book'})">{{ subject === 'math' ? '函数综合专项训练' : '道法九上开卷训练' }}</button>
      <ValidationPanel v-if="validation" :validation="validation" />
    </section>
    <section class="card" aria-label="优先赢分机会">
      <h2>优先赢分机会</h2>
      <p v-if="!growth?.opportunities?.length">不足以判断：尚无已确认的知识点失分依据。</p>
      <article v-for="op in growth?.opportunities ?? []" :key="op.knowledge_id" class="card" :aria-label="`成长问题：${op.knowledge_name}`">
        <p v-if="learningContext?.subject === subject && op.records.some(row => row.item_id === learningContext?.itemId)" role="status">从校考复盘返回的对应成长问题</p>
        <h3>{{ op.knowledge_name }}</h3>
        <p>{{ op.exam_count }} 场有失分记录的考试 · {{ op.sample_count }} 条已确认失分记录 · {{ op.reason }}</p>
        <p v-for="row in op.records" :key="row.item_id">{{ row.exam_date }} · {{ row.question_label }} · {{ row.earned_points }} / {{ row.max_points }} 分</p>
        <p class="muted">不同考试尚须逐项审核可比性；原始成绩并列不表示进步或退步。</p>
        <button type="button" class="ghost small" @click="navigate('reflection', op)">对应校考复盘</button>
        <button type="button" class="ghost small" :disabled="!op.practice_knowledge_code" @click="navigate('knowledge', op)">对应知识点</button>
        <p v-if="!op.practice_knowledge_code">待考点关联审核，暂不能定位正式知识点或直接练习。</p>
        <button type="button" class="primary small" :disabled="!op.practice_knowledge_code" @click="navigate('practice', op)">专项练习</button>
        <button v-if="subject === 'math'" type="button" class="ghost small" @click="emit('navigate', 'practice', {subject, goalId: growth?.current_goal?.id, itemId: op.records[0]?.item_id, sourceItemIds: op.records.map(row => row.item_id), specialty: 'math_function'})">从原校考问题进入函数纠错</button>
      </article>
    </section>
    <section class="card" aria-label="真实进步战绩">
      <h2>真实进步战绩</h2>
      <p v-if="!growth?.progress_records?.length">不足以判断：需要后续真实校考、逐题人工确认及完整可比性审核。</p>
      <p>只展示考试已经支持的表现变化；训练完成、自评及练习正确率不能替代校考证据，也不证明训练造成成绩变化。</p>
      <article v-for="record in growth?.progress_records ?? []" :key="record.id" class="card">
        <p>{{ record.previous.exam_date }} · {{ record.previous.earned_points }} / {{ record.previous.max_points }} 分 → {{ record.later.exam_date }} · {{ record.later.earned_points }} / {{ record.later.max_points }} 分</p>
        <p>{{ record.change === 'improved' ? '本次表现提高' : record.change === 'declined' ? '本次表现下降' : '本次表现持平' }}</p>
        <p v-for="(label, key) in {subject:'学科', knowledge:'知识点', question_type:'题型', subquestion_and_skill:'小问及解题要求', scoring_rule:'评分规则', max_points:'满分', difficulty:'难度依据', exam_conditions:'开闭卷条件', paper_source:'试卷来源'}" :key="key">{{ label }}：{{ record.basis[key]?.evidence }}</p>
      </article>
    </section>

    <TextbookIndexPanel v-if="subject === 'ethics'" :client="client" />
    <section class="card" aria-label="成长状态总览">
      <div class="card-head">
        <div>
          <h2>{{ SCHOOL_SUBJECT_LABELS[subject] }}成长状态总览</h2>
          <p class="card-sub">
            清晰展示当前优势模块、薄弱短板与待探索盲区；证据不足时不推算成绩。
          </p>
        </div>
        <div class="head-actions">
          <button type="button" class="ghost small" @click="loadAll" :disabled="loading">
            {{ loading ? '刷新中…' : '刷新状态' }}
          </button>
          <button type="button" class="primary small" @click="emit('goView', 'knowledge')">
            查看知识图谱
          </button>
        </div>
      </div>

      <p v-if="error" class="form-error">{{ error }}</p>

      <template v-if="growth">
        <p v-if="growth.knowledge_status === 'mapping_pending'" role="status">{{ subject === 'ethics' ? '道法知识点映射尚待审核，当前无法判断知识点掌握情况' : '知识点体系尚待审核，当前无法判断知识点掌握情况' }}</p>
        <p v-else-if="growth.knowledge_status === 'no_evidence'">已有知识点体系，尚无有效考试证据，不足以判断掌握情况。</p>
        <div v-if="growth.summary_counts" class="growth-kpis">
          <div class="kpi-tile ok">
            <b>{{ growth.summary_counts.mastered_count ?? 0 }}</b>
            <span>当前优势（已掌握）</span>
          </div>
          <div class="kpi-tile bad">
            <b>{{ growth.summary_counts.weak_count ?? 0 }}</b>
            <span>当前不足（待突破）</span>
          </div>
          <div class="kpi-tile wait">
            <b>{{ growth.summary_counts.insufficient_count ?? 0 }}</b>
            <span>证据不足（继续累积）</span>
          </div>
          <div class="kpi-tile neutral">
            <b>{{ growth.summary_counts.untested_count ?? 0 }}</b>
            <span>暂未测验盲区</span>
          </div>
        </div>

        <!-- 领域维度可视化：雷达图 + 分领域条形统计 -->
        <div v-if="growth.knowledge_status !== 'mapping_pending'" class="domain-visual-grid">
          <div v-if="radarGeom" class="radar-box" aria-label="领域能力分布雷达图">
            <h3>知识领域能力雷达</h3>
            <svg viewBox="0 0 280 280" class="radar-svg" role="img" aria-label="各知识领域实测得分率雷达图">
              <polygon
                v-for="(pts, idx) in radarGeom.ringPolygons"
                :key="idx"
                :points="pts"
                class="radar-ring"
              />
              <line
                v-for="ax in radarGeom.axes"
                :key="`axis-${ax.code}`"
                :x1="radarGeom.cx"
                :y1="radarGeom.cy"
                :x2="ax.xEnd"
                :y2="ax.yEnd"
                class="radar-axis"
              />
              <polygon :points="radarGeom.dataPolygon" class="radar-area" />
              <circle
                v-for="ax in radarGeom.axes"
                :key="`pt-${ax.code}`"
                :cx="ax.xVal"
                :cy="ax.yVal"
                r="4"
                :class="ax.tested ? 'radar-dot tested' : 'radar-dot untested'"
              />
              <text
                v-for="ax in radarGeom.axes"
                :key="`lbl-${ax.code}`"
                :x="ax.xLabel"
                :y="ax.yLabel"
                text-anchor="middle"
                class="radar-label"
              >
                {{ ax.name.replace(/^（.*?）|\(.*?\)/g, '').slice(0, 6) }}
              </text>
            </svg>
            <p class="muted tiny">实测得分率仅在具备有效作答样本后绘制；未测领域显示于中心基点。</p>
          </div>

          <div class="domain-bars-box" aria-label="分领域掌握进度条">
            <h3>分领域掌握详情</h3>
            <ul class="domain-bar-list">
              <li v-for="d in growth.domain_radar" :key="d.domain_code" class="domain-bar-row">
                <div class="domain-bar-head">
                  <b>{{ d.domain_name }}</b>
                  <span class="domain-rate-text">{{ fmtPct(d.observed_rate) }}</span>
                </div>
                <div class="bar-track" aria-hidden="true">
                  <div
                    class="bar-fill"
                    :style="{ width: d.observed_rate !== null && d.observed_rate !== undefined ? `${Math.round(d.observed_rate * 100)}%` : '0%' }"
                  />
                </div>
                <div class="domain-bar-meta">
                  <span class="ok-txt">掌握 {{ d.mastered_count }}</span>
                  <span class="bad-txt">待突破 {{ d.weak_count }}</span>
                  <span class="muted">未知/未测 {{ d.insufficient_count + d.untested_count }}</span>
                </div>
              </li>
            </ul>
          </div>
        </div>

        <Note title="评价口径声明" tone="discipline">
          {{ growth.disclaimer }}
        </Note>
      </template>
    </section>

    <!-- 优势 vs 不足 双栏形象对比 -->
    <div v-if="growth && growth.knowledge_status !== 'mapping_pending'" class="strength-weak-grid">
      <section class="card strength-card" aria-label="当前优势知识点">
        <div class="card-head">
          <h2>当前优势 ({{ growth.strengths.length }})</h2>
          <span class="chip good">稳固保持</span>
        </div>
        <p v-if="growth.strengths.length === 0" class="muted">
          尚未形成达到稳定阈值（{{ Math.round(growth.planning_threshold * 100) }}% 且 ≥3 题独立样本）的优势知识点，完成更多练习后将自动点亮。
        </p>
        <ul v-else class="growth-topic-list">
          <li v-for="item in growth.strengths" :key="item.code" class="growth-topic-row ok">
            <div class="topic-row-main">
              <b>{{ item.name }}</b>
              <small class="muted">已验 {{ item.sample_size }} 题 · 得分率 {{ fmtPct(item.observed_rate) }}</small>
            </div>
            <div class="mini-bar" aria-hidden="true">
              <div class="mini-bar-fill ok" :style="{ width: `${Math.round((item.observed_rate ?? 0) * 100)}%` }" />
            </div>
          </li>
        </ul>
      </section>

      <section class="card weakness-card" aria-label="当前不足与薄弱短板">
        <div class="card-head">
          <h2>当前不足 ({{ growth.weaknesses.length }})</h2>
          <span class="chip bad">重点突破</span>
        </div>
        <p v-if="growth.weaknesses.length === 0" class="muted">
          暂未发现已确认低于阈值的薄弱知识点。如果仍有“证据不足”或“暂未测验”项目，建议通过综合练习继续排查。
        </p>
        <ul v-else class="growth-topic-list">
          <li v-for="item in growth.weaknesses" :key="item.code" class="growth-topic-row bad">
            <div class="topic-row-main">
              <b>{{ item.name }}</b>
              <small class="muted">已验 {{ item.sample_size }} 题 · 得分率 {{ fmtPct(item.observed_rate) }}</small>
            </div>
            <button
              type="button"
              class="primary small"
              @click="emit('goPracticeFocus', item.code)"
            >
              针对练习
            </button>
          </li>
        </ul>
      </section>
    </div>

    <!-- 证据不足与待探索盲区 -->
    <section
      v-if="growth && (growth.developing.length > 0 || growth.untested_highlights.length > 0)"
      class="card"
      aria-label="证据不足与待探索盲区"
    >
      <div class="card-head">
        <div>
          <h2>待巩固与待测探索</h2>
          <p class="card-sub">样本量不足 3 题或尚未测验的知识点暂不下定论，点选即可定向体验练习。</p>
        </div>
      </div>
      <div class="explore-chip-grid">
        <button
          v-for="item in [...growth.developing, ...growth.untested_highlights].slice(0, 14)"
          :key="item.code"
          type="button"
          class="explore-node-btn"
          @click="emit('goPracticeFocus', item.code)"
        >
          <span>{{ item.name }}</span>
          <small>{{ item.sample_size > 0 ? `${item.sample_size} 题 · ${fmtPct(item.observed_rate)}` : '未测验' }}</small>
        </button>
      </div>
    </section>

    <!-- P3 效果观察闭环（独立加载，异常不影响上方 P1 既有内容） -->
    <EffectObservationPanel
      :client="client"
      :subject="subject"
      :goal-id="growth?.current_goal?.id ?? null"
      @navigate="(view, ctx) => emit('navigate', view, ctx)"
    />

  </div>
</template>
