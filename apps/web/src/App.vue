<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { createClient, SCHOOL_SUBJECTS, SCHOOL_SUBJECT_LABELS, type LearningSubject, type LearningContext } from './api'
import { clearDevAuthArtifacts, markDevLoggedIn, markDevLoggedOut, resolveDevAutoToken } from './devAuth'
import { VIEWS, type ViewId } from './copy'
import Notice, { type NoticeData, type NoticeTone } from './components/Notice.vue'
import Gate from './components/Gate.vue'
import LearningHomeView from './views/LearningHomeView.vue'
import PracticeView from './views/PracticeView.vue'
import GrowthView, { type GrowthTabId } from './views/GrowthView.vue'
import KnowledgeGraphView from './views/KnowledgeGraphView.vue'
import WrongReviewView from './views/WrongReviewView.vue'
import SpecialTrainingPanel from './components/SpecialTrainingPanel.vue'
import TextbookIndexPanel from './components/TextbookIndexPanel.vue'

/** 本机记住的学生端令牌（P0-1 双凭据隔离）：仅当用户在令牌门显式勾选「在本机记住令牌」才写入。
 *  与管理端凭据（shutong.admin_token）彻底脱钩，防止凭据交叉复用。默认行为不变：仅页面内存。 */
const TOKEN_STORE_KEY = 'shutong.student_token'

const token = ref('')
const subject = ref<LearningSubject>('math')
const view = ref<ViewId>('home')
const workMode = ref<'special' | 'ordinary' | 'diagnostic'>('ordinary')
const reflectionTab = ref<'school' | 'practice'>('school')
const autoRestoreP2Id = ref<string | null>(null)
const growthTab = ref<GrowthTabId>('exam')
const openGoalForm = ref(false)
const p2SessionLocked = ref(false)
const focusKnowledgeCode = ref<string | null>(null)
const learningContext = ref<LearningContext | null>(null)
const notice = ref<NoticeData | null>(null)
const pendingReflectionCount = ref(0)

const client = computed(() => (token.value === '' ? null : createClient(token.value, 'student')))

async function refreshPendingReflections() {
  if (!client.value) {
    pendingReflectionCount.value = 0
    return
  }
  try {
    const res = await client.value.schoolExamReflections()
    pendingReflectionCount.value = res.total_pending
  } catch {
    // 忽略后台计数刷新失败，不阻断主界面
  }
}

function notify(text: string, tone: NoticeTone = 'info') {
  notice.value = { text, tone }
}

function clearNotice() {
  notice.value = null
}

function navigateLearning(nextView: ViewId, context: LearningContext) {
  if (p2SessionLocked.value && context.subject !== subject.value) {
    notify('请先完成或暂停当前限时检验及自检。', 'error')
    return
  }
  subject.value = context.subject
  focusKnowledgeCode.value = context.knowledgeCode ?? null
  learningContext.value = context
  autoRestoreP2Id.value = null
  if (nextView === 'practice') {
    workMode.value = context.specialty ? 'special' : 'ordinary'
  }
  view.value = nextView
}

function handleGoView(
  nextView: ViewId,
  extra?: { workMode?: 'special' | 'ordinary' | 'diagnostic'; reflectionTab?: 'school' | 'practice'; growthTab?: GrowthTabId; openGoal?: boolean; autoRestoreP2Id?: string | null },
) {
  if (p2SessionLocked.value && nextView !== 'practice') {
    notify('请先完成或暂停当前限时检验，再切换页面。', 'error')
    return
  }
  if (extra?.workMode) workMode.value = extra.workMode
  if (extra?.reflectionTab) reflectionTab.value = extra.reflectionTab
  if (extra?.autoRestoreP2Id !== undefined) autoRestoreP2Id.value = extra.autoRestoreP2Id
  if (extra?.growthTab) growthTab.value = extra.growthTab
  openGoalForm.value = Boolean(extra?.openGoal)
  view.value = nextView
}

function handleBackHome() {
  if (p2SessionLocked.value) {
    notify('请先完成或暂停当前限时检验，再返回学习首页。', 'error')
    return
  }
  view.value = 'home'
}

function switchTopTab(tabId: ViewId) {
  if (p2SessionLocked.value && tabId !== 'practice') {
    notify('请先完成或暂停当前限时检验及自检，再切换页面。', 'error')
    return
  }
  focusKnowledgeCode.value = null
  learningContext.value = null
  autoRestoreP2Id.value = null
  openGoalForm.value = false
  if (tabId === 'reflection') reflectionTab.value = 'school'
  view.value = tabId
}

function switchSubject(id: LearningSubject) {
  if (id === subject.value) return
  if (p2SessionLocked.value) {
    notify('请先完成或暂停当前限时检验及自检，再切换学科。', 'error')
    return
  }
  subject.value = id
  focusKnowledgeCode.value = null
  learningContext.value = null
  autoRestoreP2Id.value = null
  notify(`已切换到${SCHOOL_SUBJECT_LABELS[id]}。`)
}

function goPracticeWithFocus(code: string) {
  const previous = learningContext.value
  learningContext.value = previous?.subject === subject.value
    ? {...previous, knowledgeCode: code, sourceItemIds: previous.knowledgeCode === code ? previous.sourceItemIds : []}
    : null
  focusKnowledgeCode.value = code
  workMode.value = 'ordinary'
  view.value = 'practice'
}

onMounted(() => {
  // 清理废弃的旧版全局凭据键，避免历史管理员凭据残留
  try {
    localStorage.removeItem('shutong.token')
  } catch {
    // 忽略异常
  }
  const saved = localStorage.getItem(TOKEN_STORE_KEY)
  if (saved) {
    createClient(saved, 'student')
      .verify()
      .then(() => {
        if (token.value !== '') return
        notify('已用本机记住的令牌自动进入。', 'success')
        token.value = saved
        void refreshPendingReflections()
      })
      .catch(() => {
        // 令牌已失效（如服务端轮换）：如实清除，不留在本机。
        localStorage.removeItem(TOKEN_STORE_KEY)
      })
    return
  }
  if (import.meta.env.DEV) {
    const devToken = resolveDevAutoToken('student', import.meta.env.VITE_DEV_STUDENT_TOKEN)
    if (!devToken) return
    createClient(devToken, 'student')
      .verify()
      .then(() => {
        if (token.value !== '') return
        notify('已使用开发环境配置令牌自动进入。', 'success')
        token.value = devToken
        void refreshPendingReflections()
      })
      .catch(() => {
        clearDevAuthArtifacts('student')
      })
  }
})

async function enter(nextToken: string, remember: boolean) {
  const candidate = createClient(nextToken, 'student')
  await candidate.verify() // throws on invalid token; nothing is kept on failure
  if (remember) localStorage.setItem(TOKEN_STORE_KEY, nextToken)
  else localStorage.removeItem(TOKEN_STORE_KEY)
  token.value = nextToken
  if (import.meta.env.DEV) {
    markDevLoggedIn('student', nextToken)
  }
  void refreshPendingReflections()
  notify('已进入私有学习空间。', 'success')
}

function signOut() {
  try {
    localStorage.removeItem('shutong.token')
    localStorage.removeItem(TOKEN_STORE_KEY) // 退出 = 完整登出：本机记住的令牌一并清除
  } catch {
    // 忽略异常
  }
  if (import.meta.env.DEV) {
    markDevLoggedOut('student')
  }
  token.value = ''
  learningContext.value = null
  focusKnowledgeCode.value = null
  notice.value = null
}
</script>

<template>
  <div class="page">
    <header v-if="client" class="masthead">
      <div class="masthead-row">
        <div class="wordmark-block">
          <img
            class="brand-icon"
            src="/icons/apple-touch-icon.png"
            alt=""
            aria-hidden="true"
            width="44"
            height="44"
          />
          <div>
            <span class="wordmark">书童</span>
            <span class="tagline">目标驱动的中考练习 · 私人学习空间</span>
          </div>
        </div>
        <div class="masthead-side">
          <span class="pill">本地 · 私有</span>
          <button type="button" class="ghost small" @click="signOut">
            退出
          </button>
        </div>
      </div>
      <nav class="views" aria-label="主要视图">
        <button
          v-for="entry in VIEWS"
          :key="entry.id"
          type="button"
          :class="(view === entry.id || (entry.id === 'home' && (view === 'practice' || view === 'knowledge'))) ? 'view-tab selected' : 'view-tab'"
          @click="switchTopTab(entry.id)"
        >
          <b>
            {{ entry.label }}
            <span v-if="entry.id === 'reflection' && pendingReflectionCount > 0" class="nav-count-badge">
              {{ pendingReflectionCount }}
            </span>
          </b>
          <small>{{ entry.hint }}</small>
        </button>
        <div v-if="view !== 'home'" class="subject-row" role="group" aria-label="科目">
          <button
            v-for="id in SCHOOL_SUBJECTS"
            :key="id"
            type="button"
            :class="subject === id ? 'subject-chip selected' : 'subject-chip'"
            @click="switchSubject(id)"
          >
            {{ SCHOOL_SUBJECT_LABELS[id] }}
          </button>
        </div>
      </nav>
    </header>

    <main v-if="client" class="view">
      <LearningHomeView
        v-if="view === 'home'"
        :client="client"
        :subject="subject"
        :notify="notify"
        @select-subject="switchSubject"
        @go-view="handleGoView"
        @navigate="navigateLearning"
      />
      <SpecialTrainingPanel
        v-else-if="view === 'practice' && (subject === 'ethics' || workMode === 'special')"
        :client="client"
        :subject="subject === 'ethics' ? 'ethics' : 'math'"
        :learning-context="learningContext"
        :auto-restore-session-id="autoRestoreP2Id"
        embedded-in-workspace
        @back-home="handleBackHome"
        @session-lock-change="p2SessionLocked = $event"
      />
      <PracticeView
        v-else-if="view === 'practice' && subject !== 'ethics'"
        :client="client"
        :subject="subject"
        :notify="notify"
        :focus-knowledge-code="focusKnowledgeCode"
        :learning-context="learningContext"
        :initial-mode="workMode === 'special' ? 'ordinary' : workMode"
        @clearFocus="focusKnowledgeCode = null"
        @goView="(v, extra) => handleGoView(v, extra)"
      />
      <GrowthView
        v-else-if="view === 'growth'"
        :client="client"
        :subject="subject"
        :notify="notify"
        :initial-tab="growthTab"
        :initial-open-goal="openGoalForm"
        @goPracticeFocus="goPracticeWithFocus"
        @navigate="navigateLearning"
        :learning-context="learningContext"
        @selectSubject="switchSubject"
        @goView="view = $event"
      />
      <div v-else-if="view === 'knowledge' && subject !== 'ethics'" class="view-stack">
        <button type="button" class="back-link-btn" @click="view = 'home'">‹ 返回学习</button>
        <KnowledgeGraphView
          :focus-knowledge-code="focusKnowledgeCode"
          :client="client"
          :subject="subject"
          :notify="notify"
          @goPracticeFocus="goPracticeWithFocus"
        />
      </div>
      <WrongReviewView
        v-else-if="view === 'reflection'"
        :client="client"
        :subject="subject"
        :initial-tab="reflectionTab"
        :notify="notify"
        :learning-context="learningContext"
        @goGrowth="navigateLearning('growth', $event)"
        @goPractice="navigateLearning('practice', $event)"
        @goPracticeFocus="goPracticeWithFocus"
        @pendingCount="pendingReflectionCount = $event"
      />
      <div v-else class="view-stack">
        <button type="button" class="back-link-btn" @click="view = 'home'">‹ 返回学习</button>
        <TextbookIndexPanel :client="client" />
      </div>
    </main>

    <Gate v-else :on-enter="enter" role="student" />

    <footer>书童 · 依据教育部 2022 年版课程标准与北京市中考真题构建 · 不作中考分数预测</footer>
    <Notice :notice="notice" @close="clearNotice" />
  </div>
</template>
