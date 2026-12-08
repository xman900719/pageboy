<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  describeError,
  SCHOOL_SUBJECT_LABELS,
  SUBJECT_LABELS,
  SUBJECTS,
  type ApiClient,
  type SchoolSubject,
  type Subject,
} from '../../api'
import { ATTACHMENT_STATUS_LABELS, type AdminViewId } from '../../copy'
import { getReportMatchStateLabel, getReportStatusLabel } from '../../config/knowledge'
import type { LedgerSubTab } from '../../views/AdminView.vue'
import type { ExamTabId } from './SchoolExamCard.vue'

export interface AdminRouteTarget {
  view: Exclude<AdminViewId, 'queue'>
  subject?: Subject
  examSubject?: SchoolSubject
  examId?: string
  examTab?: ExamTabId
  scoreStep?: 'pick' | 'upload' | 'sync' | 'reports'
  reportId?: string
  pairKey?: string
  attemptId?: string
  sourceId?: string
  ledgerSubTab?: LedgerSubTab
}

export interface TodoItem {
  id: string
  area: 'exams' | 'diagnostics' | 'ledger' | 'knowledge'
  areaLabel: string
  subjectLabel: string
  title: string
  detail: string
  target: AdminRouteTarget
}

type ModuleStatus = 'loading' | 'ready' | 'error'

const props = defineProps<{
  client: ApiClient
}>()

const emit = defineEmits<{
  (e: 'navigate', target: AdminRouteTarget): void
}>()

const filterArea = ref<'all' | 'exams' | 'diagnostics' | 'ledger' | 'knowledge'>('all')
const filterSubject = ref<string>('all')
const filterSubType = ref<'all' | 'report' | 'compare' | 'other'>('all')
const items = ref<TodoItem[]>([])
const moduleStatus = ref<Record<'exams' | 'diagnostics' | 'ledger' | 'knowledge', ModuleStatus>>({
  exams: 'loading',
  diagnostics: 'loading',
  ledger: 'loading',
  knowledge: 'loading',
})
const moduleErrors = ref<Partial<Record<'exams' | 'diagnostics' | 'ledger' | 'knowledge', string>>>({})

const isAnyLoading = computed(() => Object.values(moduleStatus.value).some(s => s === 'loading'))
const failedModules = computed(() =>
  (['exams', 'diagnostics', 'ledger', 'knowledge'] as const).filter(k => moduleStatus.value[k] === 'error'),
)
const availableSubjects = computed(() => {
  const set = new Set(items.value.map(it => it.subjectLabel))
  return Array.from(set)
})

const visibleItems = computed(() =>
  items.value.filter(it => {
    if (filterArea.value !== 'all' && it.area !== filterArea.value) return false
    if (filterSubject.value !== 'all' && it.subjectLabel !== filterSubject.value) return false
    if (filterSubType.value === 'report' && !it.id.startsWith('rep-')) return false
    if (filterSubType.value === 'compare' && !it.id.startsWith('cmp-')) return false
    if (filterSubType.value === 'other' && (it.id.startsWith('rep-') || it.id.startsWith('cmp-'))) return false
    return true
  }),
)

const areaLabels: Record<'exams' | 'diagnostics' | 'ledger' | 'knowledge', string> = {
  exams: '学校考试',
  diagnostics: '错题诊断',
  ledger: '题库',
  knowledge: '知识点库',
}

/** 现有 main 接口暂无法跨对象自动计数的项目，必须如实标明「无法统计」，严禁误报为 0。 */
const uncountableNotices = ref<{ id: string; area: 'exams' | 'ledger' | 'knowledge'; title: string; detail: string; target?: AdminRouteTarget }[]>([
  {
    id: 'unc-exam-drafts',
    area: 'exams',
    title: '跨场校考未确认逐题草稿与待确认题干',
    detail: '当前校考列表接口未汇总跨场草稿数，暂无法自动统计，请按场次进入「明细核对」核查。',
    target: { view: 'exams', examSubject: 'math', examTab: 'papers' },
  },
  {
    id: 'unc-ledger-questions',
    area: 'ledger',
    title: '跨题源待审常规题目',
    detail: '当前常规题源列表暂未汇总跨题源待审题目数，暂无法自动统计，请进入题库逐源核查。',
    target: { view: 'ledger', subject: 'math', ledgerSubTab: 'versions' },
  },
])

const visibleUncountable = computed(() =>
  uncountableNotices.value.filter(u => filterArea.value === 'all' || u.area === filterArea.value),
)

function areaBadge(area: 'exams' | 'diagnostics' | 'ledger' | 'knowledge'): string {
  const st = moduleStatus.value[area]
  if (st === 'loading') return '未加载'
  if (st === 'error') return '加载失败'
  const cnt = items.value.filter(it => it.area === area).length
  return `${cnt} 项已定位`
}

async function loadAll() {
  moduleStatus.value = { exams: 'loading', diagnostics: 'loading', ledger: 'loading', knowledge: 'loading' }
  moduleErrors.value = {}
  const collected: TodoItem[] = []

  uncountableNotices.value = uncountableNotices.value.filter(u => u.id !== 'kg-ethics-readonly')

  const pExams = (async () => {
    try {
      const [exams, cmp, reports] = await Promise.all([
        props.client.schoolExams('all'),
        props.client.adminComparisons(),
        props.client.schoolExamReports(),
      ])
      for (const ex of exams) {
        if (!ex.confirmed_by_user) {
          const subj = (ex.subject === 'all' ? 'math' : ex.subject) as SchoolSubject
          collected.push({
            id: `exam-${ex.id}`,
            area: 'exams',
            areaLabel: '学校考试',
            subjectLabel: ex.subject === 'all' ? '全科归档' : SCHOOL_SUBJECT_LABELS[subj],
            title: `核对校考总分与档案：${ex.title}`,
            detail: `${ex.exam_date} · 尚未确认总分`,
            target: { view: 'exams', examSubject: subj, examId: ex.id, examTab: 'scores' },
          })
        }
      }
      for (const rep of reports) {
        if (rep.status !== 'confirmed') {
          collected.push({
            id: `rep-${rep.id}`,
            area: 'exams',
            areaLabel: '学校考试',
            subjectLabel: '全科报告',
            title: `核对并确认学校考试报告：${rep.title}`,
            detail: `匹配状态：${rep.match_state ? getReportMatchStateLabel(rep.match_state) : getReportStatusLabel(rep.status)}`,
            target: { view: 'exams', examSubject: 'math', examTab: 'scores', scoreStep: 'reports', reportId: rep.id },
          })
        }
      }
      for (const obs of cmp.pending_observations ?? []) {
        const subj = obs.subject as SchoolSubject
        collected.push({
          id: `cmp-${obs.previous_item_id}-${obs.later_item_id}`,
          area: 'exams',
          areaLabel: '学校考试',
          subjectLabel: SCHOOL_SUBJECT_LABELS[subj] ?? '未知学科',
          title: `九维可比性审核：${obs.knowledge_name}`,
          detail: `${obs.previous_exam_title} → ${obs.later_exam_title}（${obs.queue_reason === 'stale_source_snapshot' ? '源快照变化需重审' : '新后续校考待审'}）`,
          target: {
            view: 'exams',
            examSubject: subj,
            examTab: 'compare',
            pairKey: `${obs.previous_item_id}-${obs.later_item_id}`,
          },
        })
      }
      moduleStatus.value.exams = 'ready'
    } catch (e) {
      moduleStatus.value.exams = 'error'
      moduleErrors.value.exams = describeError(e)
    }
  })()

  const pDiag = (async () => {
    try {
      const lists = await Promise.all(SUBJECTS.map(async s => [s, await props.client.adminWrongDiagnostics(s, 50)] as const))
      for (const [s, rows] of lists) {
        for (const r of rows) {
          if (!r.has_diagnosis || !r.selected_option_id) {
            const label = r.knowledge_titles?.[0] || r.stem_excerpt || '错题'
            collected.push({
              id: `diag-${r.attempt_id}`,
              area: 'diagnostics',
              areaLabel: '错题诊断',
              subjectLabel: SUBJECT_LABELS[s],
              title: !r.has_diagnosis ? `生成错因分析：${label}` : `确认解决对策：${label}`,
              detail: !r.has_diagnosis ? '尚未生成 AI 错因诊断' : '已生成诊断，待确认三选一对策',
              target: { view: 'diagnostics', subject: s, attemptId: r.attempt_id },
            })
          }
        }
      }
      moduleStatus.value.diagnostics = 'ready'
    } catch (e) {
      moduleStatus.value.diagnostics = 'error'
      moduleErrors.value.diagnostics = describeError(e)
    }
  })()

  const pLedger = (async () => {
    try {
      const [sources, p2Res] = await Promise.all([
        props.client.adminSources(),
        props.client.adminP2Questions(),
      ])
      for (const src of sources) {
        if (!src.source.verified) {
          const s = src.source.subject as Subject
          collected.push({
            id: `src-${src.id}`,
            area: 'ledger',
            areaLabel: '题库',
            subjectLabel: SUBJECT_LABELS[s] ?? '未知学科',
            title: `审核题源与版权：${src.source.title}`,
            detail: `当前状态：未审核（上传新附件后需重审）`,
            target: { view: 'ledger', subject: s, ledgerSubTab: 'sources', sourceId: src.id },
          })
        }
        const pendingAtt = src.attachments.find(a => a.status !== 'confirmed')
        if (pendingAtt) {
          const s = src.source.subject as Subject
          collected.push({
            id: `att-${src.id}-${pendingAtt.id}`,
            area: 'ledger',
            areaLabel: '题库',
            subjectLabel: SUBJECT_LABELS[s] ?? '未知学科',
            title: `附件解析与确认导入：${pendingAtt.filename}`,
            detail: `题源：${src.source.title} · 状态：${ATTACHMENT_STATUS_LABELS[pendingAtt.status] ?? '待处理'}`,
            target: { view: 'ledger', subject: s, ledgerSubTab: 'attachments', sourceId: src.id },
          })
        }
      }
      const pendingP2 = p2Res.items.filter(q => q.status !== 'published')
      if (pendingP2.length > 0) {
        collected.push({
          id: 'p2-pending-questions',
          area: 'ledger',
          areaLabel: '题库',
          subjectLabel: '专项训练题',
          title: `审核或发布专项训练题（${pendingP2.length} 题待处理）`,
          detail: `区分训练池（变式/开卷）与保留题池（限时独立检验）`,
          target: { view: 'ledger', subject: 'math', ledgerSubTab: 'versions' },
        })
      }
      moduleStatus.value.ledger = 'ready'
    } catch (e) {
      moduleStatus.value.ledger = 'error'
      moduleErrors.value.ledger = describeError(e)
    }
  })()

  const pKnowledge = (async () => {
    try {
      const [results, textbook] = await Promise.all([
        Promise.all(
          SUBJECTS.map(async s => {
            const [cands, legacy] = await Promise.all([
              props.client.adminKnowledgeCandidates(s),
              props.client.adminKnowledgeLegacyMapping(s),
            ])
            return { s, cands, legacy }
          }),
        ),
        props.client.adminTextbookIndex(),
      ])
      for (const { s, cands, legacy } of results) {
        const pendingNodes = cands.filter(n => n.review_status !== 'approved')
        if (pendingNodes.length > 0) {
          collected.push({
            id: `kg-nodes-${s}`,
            area: 'knowledge',
            areaLabel: '知识点库',
            subjectLabel: SUBJECT_LABELS[s],
            title: `审核候选知识点（${pendingNodes.length} 个待审）`,
            detail: `课标审定通过后方可发布正式版本快照`,
            target: { view: 'knowledge', subject: s },
          })
        }
        const pendingLegacy = (legacy?.summary as { pending_human_review_count?: number } | undefined)?.pending_human_review_count ?? 0
        if (pendingLegacy > 0) {
          collected.push({
            id: `kg-legacy-${s}`,
            area: 'knowledge',
            areaLabel: '知识点库',
            subjectLabel: SUBJECT_LABELS[s],
            title: `审核历史知识映射（${pendingLegacy} 项待裁决）`,
            detail: `旧体系映射裁决`,
            target: { view: 'knowledge', subject: s },
          })
        }
      }
      if (textbook) {
        const unmappedEntries = textbook.entries.filter(e => !e.knowledge_codes?.length).length
        const unpublishedBooks = textbook.books.filter(b => b.review_status === 'not_published_owner_reported').length
        if (unmappedEntries > 0 || unpublishedBooks > 0) {
          uncountableNotices.value.push({
            id: 'kg-ethics-readonly',
            area: 'knowledge',
            title: `道德与法治教材索引只读状态（${unmappedEntries} 条目正式映射待审）`,
            detail: `共 ${textbook.books.length} 册（${unpublishedBooks} 册待出版）；本轮仅作只读状态展示，不接入四科数学知识点库。`,
          })
        }
      }
      moduleStatus.value.knowledge = 'ready'
    } catch (e) {
      moduleStatus.value.knowledge = 'error'
      moduleErrors.value.knowledge = describeError(e)
    }
  })()

  await Promise.all([pExams, pDiag, pLedger, pKnowledge])
  items.value = collected
}

onMounted(() => { void loadAll() })
</script>

<template>
  <section class="admin-workspace" aria-label="待办工作台">
    <div class="home-heading">
      <div>
        <h1>待办工作台</h1>
        <p class="muted">先处理需要人工确认的事项，点击可直接进入对应模块与处理步骤。</p>
      </div>
      <button type="button" class="ghost small" :disabled="isAnyLoading" @click="loadAll">
        {{ isAnyLoading ? '加载中…' : '刷新待办' }}
      </button>
    </div>

    <div class="step-rail-layout">
      <aside class="card rail-panel" aria-label="筛选待办">
        <h3>按模块筛选</h3>
        <div class="rail-list">
          <button type="button" :class="['rail-btn', filterArea === 'all' ? 'on' : '']" @click="filterArea = 'all'">
            <span>
              <b>全部待办</b>
              <small>
                {{ isAnyLoading ? '未加载完成…' : failedModules.length ? '部分加载失败' : `已定位 ${items.length} 项` }}
              </small>
            </span>
          </button>
          <button
            v-for="area in (['exams', 'diagnostics', 'ledger', 'knowledge'] as const)"
            :key="area"
            type="button"
            :class="['rail-btn', filterArea === area ? 'on' : '']"
            @click="filterArea = area"
          >
            <span>
              <b>{{ areaLabels[area] }}</b>
              <small>{{ areaBadge(area) }}</small>
            </span>
          </button>
        </div>
      </aside>

      <div class="view-stack" style="min-width: 0;">
        <!-- 失败告警区：严禁误报为 0 项待办 -->
        <section v-if="failedModules.length > 0" class="card todo-error-card" role="alert" aria-label="待办加载失败提示">
          <h3>部分模块待办加载失败（未统计在内，请勿视为零待办）</h3>
          <p v-for="m in failedModules" :key="m" class="form-error small">
            {{ areaLabels[m] }}：{{ moduleErrors[m] }}
          </p>
          <button type="button" class="primary small" @click="loadAll">重试加载</button>
        </section>

        <!-- 主待办队列 -->
        <section class="card" aria-label="需要处理的事项">
          <div class="card-head">
            <h2>需要人工处理</h2>
            <span v-if="isAnyLoading" class="chip wait">未加载完成</span>
            <span v-else-if="failedModules.length > 0" class="chip bad">存在加载失败</span>
            <span v-else-if="visibleItems.length === 0" class="chip good">已定位事项：零待办</span>
            <span v-else class="chip wait">已定位 {{ visibleItems.length }} 项</span>
          </div>

          <div v-if="items.length > 0" class="todo-filter-strip">
            <div class="filter-pills" role="group" aria-label="按待办类型筛选">
              <button type="button" :class="['chip-btn', filterSubType === 'all' ? 'selected' : '']" @click="filterSubType = 'all'">全部类型</button>
              <button type="button" :class="['chip-btn', filterSubType === 'report' ? 'selected' : '']" @click="filterSubType = 'report'">报告核对</button>
              <button type="button" :class="['chip-btn', filterSubType === 'compare' ? 'selected' : '']" @click="filterSubType = 'compare'">九维可比</button>
              <button type="button" :class="['chip-btn', filterSubType === 'other' ? 'selected' : '']" @click="filterSubType = 'other'">其他事项</button>
            </div>
            <div v-if="availableSubjects.length > 1" class="filter-pills" role="group" aria-label="按学科筛选待办">
              <button type="button" :class="['chip-btn', filterSubject === 'all' ? 'selected' : '']" @click="filterSubject = 'all'">全部学科</button>
              <button
                v-for="s in availableSubjects"
                :key="s"
                type="button"
                :class="['chip-btn', filterSubject === s ? 'selected' : '']"
                @click="filterSubject = s"
              >
                {{ s }}
              </button>
            </div>
          </div>

          <p v-if="isAnyLoading" class="muted" role="status">正在读取各业务模块待办状态…</p>
          <p v-else-if="failedModules.length === 0 && visibleItems.length === 0" class="muted">
            当前筛选范围内可自动统计的事项为零待办。下方「无法自动统计」入口仍需按需进入模块核查。
          </p>

          <div v-if="visibleItems.length > 0" class="todo-queue-list wb-scroll-col">
            <button
              v-for="it in visibleItems"
              :key="it.id"
              type="button"
              class="queue-btn"
              @click="emit('navigate', it.target)"
            >
              <span>
                <b>{{ it.title }}</b>
                <small>{{ it.areaLabel }} · {{ it.subjectLabel }} · {{ it.detail }}</small>
              </span>
              <span class="arr" aria-hidden="true">›</span>
            </button>
          </div>
        </section>

        <!-- 无法统计诚实说明区 -->
        <section v-if="visibleUncountable.length > 0" class="card" aria-label="暂无法自动统计的核查入口">
          <div class="card-head">
            <h3>暂无法自动统计（需进入模块人工核查）</h3>
            <span class="chip">无法统计</span>
          </div>
          <div class="todo-queue-list">
            <template v-for="u in visibleUncountable" :key="u.id">
              <button
                v-if="u.target"
                type="button"
                class="queue-btn"
                @click="emit('navigate', u.target)"
              >
                <span>
                  <b>{{ u.title }}</b>
                  <small>{{ u.detail }}</small>
                </span>
                <span class="arr" aria-hidden="true">›</span>
              </button>
              <div v-else class="queue-btn" aria-label="只读状态说明">
                <span>
                  <b>{{ u.title }}</b>
                  <small>{{ u.detail }}</small>
                </span>
                <span class="chip">只读</span>
              </div>
            </template>
          </div>
        </section>
      </div>
    </div>
  </section>
</template>

<style scoped>
.todo-error-card { border-color: #d97724; background: #fff8f3; }
.todo-filter-strip { display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; margin: 8px 0; }
.todo-queue-list { display: grid; }
.todo-queue-list.wb-scroll-col { max-height: clamp(320px, 50vh, 500px); }
</style>
