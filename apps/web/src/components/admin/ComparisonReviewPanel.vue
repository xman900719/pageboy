<script setup lang="ts">
import { ref } from 'vue'
import { describeError, type ApiClient, type ComparisonWorkspace, type ComparisonReview } from '../../api'
const props = defineProps<{client: ApiClient}>()
const data = ref<ComparisonWorkspace | null>(null), error = ref(''), busy = ref(false)
const previous = ref(''), later = ref(''), reason = ref(''), prior = ref<string>()
const dimensions: Record<string, string> = {subject:'学科',knowledge:'知识点',question_type:'题型',subquestion_and_skill:'小问及能力要求',scoring_rule:'评分规则',max_points:'满分',difficulty:'难度依据',exam_conditions:'开闭卷条件',paper_source:'试卷来源'}
const basis = ref<Record<string,string>>(Object.fromEntries(Object.keys(dimensions).map(k=>[k,''])))
const confirmed = ref<Record<string,boolean>>({})
async function load() {
  busy.value=true; error.value=''
  try { data.value=await props.client.adminComparisons() } catch(e) {error.value=describeError(e)} finally {busy.value=false}
}
function resetPair() {
  prior.value=undefined; reason.value=''; confirmed.value={}
  basis.value=Object.fromEntries(Object.keys(dimensions).map(k=>[k,'']))
}
function restore(row: NonNullable<ComparisonWorkspace['records']>[number]) {
  previous.value=row.previous_item_id; later.value=row.later_item_id; prior.value=row.id; reason.value=''
  basis.value=Object.fromEntries(Object.keys(dimensions).map(k=>[k,row.basis[k]?.evidence ?? '未知']))
  confirmed.value={}
}
async function save(verdict: ComparisonReview['verdict']) {
  busy.value=true; error.value=''
  try {
    await props.client.reviewComparison({previous_item_id:previous.value,later_item_id:later.value,verdict,
      basis:Object.fromEntries(Object.keys(dimensions).map(k=>[k,basis.value[k]?.trim() || (verdict==='comparable' ? '' : '未知')])),confirmed_dimensions:confirmed.value,reason:reason.value,previous_review_id:prior.value})
    prior.value=undefined
    await load()
  } catch(e) {error.value=describeError(e)} finally {busy.value=false}
}
</script>
<template>
  <details class="card" aria-label="校考可比性审核">
    <summary>校考可比性审核</summary>
    <button type="button" :disabled="busy" @click="load">读取待审条目与审核记录</button>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-if="data">
      <p>从已确认考试中选择两次考试条目；未经完整审核的配对为待审，不生成成长趋势。</p>
      <label>前次考试条目<select v-model="previous" @change="resetPair"><option value="">请选择</option><option v-for="item in data.items" :key="item.item_id" :value="item.item_id">{{ item.exam_title }} / {{ item.exam_date }} / {{ item.subject }} / {{ item.question_label }}</option></select></label>
      <label>后次考试条目<select v-model="later" @change="resetPair"><option value="">请选择</option><option v-for="item in data.items" :key="item.item_id" :value="item.item_id">{{ item.exam_title }} / {{ item.exam_date }} / {{ item.subject }} / {{ item.question_label }}</option></select></label>
      <article v-for="item in data.items.filter(i=>i.item_id===previous || i.item_id===later)" :key="item.item_id">
        <h4>{{ item.exam_title }} · {{ item.question_label }}</h4><p>{{ item.stem ?? '未录入题干' }}</p>
        <p>{{ item.earned_points }} / {{ item.max_points }}；知识点：{{ item.knowledge_code }}；评分来源：{{ item.scoring_origin }}</p>
      </article>
      <p v-if="prior">正在追加复核／撤销决定：{{ prior }}；原记录保留。</p>
      <div v-for="(label,key) in dimensions" :key="key">
        <label>{{ label }}依据<textarea v-model="basis[key]" /></label>
        <label><input v-model="confirmed[key]" type="checkbox">{{ label }}已核实可比</label>
      </div>
      <label>审核理由<textarea v-model="reason" /></label>
      <button type="button" :disabled="busy || !reason.trim()" @click="save('comparable')">确认可比</button>
      <button type="button" :disabled="busy || !reason.trim()" @click="save('cannot_compare')">拒绝比较／撤销</button>
      <button type="button" :disabled="busy || !reason.trim()" @click="save('evidence_insufficient')">证据不足</button>
      <h3>审核历史</h3>
      <article v-for="row in data.records" :key="row.id">
        <p>{{ row.verdict }} · {{ row.reviewed_by }} · {{ row.reviewed_at }} · {{ row.reason }}</p>
        <p v-if="!row.source_valid">原始事实已变化，此记录失效。</p>
        <details><summary>查看两次考试快照与九项依据</summary><pre>{{ JSON.stringify(row.source_snapshot,null,2) }}</pre><p v-for="(label,key) in dimensions" :key="key">{{ label }}：{{ row.basis[key]?.evidence }}</p></details>
        <button type="button" @click="restore(row)">复核／撤销此记录</button>
      </article>
    </template>
  </details>
</template>
