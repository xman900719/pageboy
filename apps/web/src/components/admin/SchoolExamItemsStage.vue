<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  describeError,
  SCHOOL_SUBJECT_LABELS,
  type ApiClient,
  type SchoolErrorCategory,
  type SchoolExam,
  type SchoolExamDetail,
  type SchoolExamItem,
  type SchoolSubject,
} from '../../api'
import { fmtPoints } from '../../copy'
import { getSchoolErrorCategoryLabel, resolveKnowledgeCodeInput } from '../../config/knowledge'
import { formatQuestionLabelHeading, inferSchoolExamItemSubject, isSchoolItemFullScore } from '../../examSync'
import StepFlowWorkspace from './StepFlowWorkspace.vue'
import type { StepDefinition, StepFlowContext } from './stepFlow'
import {
  displayKnowledgeName,
  fmtExamMonth,
  type ItemStepId,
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
  examContext: StepFlowContext | null
  confirmedItems: SchoolExamItem[]
  unconfirmedDrafts: SchoolExamItem[]
  subjectKnowledgeOptions: Array<{ code: string; label: string }>
  itemStep: ItemStepId
}>()

const emit = defineEmits<{
  (e: 'update:itemStep', step: ItemStepId): void
  (e: 'reload-detail', examId: string): void
  (e: 'select-exam', examId: string): void
  (e: 'switch-tab', tab: 'scores' | 'papers' | 'items' | 'analysis', step?: string): void
}>()

const exams = computed(() => props.exams)
const selectedExamId = computed(() => props.selectedExamId)
function selectExam(examId: string) { emit('select-exam', examId) }
const selectedDetail = computed(() => props.selectedDetail)
const examContext = computed(() => props.examContext)
const confirmedItems = computed(() => props.confirmedItems)
const unconfirmedDrafts = computed(() => props.unconfirmedDrafts)
const stageSubjectFilter = computed(() => props.subject)
const itemStep = computed({
  get: () => props.itemStep,
  set: (v: ItemStepId) => emit('update:itemStep', v),
})

const itemLabel = ref('')
const itemKnowledgeId = ref('')
const itemEarned = ref<number | ''>('')
const itemMax = ref<number | ''>('')
const itemErrorCategory = ref<SchoolErrorCategory | ''>('')
const itemErrorNote = ref('')
const savingItem = ref(false)


const isNewItemLost = computed(
  () => itemEarned.value !== '' && itemMax.value !== '' && !isSchoolItemFullScore(Number(itemEarned.value), Number(itemMax.value)),
)

const itemSteps = computed<StepDefinition[]>(() => {
  const hasExam = props.selectedDetail !== null
  return [
    {
      id: 'list',
      title: '1. 已核对逐题明细与复盘',
      subtitle: `已核对 ${props.confirmedItems.length} 题`,
      badge: `${props.confirmedItems.length} 条`,
      done: props.confirmedItems.length > 0,
      prereqMet: hasExam,
      lockReason: '请先在「第一阶段 · 总分台账与建档」选定或新建一场学校考试。',
    },
    {
      id: 'add',
      title: '2. 人工补录已核对小题',
      subtitle: '对照纸质卷手工补充',
      done: props.confirmedItems.length > 0,
      prereqMet: hasExam,
      lockReason: '请先在「第一阶段 · 总分台账与建档」选定或新建一场学校考试。',
    },
  ]
})

async function loadDetail(examId: string) {
  emit('reload-detail', examId)
}

async function addItem() {
  if (!selectedDetail.value) return
  let label = itemLabel.value.trim()
  const kid = resolveKnowledgeCodeInput(itemKnowledgeId.value, props.subject)
  if (label === '' || kid === '' || itemEarned.value === '' || itemMax.value === '') {
    props.notify('请完整填写题号、所属知识点、小题得分与满分。', 'caution')
    return
  }
  if (
    selectedDetail.value.subject === 'all' &&
    inferSchoolExamItemSubject({ question_label: label, knowledge_id: '' }) === null
  ) {
    const subjPrefix = props.subject === 'ethics' ? '道德与法治' : SCHOOL_SUBJECT_LABELS[props.subject]
    label = `${subjPrefix}·${label}`
  }
  const earnedNum = Number(itemEarned.value)
  const maxNum = Number(itemMax.value)
  const lost = earnedNum < maxNum
  savingItem.value = true
  try {
    await props.client.addSchoolExamItems(selectedDetail.value.id, [
      {
        question_label: label,
        knowledge_id: kid,
        earned_points: earnedNum,
        max_points: maxNum,
        scoring_origin: 'manual_entry',
        error_category: lost && itemErrorCategory.value ? itemErrorCategory.value : null,
        error_note: lost && itemErrorNote.value.trim() ? itemErrorNote.value.trim() : null,
      },
    ])
    props.notify('已录入并确认校考小题得分。', 'success')
    itemLabel.value = ''
    itemEarned.value = ''
    itemErrorCategory.value = ''
    itemErrorNote.value = ''
    await loadDetail(selectedDetail.value.id)
    itemStep.value = 'list'
  } catch (e) {
    props.notify(describeError(e), 'error')
  } finally {
    savingItem.value = false
  }
}


</script>

<template>
    <div
      id="exam-panel-items"
      role="tabpanel"
      aria-labelledby="exam-tab-items"
    >
      <StepFlowWorkspace
        :model-value="itemStep"
        :steps="itemSteps"
        :context="examContext"
        steps-aria-label="逐题明细与补录步骤"
        @update:model-value="id => (itemStep = id as ItemStepId)"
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

        <template #locked="{ step }">
          <section class="card" aria-label="逐题得分与考点明细">
            <div class="card-head">
              <h3>已核对明细与补录</h3>
              <span class="chip wait">前置未就绪</span>
            </div>
            <p class="muted">{{ step.lockReason || '当前尚未选定学校考试，请先在「总分台账与建档」选定或新建场次。' }}</p>
            <div class="card-footer-flow">
              <button type="button" class="primary small" @click="emit('switch-tab', 'scores')">
                ← 前往第一阶段选定校考
              </button>
            </div>
          </section>
        </template>

        <template #step-list>
          <section v-if="selectedDetail" class="card" aria-label="逐题得分与考点明细">
            <div class="card-head">
              <div>
                <h3>已核对逐题得分与考点明细（{{ confirmedItems.length }}）</h3>
                <p class="card-sub">
                  {{
                    stageSubjectFilter === 'ethics'
                      ? '道法暂未建立公共课标知识图谱，可按自定义主题标注错因与复盘备注'
                      : '已完成人工确认的逐题明细已纳入学科能力证据与错误分析'
                  }}
                </p>
              </div>
              <div class="card-head-tools">
                <button
                  v-if="unconfirmedDrafts.length > 0"
                  type="button"
                  class="ghost small"
                  @click="emit('switch-tab', 'papers', 'drafts')"
                >
                  待核对明细 ({{ unconfirmedDrafts.length }}) →
                </button>
                <span class="chip">{{ stageSubjectFilter === 'ethics' ? '道法 · 校考复盘档案' : '细粒度证据' }}</span>
              </div>
            </div>
            <p v-if="confirmedItems.length === 0" class="muted">
              {{
                unconfirmedDrafts.length > 0
                  ? '当前题目均在「原卷与明细核对」等待人工确认；确认后将在此显示并生成分析结果。'
                  : '还没有录入已确认的逐题得分明细，可点击下方「第 2 步 · 人工补录小题」手工补充。'
              }}
            </p>
            <ul v-else class="attachment-list" tabindex="0" aria-label="已确认逐题得分明细列表">
              <li v-for="it in confirmedItems" :key="it.id" class="attachment-row">
                <div class="attachment-main">
                  <b>{{ formatQuestionLabelHeading(it.question_label) }}</b>
                  <span>{{ displayKnowledgeName(it) }}</span>
                  <span><b>{{ fmtPoints(it.earned_points) }} / {{ fmtPoints(it.max_points) }}</b></span>
                  <span v-if="it.earned_points < it.max_points" class="chip bad">
                    失 -{{ fmtPoints(it.max_points - it.earned_points) }} 分
                  </span>
                  <span
                    v-if="it.earned_points < it.max_points"
                    :class="['chip', it.error_category ? 'mid' : 'wait']"
                  >
                    {{ getSchoolErrorCategoryLabel(it.error_category) }}
                  </span>
                  <span
                    v-if="it.earned_points < it.max_points"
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
                  <span class="chip good">已确认</span>
                </div>
              </li>
            </ul>

            <div class="card-footer-flow">
              <button type="button" class="ghost small" @click="itemStep = 'add'">
                ＋ 第 2 步：人工补录已核对小题
              </button>
              <button type="button" class="primary small" @click="emit('switch-tab', 'analysis')">
                前往第四阶段 · 错误分析与复盘 →
              </button>
            </div>
          </section>
        </template>

        <template #step-add>
          <section v-if="selectedDetail" class="card" aria-label="人工补录已核对小题">
            <div class="card-head">
              <div>
                <h3>人工补录已核对小题</h3>
                <p class="card-sub">对照纸质阅卷结果逐题补充；未拿满分可同步标注错因</p>
              </div>
              <button
                v-if="subject === 'ethics'"
                type="button"
                class="ghost small"
                @click="itemKnowledgeId = '道法综合主题'"
              >
                填入默认主题
              </button>
            </div>
            <div class="admin-grid">
              <label>
                题号（如 第1题）
                <input v-model="itemLabel" placeholder="第1题" />
              </label>
              <label>
                所属知识点
                <input
                  v-model="itemKnowledgeId"
                  :list="`school-exam-knowledge-list-${subject}`"
                  :placeholder="subject === 'ethics' ? '如：法治与责任（支持直接填主题）' : '请从下拉选取或输入知识点中文名'"
                />
              </label>
              <label>
                小题得分
                <input type="number" min="0" step="0.5" v-model.number="itemEarned" />
              </label>
              <label>
                小题满分
                <input type="number" min="0.5" max="100" step="0.5" v-model.number="itemMax" />
              </label>
              <p v-if="isNewItemLost" class="muted tiny" style="grid-column: 1 / -1; margin: 0;">
                本小题未拿满分，录入后将自动进入学生端「校考复盘」由学生本人归因与填写复盘。
              </p>
            </div>

            <div class="card-footer-flow">
              <button type="button" class="ghost small" @click="itemStep = 'list'">
                ← 返回第 1 步 · 已核对明细列表
              </button>
              <button type="button" class="primary" @click="addItem" :disabled="savingItem">
                {{ savingItem ? '录入中…' : '录入已核对小题' }}
              </button>
            </div>
          </section>
        </template>
      </StepFlowWorkspace>
    </div>

</template>
