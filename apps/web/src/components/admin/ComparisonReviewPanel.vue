<script setup lang="ts">
import { ref } from 'vue'
import { describeError, type ApiClient, type ComparisonWorkspace, type ComparisonReview, type P3PendingObservation } from '../../api'
import { formatTimingRelation, formatTrainingStatus } from '../../p3State'
const props = defineProps<{client: ApiClient}>()
const data = ref<ComparisonWorkspace | null>(null), error = ref(''), busy = ref(false)
const previous = ref(''), later = ref(''), reason = ref(''), prior = ref<string>(), goalId = ref<string | null>(null)
const dimensions: Record<string, string> = {subject:'学科',knowledge:'知识点',question_type:'题型',subquestion_and_skill:'小问及能力要求',scoring_rule:'评分规则',max_points:'满分',difficulty:'难度依据',exam_conditions:'开闭卷条件',paper_source:'试卷来源'}
const basis = ref<Record<string,string>>(Object.fromEntries(Object.keys(dimensions).map(k=>[k,''])))
const confirmed = ref<Record<string,boolean>>({})
async function load() {
  busy.value=true; error.value=''
  try { data.value=await props.client.adminComparisons() } catch(e) {error.value=describeError(e)} finally {busy.value=false}
}
function resetPair() {
  prior.value=undefined; goalId.value=null; reason.value=''; confirmed.value={}
  basis.value=Object.fromEntries(Object.keys(dimensions).map(k=>[k,'']))
}
function loadPending(item: P3PendingObservation) {
  previous.value = item.previous_item_id
  later.value = item.later_item_id
  prior.value = item.previous_review_id ?? undefined
  goalId.value = item.suggested_goal_id ?? null
  reason.value = ''
  basis.value = Object.fromEntries(Object.keys(dimensions).map(k => [k, '']))
  confirmed.value = {}
}
function restore(row: NonNullable<ComparisonWorkspace['records']>[number]) {
  previous.value=row.previous_item_id; later.value=row.later_item_id; prior.value=row.id; goalId.value=null; reason.value=''
  basis.value=Object.fromEntries(Object.keys(dimensions).map(k=>[k,row.basis[k]?.evidence ?? '未知']))
  confirmed.value={}
}
async function save(verdict: ComparisonReview['verdict']) {
  busy.value=true; error.value=''
  try {
    await props.client.reviewComparison({previous_item_id:previous.value,later_item_id:later.value,goal_id:goalId.value,verdict,
      basis:Object.fromEntries(Object.keys(dimensions).map(k=>[k,basis.value[k]?.trim() || (verdict==='comparable' ? '' : '未知')])),confirmed_dimensions:confirmed.value,reason:reason.value,previous_review_id:prior.value})
    prior.value=undefined
    goalId.value=null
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
      <section v-if="(data.pending_observations ?? []).length > 0" aria-label="P3 待人工九维审核队列">
        <h3>待审核校考配对（{{ data.pending_observations!.length }}）</h3>
        <article v-for="item in data.pending_observations" :key="`${item.previous_item_id}-${item.later_item_id}`">
          <p>
            <strong>{{ item.subject }} · {{ item.knowledge_name }}</strong>
            （{{ item.queue_reason === 'stale_source_snapshot' ? '源快照已变化需重审' : '新后续校考待审' }}）
          </p>
          <p>
            前次：{{ item.previous_exam_title }}（{{ item.previous_exam_date }}）第 {{ item.previous_question_label }} 题 {{ item.previous_earned_points }}/{{ item.previous_max_points }}
            → 后次：{{ item.later_exam_title }}（{{ item.later_exam_date }}）第 {{ item.later_question_label }} 题 {{ item.later_earned_points }}/{{ item.later_max_points }}
          </p>
          <p>
            训练状态：{{ formatTrainingStatus(item.latest_training_status) }} · 时序：{{ formatTimingRelation(item.timing_relation) }}
            <span v-if="item.suggested_goal_id"> · 唯一窗内目标：{{ item.suggested_goal_id }}</span>
          </p>
          <button type="button" @click="loadPending(item)">载入此配对审核</button>
        </article>
      </section>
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
