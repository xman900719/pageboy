import type { LearningSubject } from './subjects'
import type { Validation } from './learning'
import type { P2Specialty } from './special-training'

export interface LearningContext { subject: LearningSubject; knowledgeCode?: string | null; examId?: string | null; itemId?: string | null; goalId?: string | null; sourceItemIds?: string[]; specialty?: P2Specialty }

export interface TextbookIndex {
  books: {
    id: string
    grade: number
    volume: string
    volume_label: string
    title?: string
    publisher?: string
    approval?: string
    index_status?: string
    review_status?: string
    source_completeness?: string
    missing_source_parts?: string[]
    source_review?: { owner_manual_acceptance?: string }
  }[]
  entries: {
    id: string
    book_id: string
    page: number
    chapter: string
    knowledge_codes: string[]
    review_status: string
    source?: string
    pdf_page?: number
    verification?: { owner_manual_acceptance?: string }
  }[]
}
export interface TextbookAnnotation {updated_at?: string; association_status?: string; chapter?: string; index_entry_id: string; search_terms: string[]; confusion: string; reminder: string}

export interface ComparisonReview { previous_item_id: string; later_item_id: string; goal_id?: string | null; basis: Record<string, string>; confirmed_dimensions: Record<string, boolean>; verdict: 'comparable' | 'cannot_compare' | 'evidence_insufficient'; reason: string; previous_review_id?: string }
export interface P3ChainTiming { chain_id: string; timing_relation: P3TimingRelation; start_date_beijing: string | null; end_date_beijing: string | null }
export interface P3PendingObservation {
  previous_item_id: string
  later_item_id: string
  subject: string
  knowledge_code: string
  knowledge_name: string
  previous_exam_title: string
  previous_exam_date: string
  previous_question_label: string
  previous_earned_points: number
  previous_max_points: number
  later_exam_title: string
  later_exam_date: string
  later_question_label: string
  later_earned_points: number
  later_max_points: number
  queue_reason: 'new_pair' | 'stale_source_snapshot'
  previous_review_id: string | null
  latest_training_status: P3TrainingStatus
  timing_relation: P3TimingRelation
  chain_timings: P3ChainTiming[]
  suggested_goal_id: string | null
}
export interface ComparisonWorkspace {
  items: {item_id: string; exam_id: string; exam_title: string; exam_date: string; subject: string; resolved_subject?: string | null; question_label: string; knowledge_code: string; earned_points: number; max_points: number; stem: string | null; scoring_origin: string}[]
  records: {id: string; previous_item_id: string; later_item_id: string; basis: Record<string, {evidence: string; confirmed: boolean}>; reason: string; verdict: string; reviewed_by: string; reviewed_at: string; source_valid: boolean; source_snapshot: unknown}[]
  pending_observations?: P3PendingObservation[]
}

export type P3TrainingStatus =
  | 'not_started'
  | 'in_progress'
  | 'self_check_pending'
  | 'needs_remediation'
  | 'passed'
  | 'completed'
  | 'assessment_unavailable'
  | 'data_integrity_issue'
  | 'not_applicable'

export type P3ComparisonStatus =
  | 'awaiting_comparison_review'
  | 'verified_comparable'
  | 'reviewed_incomparable'
  | 'source_unavailable'

export type P3TimingRelation =
  | 'in_window'
  | 'in_progress_during_window'
  | 'not_confirmed_in_window'
  | 'after_later_exam'
  | 'no_training'

export interface P3SelfCheckSummary {
  scoring_origin: string
  complete: boolean
  passed: boolean | null
  earned: string | null
  max_points: string | null
  missing_step_count: number
}

export interface P3TextbookLocation {
  index_entry_id?: string | null
  chapter?: string | null
  printed_page?: number | null
  pdf_page?: number | null
}

export interface P3TrainingStage {
  session_id: string
  stage: string
  status: string
  used_ms: number
  started_at: string | null
  completed_at: string | null
  textbook_locations: P3TextbookLocation[]
}

export interface P3TrainingChain {
  chain_id: string
  specialty: string
  training_status: P3TrainingStatus
  goal_id: string | null
  started_at: string | null
  completed_at: string | null
  start_date_beijing: string | null
  end_date_beijing: string | null
  stages: P3TrainingStage[]
  self_check_summary: P3SelfCheckSummary | null
}

export interface P3LaterComparison {
  previous_item_id: string
  later_item_id: string
  later_exam_id: string | null
  later_exam_title: string | null
  later_exam_date: string | null
  later_question_label: string | null
  later_earned_points: number | null
  later_max_points: number | null
  comparison_status: P3ComparisonStatus
  timing_relation: P3TimingRelation
  chain_timings: P3ChainTiming[]
  review_id: string | null
  verdict: string | null
  reason: string | null
  reviewed_at: string | null
  source_valid: boolean | null
  stale_review_id: string | null
  goal_id: string | null
  change: 'improved' | 'unchanged' | 'declined' | null
  basis_summary: Record<string, { evidence: string; confirmed: boolean }> | null
  disclaimer: string | null
}

export interface P3ObservationThread {
  anchor: {
    item_id: string
    exam_id: string
    exam_title: string
    exam_date: string
    subject: string
    question_label: string
    knowledge_code: string
    knowledge_name: string
    earned_points: number
    max_points: number
    scoring_origin: string
    reflection_status: 'pending' | 'needs_revision' | 'completed'
  }
  latest_training_status: P3TrainingStatus
  training_chains: P3TrainingChain[]
  later_comparisons: P3LaterComparison[]
}

export interface P3StandaloneEthicsSession {
  session_id: string
  training_status: P3TrainingStatus
  status: string
  ethics_four_steps_complete: boolean
  goal_id: string | null
  started_at: string | null
  completed_at: string | null
  start_date_beijing: string | null
  end_date_beijing: string | null
  textbook_locations: P3TextbookLocation[]
}

export interface GrowthObservationResponse {
  subject: LearningSubject
  model_version: string
  knowledge_mapping_status: 'available' | 'mapping_pending'
  disclaimer: string
  training_status_counts: Record<P3TrainingStatus, number>
  comparison_status_counts: Record<P3ComparisonStatus, number>
  threads: P3ObservationThread[]
  standalone_ethics_sessions: P3StandaloneEthicsSession[]
  objective_validation: Validation | null
}
