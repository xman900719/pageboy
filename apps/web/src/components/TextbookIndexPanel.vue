<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { describeError, type ApiClient, type TextbookIndex, type TextbookAnnotation } from '../api'

const props = defineProps<{ client: ApiClient }>()
const index = ref<TextbookIndex | null>(null)
const grade = ref(''), chapter = ref('')
const book = ref(''), page = ref(''), knowledge = ref(''), keyword = ref(''), selected = ref('')
const terms = ref(''), confusion = ref(''), reminder = ref(''), message = ref('')
const loading = ref(false), saving = ref(false), error = ref('')
const annotations = ref<Record<string, TextbookAnnotation>>({})
let loadVersion = 0

const GRADE_CN: Record<number, string> = { 7: '七年级', 8: '八年级', 9: '九年级' }
function formatGrade(g: number): string {
  return GRADE_CN[g] ?? `${g}年级`
}

const availableGrades = computed(() => {
  const set = new Set((index.value?.books ?? []).map(b => b.grade))
  return Array.from(set).sort((a, b) => a - b)
})

const unpublishedBooks = computed(() =>
  (index.value?.books ?? []).filter(b => b.review_status === 'not_published_owner_reported'),
)

const indexedBooksCount = computed(() =>
  (index.value?.books ?? []).filter(b => b.index_status === 'lesson_section_index_checked').length,
)

const publisherLine = computed(() => {
  const first = index.value?.books[0]
  if (!first) return '目录页码按已核实原件收录；未审核知识点关联保持空缺。'
  const pub = first.publisher ?? '人民教育出版社'
  const title = first.title ? `《${first.title}》` : '《道德与法治》'
  const approval = first.approval ? `，${first.approval}` : ''
  return `${pub}${title}${approval} · 已核实 ${indexedBooksCount.value}/${index.value?.books.length ?? 0} 册目录原件。`
})

const unpublishedSummaryText = computed(() => {
  if (unpublishedBooks.value.length === 0) {
    return '全部在册教材均已出版并纳入核验范围，后续新版教材可通过更新入口纳入索引。'
  }
  const names = unpublishedBooks.value.map(b => `${formatGrade(b.grade)}${b.volume_label}`).join('、')
  return `${names}尚未出版，正式出版后可通过教材更新入口纳入索引。`
})

const entries = computed(() => (index.value?.entries ?? []).filter(e =>
  e.review_status === 'approved' &&
  (!grade.value || index.value?.books.find(b => b.id === e.book_id)?.grade === Number(grade.value)) &&
  (!chapter.value.trim() || e.chapter.includes(chapter.value.trim())) &&
  (!book.value || e.book_id === book.value) &&
  (!page.value || e.page === Number(page.value)) &&
  (!knowledge.value || e.knowledge_codes.includes(knowledge.value.trim())) &&
  (!keyword.value.trim() || annotations.value[e.id]?.search_terms.some(term => term.includes(keyword.value.trim()))),
))

const selectedBook = computed(() => index.value?.books.find(row => row.id === book.value))
const selectedEntry = computed(() => entries.value.find(e => e.id === selected.value))

const entryVerificationText = computed(() => {
  const acceptance = selectedEntry.value?.verification?.owner_manual_acceptance
  if (acceptance === 'approved' || acceptance === 'confirmed') {
    return '已核实目录及正文起始页，已完成人工验收确认。'
  }
  return '已核实目录及正文起始页；人工验收待确认。'
})

function choose(id: string) {
  selected.value = id
  const row = annotations.value[id]
  terms.value = row?.search_terms.join('、') ?? ''
  confusion.value = row?.confusion ?? ''
  reminder.value = row?.reminder ?? ''
  message.value = ''
  error.value = ''
}

watch([grade, chapter, book, page, knowledge, keyword], () => choose(''))

async function save() {
  if ((!selectedEntry.value && !annotations.value[selected.value]) || saving.value) return
  const id = selected.value, version = loadVersion
  saving.value = true
  error.value = ''
  try {
    const row = await props.client.saveAnnotation(id, {
      search_terms: terms.value.split('、').map(s => s.trim()).filter(Boolean),
      confusion: confusion.value, reminder: reminder.value, expected_updated_at: annotations.value[id]?.updated_at ?? null,
    })
    if (version !== loadVersion) return
    annotations.value[row.index_entry_id] = row
    if (selected.value === id) message.value = '个人标注已保存，正式索引未修改。'
  } catch (e) { if (version === loadVersion) error.value = describeError(e) }
  finally { if (version === loadVersion) saving.value = false }
}

async function load() {
  const version = ++loadVersion
  index.value = null
  annotations.value = {}
  choose('')
  loading.value = true
  saving.value = false
  try {
    const [source, rows] = await Promise.all([props.client.textbookIndex(), props.client.annotations()])
    if (version !== loadVersion) return
    index.value = source
    annotations.value = Object.fromEntries(rows.annotations.map(row => [row.index_entry_id, row]))
  } catch (e) { if (version === loadVersion) error.value = describeError(e) }
  finally { if (version === loadVersion) loading.value = false }
}

watch(() => props.client, load, { immediate: true })
</script>

<template>
  <section class="card tb-workbench" aria-label="道法教材索引与个人标注" :aria-busy="loading">
    <div class="card-head">
      <div>
        <h2>道法教材索引与个人标注</h2>
        <p class="card-sub">{{ publisherLine }}</p>
      </div>
      <!-- F03：紧凑动态教材更新状态条，保留既有更新入口与需求，不硬编码出版结论 -->
      <section aria-label="后续教材更新入口" class="tb-update-bar">
        <span class="small muted">{{ unpublishedSummaryText }}</span>
        <button
          v-if="unpublishedBooks.length > 0"
          type="button"
          class="ghost small"
          disabled
          aria-disabled="true"
        >
          教材更新入口（正式出版后开放）
        </button>
        <span v-else class="chip good">教材版本已同步</span>
      </section>
    </div>

    <p v-if="loading" role="status">正在加载教材索引与本人标注…</p>
    <p v-if="error" role="alert">{{ error }} <button type="button" :disabled="loading || saving" @click="load">重新加载</button></p>

    <template v-if="index">
      <div class="textbook-filter-grid">
        <label>年级<select v-model="grade"><option value="">全部年级</option><option v-for="g in availableGrades" :key="g" :value="String(g)">{{ formatGrade(g) }}</option></select></label>
        <label>教材册次<select v-model="book"><option value="">全部 {{ index.books.length }} 册</option><option v-for="b in index.books" :key="b.id" :value="b.id">{{ b.grade }} 年级 {{ b.volume_label }}</option></select></label>
        <label>章节或课节<input v-model="chapter" placeholder="按真实目录标题检索"></label>
        <label>教材页码<input v-model="page" type="number" min="1"></label>
        <label>正式知识点标识<input v-model="knowledge" placeholder="尚未审核映射的目录不关联知识点"></label>
        <label>检索个人标注<input v-model="keyword" placeholder="按本人已保存的检索词查找"></label>
      </div>

      <p v-if="selectedBook?.index_status === 'awaiting_original_material' && selectedBook?.review_status !== 'not_published_owner_reported'" class="small muted">此册原始资料待核，暂不建立索引；出版状态需另行核实。</p>
      <p v-if="selectedBook?.review_status === 'not_published_owner_reported'" class="small muted">{{ formatGrade(selectedBook.grade) }}{{ selectedBook.volume_label }}尚未出版，正式出版后可通过教材更新入口纳入索引。</p>
      <p v-if="selectedBook?.source_completeness === 'incomplete'" class="small muted">此册版本信息待核：{{ selectedBook.missing_source_parts?.join('；') }}。已核实的课节内容及索引可用。</p>

      <div class="wb-split-panel">
        <!-- 左侧：局部滚动已核实目录列表 -->
        <div class="wb-list-col" aria-label="已核实教材目录">
          <p v-if="!entries.length" class="muted small">暂无符合筛选条件的已核实索引。未收录的页码和知识点关联不足以判断。</p>
          <button
            v-for="entry in entries"
            :key="entry.id"
            type="button"
            :class="['wb-list-item', selected === entry.id ? 'active' : '']"
            :aria-label="`${entry.chapter} · 第 ${entry.page} 页`"
            :aria-pressed="selected === entry.id"
            @click="choose(entry.id)"
          >
            <span>{{ entry.chapter }} · 第 {{ entry.page }} 页</span>
            <span v-if="annotations[entry.id]" class="chip good tiny">已标注</span>
          </button>

          <section v-if="Object.values(annotations).some(a => a.association_status === 'pending_review')" aria-label="旧标注待核" style="margin-top: 8px;">
            <h3 class="small">旧标注关联待核</h3>
            <button
              v-for="row in Object.values(annotations).filter(a => a.association_status === 'pending_review')"
              :key="row.index_entry_id"
              type="button"
              class="wb-list-item"
              @click="choose(row.index_entry_id)"
            >
              {{ row.chapter ?? row.index_entry_id }} · 关联待核
            </button>
          </section>
        </div>

        <!-- 右侧：当前选中条目详情与个人标注表单 -->
        <div class="wb-detail-col">
          <form v-if="selectedEntry || annotations[selected]" class="goal-form tb-detail-form" aria-label="个人教材标注" @submit.prevent="save">
            <div class="tb-detail-head">
              <b>{{ selectedEntry?.chapter ?? annotations[selected]?.chapter }} · 第 {{ selectedEntry?.page ?? '待核' }} 页</b>
              <button type="button" class="ghost small" @click="choose('')">取消选择</button>
            </div>
            <p v-if="selectedEntry" class="small muted">页码审核状态：{{ entryVerificationText }}</p>
            <p v-else class="small muted">旧标注关联待核，旧页码不代表当前索引已核实。</p>
            <p v-if="selectedEntry?.source" class="tiny muted">审核来源：{{ selectedEntry.source }}<template v-if="selectedEntry.pdf_page"> · PDF 第 {{ selectedEntry.pdf_page }} 页</template></p>
            <p v-if="!selectedEntry?.knowledge_codes.length" class="tiny muted">正式知识点关联尚待审核；个人标注不补充正式映射。</p>
            <label>检索词（用顿号分隔）<input v-model="terms" :disabled="saving"></label>
            <label>易混知识<textarea v-model="confusion" rows="2" :disabled="saving" /></label>
            <label>答题提醒<textarea v-model="reminder" rows="2" :disabled="saving" /></label>
            <div class="actions">
              <button type="submit" class="primary small" :disabled="saving">{{ saving ? '保存中…' : '保存个人标注' }}</button>
            </div>
            <p v-if="message" role="status" class="small">{{ message }}</p>
          </form>
          <div v-else class="home-empty-box">
            <b>请选择左侧教材目录条目</b>
            <p class="small muted">点选任意已核实课节，即可查看核验页码来源并记录本人检索词、易混知识与答题提醒。标注仅本人可见，不成为正式知识点或评分依据。</p>
          </div>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.tb-workbench { display: grid; gap: 8px; }
.tb-workbench :deep(.wb-list-col),
.tb-workbench :deep(.wb-detail-col),
.tb-workbench .wb-list-col,
.tb-workbench .wb-detail-col { max-height: clamp(220px, 34vh, 340px); }
.tb-update-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; justify-content: flex-end; }
.tb-detail-form { margin-top: 0; padding: 12px; border: 1px solid var(--line, #e5dfd5); border-radius: 10px; background: #fff; }
.tb-detail-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
</style>
