<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  describeError,
  SCHOOL_SUBJECT_LABELS,
  type ApiClient,
  type SchoolExam,
  type SchoolExamDetail,
  type SchoolExamRanksPayload,
  type SchoolPaperAttachment,
  type SchoolSubject,
} from '../../api'
import { EXAM_NOTE, fmtBytes, fmtPoints, shortTime, todayBeijingMonth } from '../../copy'
import { getMediaTypeLabel } from '../../config/knowledge'
import HelpBubble from '../HelpBubble.vue'
import SchoolExamSyncCenter from './SchoolExamSyncCenter.vue'
import SchoolExamReportCenter from './SchoolExamReportCenter.vue'
import StepFlowWorkspace from './StepFlowWorkspace.vue'
import type { StepDefinition, StepFlowContext } from './stepFlow'
import {
  fmtExamMonth,
  MAX_PAPER_BYTES,
  pickPaperMime,
  type Notify,
  type ScoreStepId,
} from './schoolExamCardHelpers'

const props = defineProps<{
  client: ApiClient
  subject: SchoolSubject
  notify: Notify
  exams: SchoolExam[] | null
  selectedExamId: string | null
  selectedDetail: SchoolExamDetail | null
  selectedRanks: SchoolExamRanksPayload | null
  examPaperAttachments: SchoolPaperAttachment[]
  loadingDetail: boolean
  examContext: StepFlowContext | null
  scoreSummary: ReturnType<typeof import('../../examSync').summarizeSchoolExamItemScores>
  currentSubjectPaperTotals?: { earned_points: number; max_points: number; confirmed_by_user: boolean }
  scoreStep: ScoreStepId
  initialReportId?: string | null
  initialPairKey?: string | null
  reloadDetailFn?: (examId: string) => Promise<void>
  refreshExamsFn?: (preferId?: string, advanceToUpload?: boolean) => Promise<void>
}>()

const emit = defineEmits<{
  (e: 'update:scoreStep', step: ScoreStepId): void
  (e: 'refresh-exams', preferId?: string, advanceToUpload?: boolean): void
  (e: 'select-exam', examId: string): void
  (e: 'reload-detail', examId: string): void
  (e: 'enter-papers-stage'): void
  (e: 'open-exam-from-sync', examId: string, tab: 'scores' | 'papers' | 'items' | 'analysis'): void
  (e: 'sync-papers-imported', examId: string): void
}>()

const exams = computed(() => props.exams)
const selectedExamId = computed({
  get: () => props.selectedExamId,
  set: (v: string | null) => {
    if (v) emit('select-exam', v)
  },
})
const selectedDetail = computed(() => props.selectedDetail)
const examPaperAttachments = computed(() => props.examPaperAttachments)
const examContext = computed(() => props.examContext)
const scoreStep = computed({
  get: () => props.scoreStep,
  set: (v: ScoreStepId) => emit('update:scoreStep', v),
})

const confirmDeleteExamId = ref<string | null>(null)
const deletingExamId = ref<string | null>(null)
const syncCenterStep = ref<1 | 2 | 3 | 4>(1)
const scorePickMode = ref<'list' | 'create'>('list')

const examTitle = ref('')
const examDate = ref(todayBeijingMonth())
const savingExam = ref(false)

const paperFile = ref<File | null>(null)
const paperInputRef = ref<HTMLInputElement | null>(null)
const uploadingPaper = ref(false)
const uploadError = ref('')

const scoreSteps = computed<StepDefinition[]>(() => {
  const hasExam = props.selectedDetail !== null
  const examPaperCount = props.selectedDetail?.attachments.filter(a => a.category !== 'answer_sheet').length ?? 0
  return [
    {
      id: 'pick',
      title: '1. 选定或新建校考档案',
      subtitle: props.selectedDetail ? '已选定档案' : '先从台账选定或建新档',
      badge: `${props.exams?.length ?? 0} 场`,
      done: hasExam,
      prereqMet: true,
    },
    {
      id: 'upload',
      title: '2. 上传原卷',
      subtitle: examPaperCount > 0 ? `已归档 ${examPaperCount} 份` : '存放于原卷私有目录',
      badge: `${examPaperCount} 份`,
      done: examPaperCount > 0,
      prereqMet: hasExam,
      lockReason: '请先在第 1 步选定或新建一场学校考试档案。',
    },
    {
      id: 'sync',
      title: '3. 全科校考同步',
      subtitle: '同步全科成绩与答题卡至答题卡私有目录',
      done: false,
      prereqMet: true,
    },
    {
      id: 'reports',
      title: '4. 校考分析报告核对',
      subtitle: '发现、关联并确认分析报告册',
      done: false,
      prereqMet: true,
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

async function refreshExams(preferId?: string, advanceToUpload = false) {
  if (props.refreshExamsFn) {
    await props.refreshExamsFn(preferId, advanceToUpload)
  } else {
    emit('refresh-exams', preferId, advanceToUpload)
  }
}

watch(
  () => props.exams,
  list => {
    if (list && list.length === 0) {
      scorePickMode.value = 'create'
    }
  },
  { immediate: true },
)

function selectExam(examId: string) {
  emit('select-exam', examId)
}

function enterPapersStage() {
  emit('enter-papers-stage')
}

function openExamFromSync(examId: string, tab: 'scores' | 'papers' | 'items' | 'analysis') {
  emit('open-exam-from-sync', examId, tab)
}

function handleSyncPapersImported(examId: string) {
  emit('sync-papers-imported', examId)
}

function selectExamAndAdvance(examId: string) {
  emit('select-exam', examId)
  emit('update:scoreStep', 'upload')
}

async function deleteExam(examId: string) {
  deletingExamId.value = examId
  try {
    const result = await props.client.deleteSchoolExam(examId)
    confirmDeleteExamId.value = null
    if (selectedExamId.value === examId) selectedExamId.value = null
    await refreshExams()
    props.notify(
      `已删除该场校考（逐题 ${result.items_deleted}、附件 ${result.attachments_deleted}、排名 ${result.rank_snapshots_deleted}）。`,
      'success',
    )
  } catch (error) {
    props.notify(describeError(error), 'error')
  } finally {
    deletingExamId.value = null
  }
}

async function saveExam() {
  const title = examTitle.value.trim()
  if (title === '') {
    props.notify('请填写考试名称。', 'caution')
    return
  }
  savingExam.value = true
  try {
    const created = await props.client.addSchoolExam({
      subject: 'all',
      title,
      examDate: examDate.value,
      earnedPoints: 100,
      maxPoints: 100,
      confirmedByUser: false,
    })
    props.notify(
      `全科学校考试档案已创建（已建立私有学校考试档案目录）。${EXAM_NOTE}`,
      'success'
    )
    examTitle.value = ''
    await refreshExams(created.id)
    scorePickMode.value = 'list'
    scoreStep.value = 'upload'
  } catch (e) {
    props.notify(describeError(e), 'error')
  } finally {
    savingExam.value = false
  }
}

function onPaperFileChange(event: Event) {
  const target = event.target as HTMLInputElement
  paperFile.value = target.files?.[0] ?? null
  if (paperFile.value) {
    uploadError.value = ''
  }
}

function onPaperInputClick() {
  if (typeof paperInputRef.value?.showPicker === 'function') {
    try {
      paperInputRef.value.showPicker()
    } catch {
      return
    }
  }
}

function clearPaperFile() {
  paperFile.value = null
  if (paperInputRef.value) paperInputRef.value.value = ''
  uploadError.value = ''
}

async function uploadPaper() {
  if (!selectedDetail.value) return
  if (!paperFile.value) {
    uploadError.value = '请先选择原卷文件。'
    return
  }
  const mime = pickPaperMime(paperFile.value)
  if (mime === null) {
    uploadError.value = '仅支持 PDF / DOCX / PNG / JPG 文件。'
    return
  }
  if (paperFile.value.size > MAX_PAPER_BYTES) {
    uploadError.value = '原卷附件超过 35 MiB 上限。'
    return
  }
  if (paperFile.value.size === 0) {
    uploadError.value = '附件内容为空，无法上传。'
    return
  }
  uploadingPaper.value = true
  uploadError.value = ''
  try {
    const named = new File([paperFile.value], paperFile.value.name, { type: mime })
    const saved = await props.client.uploadSchoolPaper(selectedDetail.value.id, named)
    clearPaperFile()
    props.notify(`原卷「${saved.filename}」已存入原卷私有目录。`, 'success')
    await loadDetail(selectedDetail.value.id)
  } catch (e) {
    uploadError.value = describeError(e)
  } finally {
    uploadingPaper.value = false
  }
}


function resetLocalState() {
  confirmDeleteExamId.value = null
  paperFile.value = null
  uploadError.value = ''
  scorePickMode.value = 'list'
}

defineExpose({ resetLocalState })
</script>

<template>
    <div
      id="exam-panel-scores"
      role="tabpanel"
      aria-labelledby="exam-tab-scores"
    >
      <StepFlowWorkspace
        :model-value="scoreStep"
        :steps="scoreSteps"
        :context="examContext"
        steps-aria-label="校考建档与同步步骤"
        @update:model-value="id => (scoreStep = id as ScoreStepId)"
      >
        <template #step-pick>
          <section
            class="card"
            :aria-label="scorePickMode === 'create' ? '新建学校考试档案' : '已录校考台账'"
          >
            <div class="card-head">
              <div>
                <h3>
                  {{
                    scorePickMode === 'create'
                      ? '新建 / 暂存校考档案 · 全科'
                      : `已录校考台账 · ${SCHOOL_SUBJECT_LABELS[subject]}（含全科档案）`
                  }}
                </h3>
                <p class="card-sub">
                  {{
                    scorePickMode === 'create'
                      ? '新建档案不分科目、面向全科，并自动建立私有学校考试档案目录'
                      : '先选定一场学校考试或新建档案，再进入第 2 步上传原卷'
                  }}
                </p>
              </div>
              <div class="card-head-tools">
                <div class="mode-switch" role="group" aria-label="台账与建档切换">
                  <button
                    type="button"
                    :class="['mode-switch-btn', scorePickMode === 'list' ? 'active' : '']"
                    @click="scorePickMode = 'list'"
                  >
                    已录校考台账 ({{ exams?.length ?? 0 }})
                  </button>
                  <button
                    type="button"
                    :class="['mode-switch-btn', scorePickMode === 'create' ? 'active' : '']"
                    @click="scorePickMode = 'create'"
                  >
                    ＋ 新建 / 暂存档案
                  </button>
                </div>
                <HelpBubble v-if="scorePickMode === 'create'" compact title="校考建档口径" label="建档说明">
                  <p>{{ EXAM_NOTE }} 新建档案不分科目面向全科，自动建立专属私有学校考试档案目录。</p>
                </HelpBubble>
              </div>
            </div>

            <template v-if="scorePickMode === 'list'">
              <p v-if="exams === null" class="muted">已录入考试加载中…</p>
              <div v-else-if="exams.length === 0" class="muted">
                <p>当前还没有录入过学校考试记录，点击右上角「＋ 新建 / 暂存档案」登记首场校考。</p>
                <button type="button" class="primary small" @click="scorePickMode = 'create'">
                  ＋ 新建首场校考档案
                </button>
              </div>
              <template v-else>
                <ul class="exam-list" tabindex="0" aria-label="已录校考场次列表">
                  <li
                    v-for="exam in exams"
                    :key="exam.id"
                    :class="['exam-item', exam.id === selectedExamId ? 'selected' : '']"
                  >
                    <button
                      type="button"
                      class="source-pick exam-pick"
                      :aria-pressed="exam.id === selectedExamId"
                      @click="selectExam(exam.id)"
                    >
                      <span class="exam-title">
                        {{ exam.title }}
                        <span v-if="exam.subject === 'all'" class="chip subtle" style="margin-left: 6px;">全科</span>
                      </span>
                      <span class="muted tiny">
                        {{ fmtExamMonth(exam.exam_date) }} · <b>{{ fmtPoints(exam.earned_points) }} / {{ fmtPoints(exam.max_points) }}</b>
                      </span>
                    </button>
                    <span :class="['chip', exam.confirmed_by_user ? 'good' : 'wait']">
                      {{ exam.confirmed_by_user ? '已核对' : '未核对' }}
                    </span>
                    <button
                      type="button"
                      class="ghost small"
                      @click="selectExamAndAdvance(exam.id)"
                    >
                      提交考试信息
                    </button>
                    <div class="exam-delete">
                      <template v-if="confirmDeleteExamId === exam.id">
                        <span class="muted tiny">删除本场？</span>
                        <button
                          type="button"
                          class="ghost small"
                          :disabled="deletingExamId === exam.id"
                          :aria-label="`确认删除 ${exam.title}`"
                          @click.stop="deleteExam(exam.id)"
                        >
                          {{ deletingExamId === exam.id ? '删除中…' : '确认删除' }}
                        </button>
                        <button type="button" class="ghost small" @click.stop="confirmDeleteExamId = null">取消</button>
                      </template>
                      <button
                        v-else
                        type="button"
                        class="ghost small"
                        :aria-label="`删除 ${exam.title}`"
                        title="删除本场校考，同时删除逐题得分、原卷附件与排名快照，不可撤销"
                        @click.stop="confirmDeleteExamId = exam.id"
                      >
                        删除
                      </button>
                    </div>
                  </li>
                </ul>

                <div v-if="selectedDetail" class="card-footer-flow">
                  <span class="muted tiny">已选中「{{ selectedDetail.title }}」</span>
                  <button type="button" class="primary small" @click="scoreStep = 'upload'">
                    下一步：2. 上传原卷 →
                  </button>
                </div>
              </template>
            </template>

            <template v-else>
              <div class="exam-create-grid">
                <label class="wide">
                  考试名称
                  <input v-model="examTitle" placeholder="如：九年级十月统一练习" />
                </label>
                <label>
                  考试日期
                  <input type="month" v-model="examDate" />
                </label>
              </div>
              <div class="card-footer-flow">
                <button
                  v-if="exams && exams.length > 0"
                  type="button"
                  class="ghost small"
                  @click="scorePickMode = 'list'"
                >
                  ← 返回已录校考台账
                </button>
                <span v-else />
                <button type="button" class="primary" @click="saveExam" :disabled="savingExam">
                  {{ savingExam ? '保存中…' : '提交考试信息并建档' }}
                </button>
              </div>
            </template>
          </section>
        </template>

        <template #step-upload>
          <section v-if="selectedDetail" class="card" aria-label="上传原卷">
            <div class="card-head">
              <div>
                <h3>上传原卷</h3>
                <p class="card-sub">支持 PDF / DOCX / PNG / JPG 格式（单份不超过 35 MiB），保存至原卷私有目录</p>
              </div>
              <HelpBubble compact title="原卷加密与隐私隔离" label="隔离说明">
                <p>私人校卷原卷保存在对应档案的原卷私有目录中，不提供公开下载入口，绝不进入公共题库。</p>
              </HelpBubble>
            </div>
            <label for="school-paper-input">
              选择原卷文件（不超过 35 MiB）
            </label>
            <input
              id="school-paper-input"
              ref="paperInputRef"
              type="file"
              accept=".pdf,.docx,.png,.jpg,.jpeg,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,image/png,image/jpeg"
              @change="onPaperFileChange"
              @click="onPaperInputClick"
            />
            <div style="margin-top: 10px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
              <button
                type="button"
                class="primary"
                @click="uploadPaper"
                :disabled="uploadingPaper || !paperFile"
              >
                {{ uploadingPaper ? '上传中…' : '上传原卷' }}
              </button>
              <span v-if="paperFile" class="chip good">
                已选文件：<b>{{ paperFile.name }}</b>（{{ fmtBytes(paperFile.size) }}）
              </span>
              <button
                v-if="paperFile && !uploadingPaper"
                type="button"
                class="ghost small"
                @click="clearPaperFile"
              >
                清空
              </button>
            </div>
            <p v-if="uploadError" class="form-error">{{ uploadError }}</p>

            <div class="exam-detail" style="margin-top: 14px; padding-top: 12px; border-top: 1px dashed var(--line);" aria-label="已归档原卷列表">
              <div class="card-head">
                <span class="field-label" style="margin: 0;">已归档原卷（{{ examPaperAttachments.length }}）</span>
                <span class="chip good">原件校验已隔离</span>
              </div>
              <p v-if="examPaperAttachments.length === 0" class="muted tiny" style="margin-top: 6px;">
                还没有上传原卷。
              </p>
              <ul v-else class="attachment-list" tabindex="0" aria-label="已归档原卷列表">
                <li v-for="att in examPaperAttachments" :key="att.id" class="attachment-row">
                  <div class="attachment-main">
                    <b>{{ att.filename }}</b>
                    <span class="chip good">已存原卷</span>
                    <span class="muted tiny">
                      {{ fmtBytes(att.byte_size) }} · {{ getMediaTypeLabel(att.media_type) }}
                    </span>
                  </div>
                  <div class="attachment-meta" :title="`校验摘要：${att.sha256}`">
                    已完成完整性校验 · 归档于 {{ shortTime(att.created_at) }}
                  </div>
                </li>
              </ul>
            </div>

            <div class="card-footer-flow">
              <button type="button" class="ghost small" @click="scoreStep = 'pick'">
                ← 上一步：选定或新建校考档案
              </button>
              <button type="button" class="primary small" @click="scoreStep = 'sync'">
                下一步：3. 全科校考同步 →
              </button>
            </div>
          </section>
        </template>

        <template #step-sync>
          <section class="card" aria-label="全科校考同步">
            <div class="card-head">
              <div>
                <h3>全科校考同步</h3>
                <p class="card-sub">从平台或本地收件箱同步全科成绩与明细，答题卡自动存放于答题卡私有目录</p>
              </div>
            </div>
            <SchoolExamSyncCenter
              :client="client"
              :subject="subject"
              :notify="notify"
              :selected-exam-id="selectedExamId"
              @open-exam="openExamFromSync"
              @papers-imported="handleSyncPapersImported"
              @step-change="syncCenterStep = $event"
            />
            <div class="card-footer-flow" style="margin-top: 12px;">
              <button type="button" class="ghost small" @click="scoreStep = 'upload'">
                ← 上一步：上传原卷
              </button>
              <button v-if="syncCenterStep === 4" type="button" class="primary small" @click="enterPapersStage">
                下一步：进入第二阶段 · 明细提取与核对 →
              </button>
            </div>
          </section>
        </template>

        <template #step-reports>
          <SchoolExamReportCenter
            :client="client"
            :subject="subject"
            :notify="notify"
            :initial-report-id="initialReportId"
            @open-scores="scoreStep = 'pick'"
            @open-papers-drafts="
              targetId => {
                if (targetId) selectedExamId = targetId
                enterPapersStage()
              }
            "
          />
        </template>
      </StepFlowWorkspace>
    </div>

</template>
