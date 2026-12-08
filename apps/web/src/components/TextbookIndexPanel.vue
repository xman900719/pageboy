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
const entries = computed(() => (index.value?.entries ?? []).filter(e =>
  e.review_status === 'approved' && (!grade.value || index.value?.books.find(b => b.id === e.book_id)?.grade === Number(grade.value)) && (!chapter.value.trim() || e.chapter.includes(chapter.value.trim())) && (!book.value || e.book_id === book.value) &&
  (!page.value || e.page === Number(page.value)) && (!knowledge.value || e.knowledge_codes.includes(knowledge.value.trim())) &&
  (!keyword.value.trim() || annotations.value[e.id]?.search_terms.some(term => term.includes(keyword.value.trim())))))
const selectedBook = computed(() => index.value?.books.find(row => row.id === book.value))
const selectedEntry = computed(() => entries.value.find(e => e.id === selected.value))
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
  <section class="card" aria-label="道法教材索引与个人标注" :aria-busy="loading">
    <h2>道法教材索引与个人标注</h2>
    <section aria-label="后续教材更新入口">
      <h3>后续教材更新</h3>
      <p>正式出版的后续道法教材可从此入口纳入索引；九年级下册尚未出版，出版后开放更新。</p>
      <button type="button" disabled aria-disabled="true">教材更新入口（正式出版后开放）</button>
    </section>
    <p>人民教育出版社《道德与法治》，国家教材委员会审核通过 2024。目录页码按已核实原件收录；未审核知识点关联保持空缺。</p>
    <p>九年级下册尚未出版；正式出版后可通过教材更新入口纳入索引。</p>
    <p v-if="loading" role="status">正在加载教材索引与本人标注…</p>
    <p v-if="error" role="alert">{{ error }} <button type="button" :disabled="loading || saving" @click="load">重新加载</button></p>
    <template v-if="index">
      <div class="textbook-filter-grid">
        <label>年级<select v-model="grade"><option value="">全部年级</option><option value="7">七年级</option><option value="8">八年级</option><option value="9">九年级</option></select></label>
        <label>教材册次<select v-model="book"><option value="">全部六册</option><option v-for="b in index.books" :key="b.id" :value="b.id">{{ b.grade }} 年级 {{ b.volume_label }}</option></select></label>
        <label>章节或课节<input v-model="chapter" placeholder="按真实目录标题检索"></label>
        <label>教材页码<input v-model="page" type="number" min="1"></label>
        <label>正式知识点标识<input v-model="knowledge" placeholder="尚未审核映射的目录不关联知识点"></label>
        <label>检索个人标注<input v-model="keyword" placeholder="按本人已保存的检索词查找"></label>
      </div>
      <p v-if="selectedBook?.index_status === 'awaiting_original_material' && selectedBook?.review_status !== 'not_published_owner_reported'">此册原始资料待核，暂不建立索引；出版状态需另行核实。</p>
      <p v-if="selectedBook?.review_status === 'not_published_owner_reported'">九年级下册尚未出版，正式出版后可通过教材更新入口纳入索引。</p>
      <p v-if="selectedBook?.source_completeness === 'incomplete'">此册版本信息待核：{{ selectedBook.missing_source_parts?.join('；') }}。已核实的课节内容及索引可用。</p>
      <p v-if="!entries.length">暂无符合筛选条件的已核实索引。未收录的页码和知识点关联不足以判断。</p>
      <div class="textbook-entry-list" aria-label="已核实教材目录">
        <button v-for="entry in entries" :key="entry.id" type="button" :class="['textbook-entry-btn', selected === entry.id ? 'selected' : '']" :aria-pressed="selected === entry.id" @click="choose(entry.id)">{{ entry.chapter }} · 第 {{ entry.page }} 页</button>
      </div>
      <section v-if="Object.values(annotations).some(a => a.association_status === 'pending_review')" aria-label="旧标注待核">
        <h3>旧标注关联待核</h3>
        <button v-for="row in Object.values(annotations).filter(a => a.association_status === 'pending_review')" :key="row.index_entry_id" type="button" @click="choose(row.index_entry_id)">{{ row.chapter ?? row.index_entry_id }} · 关联待核</button>
      </section>
      <form v-if="selectedEntry || annotations[selected]" class="goal-form" aria-label="个人教材标注" @submit.prevent="save">
        <p>{{ selectedEntry?.chapter ?? annotations[selected]?.chapter }} · 第 {{ selectedEntry?.page ?? '待核' }} 页</p>
        <p v-if="selectedEntry">页码审核状态：已核实目录及正文起始页；Owner 人工验收待确认。</p>
        <p v-else>旧标注关联待核，旧页码不代表当前索引已核实。</p>
        <p v-if="selectedEntry?.source">审核来源：{{ selectedEntry.source }}<template v-if="selectedEntry.pdf_page"> · PDF 第 {{ selectedEntry.pdf_page }} 页</template></p>
        <p v-if="!selectedEntry?.knowledge_codes.length">正式知识点关联尚待审核；个人标注不补充正式映射。</p>
        <label>检索词（用顿号分隔）<input v-model="terms" :disabled="saving"></label>
        <label>易混知识<textarea v-model="confusion" :disabled="saving" /></label>
        <label>答题提醒<textarea v-model="reminder" :disabled="saving" /></label>
        <button type="submit" :disabled="saving">{{ saving ? '保存中…' : '保存个人标注' }}</button>
        <button type="button" @click="choose('')">取消选择</button>
      </form>
    </template>
    <p v-if="message" role="status">{{ message }}</p>
    <p>标注仅本人可见，不成为正式知识点或评分依据。更换筛选条件会清除未保存草稿。</p>
  </section>
</template>
