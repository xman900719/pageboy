import type { SchoolExamItem } from '../../api'
import { getKnowledgeLabel } from '../../config/knowledge'
import type { NoticeTone } from '../Notice.vue'

export type Notify = (text: string, tone?: NoticeTone) => void
export type ExamTabId = 'scores' | 'papers' | 'items' | 'analysis' | 'compare'
export type ScoreStepId = 'pick' | 'upload' | 'sync' | 'reports'
export type PaperStepId = 'parse' | 'drafts'
export type ItemStepId = 'list' | 'add'
export type AnalysisStepId = 'overview' | 'knowledge' | 'history' | 'reflection'
export type DraftFilterId = 'all' | 'unmapped' | 'lost' | 'correct' | 'ready'

export const DIAGNOSIS_TAG_META: Record<string, { label: string; tone: string }> = {
  double_weak: { label: '双重薄弱 · 优先突破', tone: 'bad' },
  blind_spot: { label: '证据盲区 · 建议诊断', tone: 'wait' },
  exam_slip: { label: '平时已达标 · 排查粗心/审题', tone: 'good' },
  archive_review: { label: '档案复盘', tone: 'mid' },
}

export const PRACTICE_STATUS_TEXT: Record<string, string> = {
  weak: '日常薄弱',
  mastered: '日常已掌握',
  insufficient: '日常样本不足',
  untested: '日常尚未作答',
  not_applicable: '无公共图谱',
}

export const DRAFT_CONFIDENCE_META: Record<string, { label: string; tone: string }> = {
  high: { label: '高置信识别', tone: 'good' },
  medium: { label: '中等置信', tone: 'mid' },
  low: { label: '低置信 · 请核对分值', tone: 'bad' },
  skeleton_only: { label: '仅题号与分值骨架', tone: 'wait' },
  external_sync: { label: '外部平台抓取', tone: 'mid' },
  auto_matched: { label: '关键词关联', tone: 'good' },
  ai_matched: { label: 'AI 智能关联', tone: 'good' },
  type_inferred: { label: '考纲先验关联', tone: 'mid' },
}

export const PARSEABLE_MEDIA_TYPES = new Set([
  'application/pdf',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'image/png',
  'image/jpeg',
])

export function fmtExamMonth(value?: string | null): string {
  const text = String(value || '').trim()
  return /^\d{4}-\d{2}/.test(text) ? text.slice(0, 7) : (text || '未填')
}

export function fmtPct(rate: number | null | undefined): string {
  if (rate === null || rate === undefined) return '—'
  return `${Math.round(rate * 100)}%`
}

const MAX_PAPER_BYTES = 35 * 1024 * 1024
const DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
const ALLOWED_TYPES = new Set(['application/pdf', DOCX_MIME, 'image/png', 'image/jpeg'])
const EXT_TYPES: Record<string, string> = {
  pdf: 'application/pdf',
  docx: DOCX_MIME,
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
}

export { MAX_PAPER_BYTES }

export function pickPaperMime(file: File): string | null {
  if (ALLOWED_TYPES.has(file.type)) return file.type
  const ext = file.name.split('.').pop()?.toLowerCase() ?? ''
  return EXT_TYPES[ext] ?? null
}

export function displayKnowledgeName(it: SchoolExamItem): string {
  const local = getKnowledgeLabel(it.knowledge_id)
  if (local !== it.knowledge_id) return local
  return it.knowledge_name && it.knowledge_name !== it.knowledge_id ? it.knowledge_name : it.knowledge_id
}

export function stemStateLabel(state: SchoolExamItem['stem_state']): { text: string; tone: string } {
  if (state === 'confirmed') return { text: '题干已确认', tone: 'good' }
  if (state === 'vision_draft') return { text: 'AI 草稿待确认', tone: 'wait' }
  if (state === 'embedded_draft') return { text: '文字层草稿待确认', tone: 'wait' }
  if (state === 'not_found') return { text: '未识别到·请手动填写', tone: 'bad' }
  if (state === 'extracting') return { text: '识别中…', tone: 'mid' }
  return { text: '待识别', tone: 'subtle' }
}
