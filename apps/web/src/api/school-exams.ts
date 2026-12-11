import type { SchoolSubject, SchoolArchiveSubject } from './subjects'

export type SchoolErrorCategory = 'concept' | 'calculation' | 'reading' | 'method' | 'norm' | 'other'
export type SchoolDraftConfidence =
  | 'high'
  | 'medium'
  | 'low'
  | 'skeleton_only'
  | 'external_sync'
  | 'auto_matched'
  | 'ai_matched'
  | 'ai_recommended'
  | 'type_inferred'

export interface DraftKnowledgeCandidate {
  knowledge_id: string
  title: string
  reason: string
}

export interface SchoolExam {
  id: string
  subject?: SchoolArchiveSubject
  title: string
  exam_date: string
  earned_points: number
  max_points: number
  confirmed_by_user: boolean
  school_name?: string | null
  grade?: string | null
  exam_type?: 'monthly' | 'midterm' | 'final' | 'unified_practice' | 'other' | null
  exam_type_label?: string | null
  academic_year?: string | null
  term?: 'first' | 'second' | null
  series_title?: string | null
  external_exam_id?: string | null
  source_kind?: string
}

export interface SchoolPaperAttachment {
  id: string
  filename: string
  media_type: string
  sha256: string
  byte_size: number
  category?: 'exam_paper' | 'answer_sheet' | string
  created_at: string
}

export type ReflectionStatus = 'not_required' | 'pending' | 'completed' | 'needs_revision'
export type StemState = 'extracting' | 'embedded_draft' | 'vision_draft' | 'not_found' | 'confirmed'

export interface SchoolExamItem {
  id: string
  question_label: string
  knowledge_id: string
  knowledge_name?: string
  earned_points: number
  max_points: number
  lost_points?: number
  scoring_origin: 'manual_entry' | 'ocr_draft'
  confirmed_by_user: boolean
  error_category?: SchoolErrorCategory | null
  error_note?: string | null
  reflection_status?: ReflectionStatus
  stuck_point?: string
  fix_strategy?: string
  return_reason?: string | null
  draft_source_attachment_id?: string | null
  draft_confidence?: SchoolDraftConfidence | null
  draft_reason?: string | null
  draft_knowledge_candidates?: DraftKnowledgeCandidate[] | null
  stem_text?: string | null
  student_answer_text?: string | null
  stem_state?: StemState | null
  stem_source?: string | null
  scope_excluded?: boolean
  correct_answer_text?: string | null
  coach_turn_count?: number
}

export interface SchoolCoachTurn {
  id: string
  turn_index: number
  role: 'user' | 'assistant'
  content: string
  model_used?: string | null
  sanitized_guard_triggered?: boolean
  created_at: string
}

export interface SchoolCoachDraft {
  error_category?: SchoolErrorCategory | null
  stuck_point: string
  fix_strategy: string
  ready: boolean
}

export interface SchoolCoachSession {
  id?: string | null
  item_id: string
  started: boolean
  status: string
  user_turn_count: number
  max_user_turns: number
  can_summarize: boolean
  draft_summary?: SchoolCoachDraft | null
  turns: SchoolCoachTurn[]
}

export interface StudentSchoolReflectionItem {
  item_id: string
  exam_id: string
  subject: SchoolSubject
  exam_title: string
  exam_date: string
  question_label: string
  topic: string
  earned_points: number
  max_points: number
  lost_points: number
  stem_excerpt?: string | null
  student_answer_excerpt?: string | null
  correct_answer_excerpt?: string | null
  reflection_status: ReflectionStatus
  error_category?: SchoolErrorCategory | null
  stuck_point: string
  fix_strategy: string
  return_reason?: string | null
  ai_audit_mode?: string | null
  coach_turn_count?: number
  question_kind?: 'objective' | 'subjective' | 'unknown' | null
  structured_content?: {
    options?: string[]
    shared_material_group?: string | null
    shared_material_text?: string | null
    render_mode?: 'structured' | 'image_fallback'
    extraction_confidence?: 'high' | 'medium' | 'low'
  } | null
  answer_states?: {
    student_answer_state?: string
    student_answer_source?: string
    correct_answer_state?: string
    correct_answer_source?: string
    correct_answer_verify?: {
      status: string
      reason: string
      basis: string
      checked_at: string
    }
  } | null
  reflection_rubric?: {
    rubric_source: 'school_official' | 'ai_derived_reflection'
    ai_disclaimer: string
    rubric: Record<string, unknown>
    step_evaluations: Array<{
      step_id: string
      requirement: string
      max_points: number
      status: string
      certainty?: string
      note?: string
    }>
    cause_certainty?: string
    ethics_breakdown?: {
      textbook_location: string
      knowledge_application: string
    } | null
    targeted_tasks: Array<{ id: string; label: string; completed: boolean }>
    correction_completed_at?: string | null
  } | null
  assets?: Array<{
    id: string
    asset_kind: string
    material_group_key?: string | null
    material_text?: string | null
    bbox_json?: Record<string, unknown> | null
    batch_id: string
  }>
  capability_boundary?: {
    reflection_completed: boolean
    targeted_correction_completed: boolean
    targeted_practice_completed: boolean
    independent_verification_passed: boolean | null
    independent_verification_supported: boolean
    training_entry_mode: 'math_function' | 'ethics_open_book' | 'practice_view_only'
    boundary_label: string
  } | null
}

export interface StudentSchoolReflectionsPayload {
  items: StudentSchoolReflectionItem[]
  pending_counts_by_subject: Record<string, number>
  total_pending: number
}

export interface SchoolExamItemInput {
  question_label: string
  knowledge_id: string
  earned_points: number
  max_points: number
  scoring_origin: 'manual_entry' | 'ocr_draft'
  error_category?: SchoolErrorCategory | null
  error_note?: string | null
  draft_source_attachment_id?: string | null
  draft_confidence?: SchoolDraftConfidence | null
  draft_reason?: string | null
  draft_knowledge_candidates?: DraftKnowledgeCandidate[] | null
}

export interface SchoolItemConfirmInput {
  earnedPoints: number
  maxPoints?: number
  knowledgeId?: string
  errorCategory?: SchoolErrorCategory | null
  errorNote?: string | null
}

export interface SchoolItemConfirmBatchEntry extends SchoolItemConfirmInput {
  itemId: string
}

export interface ParseDraftsResult {
  parser_mode_used: string
  meta: { pages_sent?: number; masked_pages?: number; model?: string }
  created_items: SchoolExamItem[]
  skipped_labels: string[]
  evidence_created: number
}

export interface SchoolExamErrorOverview {
  confirmed_item_count: number
  lost_item_count: number
  unconfirmed_draft_count: number
  earned_points: number | null
  max_points: number | null
  paper_lost_points: number | null
  itemized_earned_points: number
  itemized_max_points: number
  itemized_lost_points: number
  unaccounted_lost_points: number | null
  categorized_item_count: number
  uncategorized_item_count: number
  primary_error_category: string | null
  primary_knowledge_id: string | null
  primary_knowledge_name: string | null
}

export interface SchoolExamErrorCategoryStat {
  category: string
  item_count: number
  lost_points: number
  share_of_itemized_loss: number
  question_labels: string[]
}

export interface SchoolExamErrorKnowledge {
  knowledge_id: string
  knowledge_name: string
  item_count: number
  lost_item_count: number
  earned_points: number
  max_points: number
  lost_points: number
  exam_observed_rate: number
  share_of_itemized_loss: number
  categories: string[]
  question_labels: string[]
  notes: { question_label: string; note: string }[]
  practice_status: 'mastered' | 'weak' | 'insufficient' | 'untested' | 'not_applicable'
  practice_observed_rate: number | null
  practice_sample_size: number
  diagnosis_tag: 'double_weak' | 'exam_slip' | 'blind_spot' | 'archive_review'
}

export interface SchoolExamErrorItem {
  id: string
  question_label: string
  knowledge_id: string
  knowledge_name: string
  earned_points: number
  max_points: number
  lost_points: number
  error_category: SchoolErrorCategory | null
  error_note: string | null
}

export interface SchoolExamRecurringKnowledge {
  knowledge_id: string
  knowledge_name: string
  exam_count: number
  total_lost_points: number
  total_item_count: number
  repeat_in_current_exam: boolean
  categories: string[]
  exams: {
    exam_id: string
    title: string
    exam_date: string
    lost_points: number
    item_count: number
  }[]
}

export interface SchoolExamErrorAnalysis {
  exam_id: string
  subject: SchoolArchiveSubject
  title: string
  exam_date: string
  confirmed_by_user: boolean
  has_taxonomy: boolean
  status: 'insufficient_items' | 'no_errors_recorded' | 'analyzed'
  overview: SchoolExamErrorOverview
  diagnosis_summary: string
  by_category: SchoolExamErrorCategoryStat[]
  by_knowledge: SchoolExamErrorKnowledge[]
  lost_items: SchoolExamErrorItem[]
  history_summary: {
    same_subject_exam_count: number
    same_subject_exams_with_items: number
    recurring_count: number
  }
  recurring_knowledge: SchoolExamRecurringKnowledge[]
  disclaimer: string
}

export interface SchoolExamDetail extends SchoolExam {
  subject: SchoolArchiveSubject
  class_highest?: number | null
  grade_highest?: number | null
  items: SchoolExamItem[]
  attachments: SchoolPaperAttachment[]
}
