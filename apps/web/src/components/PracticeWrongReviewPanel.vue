<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  describeError,
  SUBJECT_LABELS,
  type ApiClient,
  type Subject,
  type WrongQuestionSummary,
} from '../api'
import { fmtPoints, resolveAnswerContent } from '../copy'
import { RichText } from '../rich'
import TutorDrawer from './TutorDrawer.vue'
import type { NoticeTone } from './Notice.vue'

const props = defineProps<{
  client: ApiClient
  subject: Subject
  notify: (text: string, tone?: NoticeTone) => void
}>()

const emit = defineEmits<{
  (e: 'goPracticeFocus', code: string): void
  (e: 'goPractice'): void
}>()

const loading = ref(false)
const recentWrong = ref<WrongQuestionSummary[]>([])
const wrongFilter = ref<'all' | 'active'>('all')
const activeTutorItem = ref<WrongQuestionSummary | null>(null)
let loadSeq = 0

const activeTutorCount = computed(() => recentWrong.value.filter(w => Boolean(w.tutor_session_id)).length)
const filteredRecentWrong = computed(() =>
  wrongFilter.value === 'active'
    ? recentWrong.value.filter(w => Boolean(w.tutor_session_id))
    : recentWrong.value,
)

async function loadWrong() {
  const seq = ++loadSeq
  loading.value = true
  activeTutorItem.value = null
  try {
    const rows = await props.client.wrongAttempts(props.subject, 20)
    if (seq !== loadSeq) return
    recentWrong.value = rows
    if (rows.length > 0) {
      activeTutorItem.value = rows.find(w => Boolean(w.tutor_session_id)) ?? rows[0] ?? null
    }
  } catch (e) {
    if (seq !== loadSeq) return
    props.notify(`加载日常练习错题失败：${describeError(e)}`, 'caution')
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

watch([() => props.client, () => props.subject], () => {
  void loadWrong()
}, { immediate: true })
</script>

<template>
  <section class="card" aria-label="近期错题与引导复习" :aria-busy="loading">
    <div class="card-head">
      <div>
        <h2>{{ SUBJECT_LABELS[subject] }} · 日常练习错题</h2>
        <p class="card-sub">集中回顾日常练习错题，与「我的书童」对话剖析卡点并查看改进建议。</p>
      </div>
      <div class="head-actions">
        <div v-if="recentWrong.length > 0" class="filter-pills" role="group" aria-label="筛选近期错题">
          <button
            type="button"
            :class="['chip-btn', wrongFilter === 'all' ? 'selected' : '']"
            @click="wrongFilter = 'all'"
          >
            全部 ({{ recentWrong.length }})
          </button>
          <button
            type="button"
            :class="['chip-btn', wrongFilter === 'active' ? 'selected' : '']"
            @click="wrongFilter = 'active'"
          >
            对话中 ({{ activeTutorCount }})
          </button>
        </div>
        <button type="button" class="ghost small" :disabled="loading" @click="loadWrong">
          {{ loading ? '刷新中…' : '刷新列表' }}
        </button>
      </div>
    </div>

    <p v-if="loading && recentWrong.length === 0" class="muted" style="margin-top: 12px;">
      正在加载日常练习错题…
    </p>

    <div v-else-if="recentWrong.length === 0" class="empty-celebrate" style="margin-top: 12px;">
      <b>当前学科暂无日常练习错题记录。</b>
      <p class="muted" style="margin: 6px 0 10px;">可以前往练习模块继续按薄弱点或未见题诊断练题。</p>
      <button type="button" class="primary small" @click="emit('goPractice')">
        去开始新练习
      </button>
    </div>

    <p v-else-if="filteredRecentWrong.length === 0" class="muted" style="margin-top: 12px;">
      暂无与「我的书童」开启对话的错题，可切回「全部」任选一题发起对话。
    </p>

    <div v-else class="wrong-review-layout wrong-review-layout--split wb-split-panel">
      <div class="wrong-list-col wb-scroll-col">
        <ul class="wrong-list">
          <li
            v-for="w in filteredRecentWrong"
            :key="w.attempt_id"
            :class="['wcard-2', activeTutorItem?.attempt_id === w.attempt_id ? 'active' : '']"
          >
            <div class="wcard-2-main">
              <div class="wcard-2-top">
                <div class="wrong-topic-chips">
                  <span v-for="t in w.knowledge_titles" :key="t" class="chip">{{ t }}</span>
                  <span v-if="w.adopted_solution" class="chip good">
                    已定建议：{{ w.adopted_solution.title }}
                  </span>
                </div>
                <span class="muted tiny">{{ fmtPoints(w.earned_points ?? 0) }} / {{ fmtPoints(w.max_points) }}</span>
              </div>
              <p class="wrong-stem"><RichText :text="w.stem" /></p>
              <div class="ans-inline-row">
                <span class="ans-pill-wrong">
                  ✗ 错答：<RichText :text="resolveAnswerContent(w.student_answer, w.options)" />
                </span>
                <span v-if="w.correct_answer" class="ans-pill-right">
                  ✓ 正解：<RichText :text="resolveAnswerContent(w.correct_answer, w.options)" />
                </span>
              </div>
            </div>

            <button
              type="button"
              :class="[
                'wcard-2-action',
                activeTutorItem?.attempt_id === w.attempt_id
                  ? 'current'
                  : w.tutor_session_id
                    ? 'in-progress'
                    : '',
              ]"
              @click="activeTutorItem = w"
            >
              <img
                class="wcard-action-icon"
                src="/icons/apple-touch-icon.png"
                alt=""
                aria-hidden="true"
                width="28"
                height="28"
              />
              <b>
                {{
                  activeTutorItem?.attempt_id === w.attempt_id
                    ? '对话中'
                    : w.tutor_session_id
                      ? '继续对话'
                      : '问我的书童'
                }}
              </b>
              <small>{{ w.tutor_session_id ? '查看历史对话' : '点击开始对话' }}</small>
            </button>
          </li>
        </ul>
      </div>

      <div class="tutor-col">
        <TutorDrawer
          v-if="activeTutorItem"
          :client="client"
          :wrong-item="activeTutorItem"
          @close="activeTutorItem = null"
        >
          <template #banner>
            <div
              v-if="activeTutorItem.adopted_solution"
              class="advice-inline-bar"
              aria-label="家长或老师选定的改进对策"
            >
              <div class="advice-inline-copy">
                <b>改进建议：{{ activeTutorItem.adopted_solution.title }}</b>
                <span v-if="activeTutorItem.adopted_solution.admin_note" class="advice-inline-note">
                  （{{ activeTutorItem.adopted_solution.admin_note }}）
                </span>
                <ul class="advice-inline-steps">
                  <li v-for="(step, idx) in activeTutorItem.adopted_solution.action_steps" :key="idx">
                    {{ step }}
                  </li>
                </ul>
              </div>
              <button
                v-if="activeTutorItem.knowledge_codes.length > 0"
                type="button"
                class="ghost small advice-practice-btn"
                @click="emit('goPracticeFocus', activeTutorItem.knowledge_codes[0])"
              >
                针对「{{ activeTutorItem.knowledge_titles[0] ?? '此考点' }}」练一轮 →
              </button>
            </div>
          </template>
        </TutorDrawer>

        <div v-else class="chat-window chat-window--empty" aria-label="我的书童对话窗">
          <div class="chat-header">
            <div class="chat-agent">
              <img
                class="ai-avatar-img"
                src="/icons/apple-touch-icon.png"
                alt="我的书童"
                width="36"
                height="36"
              />
              <div class="chat-agent-title">
                <strong>我的书童</strong>
                <span class="chat-sub">点击左侧错题发起苏格拉底式引导</span>
              </div>
            </div>
          </div>
          <div class="chat-body">
            <p class="muted">从左侧选择任意一道错题，即可与「我的书童」逐步梳理卡点与改进措施。</p>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>
