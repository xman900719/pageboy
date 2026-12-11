import type { SchoolSubject, SchoolArchiveSubject } from './subjects'

export type SchoolExamMatchState =
  | 'EXACT_MATCH'
  | 'AMBIGUOUS'
  | 'CONFLICT'
  | 'NOT_FOUND'
  | 'NEEDS_REVIEW'
  | 'AWAITING_EXAM_DATE'
  | 'MANUAL_CONFIRMED'
  | 'REJECTED'

export interface SchoolPaperHeaderField {
  status: 'found' | 'missing' | 'ambiguous'
  value: string | null
  evidence: string | null
}

export interface SchoolPaperHeader {
  subject: SchoolSubject | null
  academic_year: string | null
  grade: string | null
  exam_type: 'monthly' | 'midterm' | 'final' | 'unified_practice' | 'other' | null
  exam_type_label: string | null
  exam_date: string | null
  confidence: 'high' | 'medium' | 'low' | string | null
  complete: boolean
  fields: Record<string, SchoolPaperHeaderField>
  text_excerpt: string
  text_sha256?: string
  warnings: string[]
}

export interface SchoolPaperFieldComparison {
  field: string
  label: string
  expected: string | null
  actual: string | null
  state: 'match' | 'conflict' | 'different' | 'missing'
}

export interface SchoolPaperMatchCandidate {
  exam_id: string
  title: string
  exam_date: string | null
  score?: number
  exact?: boolean
  comparisons?: SchoolPaperFieldComparison[]
  conflicts?: string[]
  missing?: string[]
  manual?: boolean
  confirmed_by_human?: boolean
}

export interface SchoolExamPaper {
  id: string
  filename: string
  sha256: string
  media_type: string
  byte_size: number
  source_kind: string
  source_name: string
  source_ref: string
  status: 'needs_review' | 'matched' | 'imported' | 'rejected' | string
  match_state: SchoolExamMatchState | null
  header: SchoolPaperHeader
  candidates: SchoolPaperMatchCandidate[]
  school_exam_id: string | null
  exam: {
    id: string
    title: string
    subject: SchoolSubject
    exam_date: string
    confirmed_by_user: boolean
  } | null
  error_code: string | null
  imported_at: string | null
  created_at: string
  updated_at: string
}

export interface SchoolExamScanRun {
  id: string
  status: string
  discovered_count: number
  imported_count: number
  duplicate_count: number
  invalid_count: number
  needs_review_count: number
  error_count: number
  errors: { path?: string; code: string }[]
  started_at: string
  finished_at: string | null
}

export interface SchoolExamSyncSource {
  environment: string
  directory: string
  directory_display: string
  real_source_configured: boolean
  source_kind: string
  ready: boolean
  source_code: string | null
  message: string
  supported_formats: string[]
  max_file_bytes: number
}

export interface K12100SyncedReportExam {
  exam_id: string
  subject: SchoolSubject
  subject_label: string
  exam_title: string
  exam_date: string
  earned_points: number
  max_points: number
  confirmed_by_user: boolean
  draft_count: number
  confirmed_item_count: number
  attachment_count: number
  class_rank?: number | null
  grade_rank?: number | null
  participants?: number | null
  class_highest?: number | null
  grade_highest?: number | null
  rank_synced_count?: number
}

export interface K12100SyncedReportUnlinkedSubject {
  subject: SchoolSubject
  subject_label: string
  score: number | null
  max_score: number | null
}

export interface K12100ReflectionReadiness {
  exam_id: string
  subject: SchoolArchiveSubject
  eligible: number
  excluded: number
  complete: number
  pending_stem: number
  pending_correct: number
  pending_actual: number
  pending_kind: number
  conflicts: number
  unconfirmed: number
  ready: boolean
  all_complete: boolean
}

export interface K12100ReflectionResult {
  exam_id: string
  filled: number
  student_answer_filled: number
  correct_answer_filled: number
  blocked_matches?: number
  conflicts_added: number
  scope_excluded_marked: number
  materials?: {
    status?: string
    stem_drafts_added?: number
    handwriting_assets_added?: number
    pending?: Array<{ item_id: string; label: string; reason: string }>
  }
}

export interface K12100SyncedReportSummary {
  id: string
  title: string | null
  external_exam_id: string | null
  exam_date: string | null
  academic_year: string | null
  grade: string | null
  exam_type: string | null
  status: string
  match_state: string
  report_total_score: number | null
  report_total_max: number | null
  total_class_rank?: number | null
  total_grade_rank?: number | null
  total_participants?: number | null
  total_class_highest?: number | null
  total_grade_highest?: number | null
  pages: number
  updated_at: string | null
  exams: K12100SyncedReportExam[]
  unlinked_subjects: K12100SyncedReportUnlinkedSubject[]
  reflection_targets?: K12100ReflectionReadiness[]
  completeness?: {
    complete: boolean
    missing: string[]
  }
}

export interface K12100SyncReadiness {
  total_reports: number
  complete_reports: number
  incomplete_reports: number
  all_complete: boolean
}

export interface SchoolExamSyncCenter {
  source: SchoolExamSyncSource
  latest_scan: SchoolExamScanRun | null
  counts: {
    total: number
    needs_review: number
    matched: number
    imported: number
    rejected: number
  }
  papers: SchoolExamPaper[]
  synced_reports?: K12100SyncedReportSummary[]
  sync_readiness?: K12100SyncReadiness
}

export interface SchoolExamScanResult {
  run: SchoolExamScanRun
  papers: SchoolExamPaper[]
  source: SchoolExamSyncSource
}

export interface SchoolExamMatchResult {
  state: SchoolExamMatchState
  confidence: string
  best_exam_id: string | null
  candidates: SchoolPaperMatchCandidate[]
  reasons: string[]
  missing_fields: string[]
}

export interface SchoolExamRank {
  id: string
  subject_scope: string
  scope: 'class' | 'grade' | 'school' | 'region'
  rank_value: number
  participant_count: number | null
  percentile: number | null
  highest_score?: number | null
  source_name: string
  source_field: string
  ownership_status: 'verified' | 'unverified' | 'conflict' | string
  ownership_basis: string | null
  review_status: 'pending' | 'confirmed' | string
  captured_at: string
  history_count: number
}

export interface SchoolExamRanksPayload {
  exam_id: string
  class_highest?: number | null
  grade_highest?: number | null
  ranks: SchoolExamRank[]
  total_ranks?: SchoolExamRank[]
  report_total?: {
    report_total_score: number | null
    report_total_max: number | null
    total_class_rank: number | null
    total_grade_rank: number | null
    total_participants: number | null
    total_class_highest: number | null
    total_grade_highest: number | null
  } | null
  missing_scopes: string[]
  disclaimer: string
}

export interface K12100CredentialsSummary {
  status: string
  username_masked: string | null
  deepseek_configured: boolean
  deepseek_masked: string | null
  message: string
}

export interface K12100SubjectResult {
  subject: SchoolSubject
  subject_label: string
  exam_id: string
  exam_title: string
  exam_date: string
  earned_points: number
  max_points: number
  confirmed_by_user: boolean
  score_status: string
  stem_mode: string
  parser_mode_used: string
  attachments_uploaded: number
  drafts_created: number
  skipped_labels: string[]
  warning: string | null
  match_state?: SchoolExamMatchState | null
  rank_ownership?: string | null
  rank_ownership_basis?: string | null
  match_confidence?: string | null
  match_reasons?: string[]
  match_candidates?: SchoolPaperMatchCandidate[]
  ranks_created?: number
  rank_issues?: { scope: string; code: string; field?: string }[]
}

export interface K12100BackfillResult {
  source_exam_title: string
  source_exam_date: string | null
  subjects: K12100SubjectResult[]
  totals: {
    subjects_processed: number
    subjects_blocked?: number
    created_exams: number
    confirmed_now: number
    locked_conflicts: number
    attachments_uploaded: number
    drafts_created: number
    ranks_created?: number
  }
  knowledge_evidence_created: number
}

export interface K12100HomeExamSummary {
  external_exam_id: string
  exam_name: string
  exam_date: string
  grade: string
  academic_year: string
  exam_type: string
  already_synced: boolean
}

export interface K12100ReportSubjectAction {
  subject: SchoolSubject
  subject_label: string
  action:
    | 'created'
    | 'updated'
    | 'filled'
    | 'unchanged'
    | 'locked_conflict'
    | 'identity_conflict'
    | 'awaiting_exam_date'
    | 'ambiguous'
    | 'skipped'
  exam_id: string
  exam_title: string
  exam_date: string
  earned_points: number | null
  max_points: number | null
  confirmed_by_user: boolean
  filled_fields: string[]
  conflict_fields: string[]
  message: string
  report_id: string
  report_title: string
  external_exam_id: string | null
  report_exam_date: string | null
  academic_year: string | null
  grade: string | null
  exam_type: string | null
}

export interface K12100ReportJobResult {
  home_exams: K12100HomeExamSummary[]
  reports: Array<{
    report_id: string
    title: string | null
    external_exam_id: string | null
    exam_date: string | null
    academic_year: string | null
    grade: string | null
    exam_type: string | null
    match_state: string
    counts: Record<string, number>
    drafts_created: number
    drafts_updated: number
    cards_synced: number
  }>
  subject_actions: K12100ReportSubjectAction[]
  totals: {
    home_exams: number
    skipped_existing: number
    downloaded: number
    reports_registered: number
    created_exams: number
    updated_exams: number
    filled_exams: number
    unchanged_exams: number
    locked_conflicts: number
    identity_conflicts: number
    awaiting_exam_date: number
    ambiguous_exams: number
    drafts_created: number
    drafts_updated: number
    auto_mapped: number
    cards_created: number
    cards_synced: number
    failures: number
  }
  failures: Array<{
    external_exam_id?: string
    exam_name?: string
    code: string
    reason: string
  }>
  knowledge_evidence_created: number
}

export interface K12100SyncJob {
  job_id: string
  kind?: 'report' | 'legacy_collect' | 'reflection'
  state: 'queued' | 'collecting' | 'backfilling' | 'completed' | 'failed'
  stage_message: string
  progress_percent?: number
  created_at: string
  updated_at: string
  exam_keyword: string | null
  confirm_total_scores: boolean
  error_code: string | null
  error_message: string | null
  result: K12100BackfillResult | null
  report_result?: K12100ReportJobResult | null
  reflection_result?: K12100ReflectionResult | null
}

export interface K12100RuntimeStatus {
  environment: string
  mode: 'host_direct' | 'isolated_import_only'
  can_run_local: boolean
  can_run_report?: boolean
  report_runner_ready?: boolean
  is_isolated: boolean
  browser_ready: boolean
  node_available: boolean
  playwright_available: boolean
  unavailable_code: string | null
  unavailable_reason: string | null
  credentials: K12100CredentialsSummary
  deepseek_configured: boolean
  active_job_id: string | null
  latest_job: K12100SyncJob | null
  recommended_cli_command: string
}

export interface K12100BackfillOptions {
  examKeyword?: string
  targetExamDate?: string
  seriesTitlePrefix?: string
  maxExams?: number
  confirmTotalScores?: boolean
  extractExistingPdfs?: boolean
  uploadMissingCards?: boolean
  replaceUnconfirmedDrafts?: boolean
  useAi?: boolean
  headless?: boolean
  archiveExamId?: string
}

export interface SchoolExamReportSubject {
  subject: string
  name: string
  score: number | null
  max_score: number | null
  class_rank: number | null
  grade_rank: number | null
  participants: number | null
  class_highest: number | null
  grade_highest: number | null
  page: number | null
}

export interface SchoolExamReportQuestion {
  subject: string
  number: string
  question_type: string | null
  difficulty: string | null
  max_score: number | null
  score: number | null
  score_rate: number | null
  page: number
}

export interface SchoolExamReport {
  id: string
  sha256: string
  filename: string
  byte_size: number
  source_ref: string
  title: string | null
  academic_year: string | null
  grade: string | null
  exam_type: string | null
  exam_sequence: number | null
  report_time: string | null
  external_exam_id?: string | null
  exam_date?: string | null
  report_total_score: number | null
  report_total_max: number | null
  total_class_rank: number | null
  total_grade_rank: number | null
  total_participants: number | null
  total_class_highest?: number | null
  total_grade_highest?: number | null
  listed_subject_score: number | null
  listed_subject_max: number | null
  scope_status: string
  pages: number
  confidence: string
  status: string
  match_state: string
  linked_exam_ids: Array<{ subject: string; exam_id: string; title: string; exam_date: string; match: string }>
  subjects: SchoolExamReportSubject[]
  questions: SchoolExamReportQuestion[]
  answer_card_pages: Record<string, number[]>
  warnings: string[]
  created_at: string | null
  updated_at: string | null
}

export interface SchoolExamReportAttachment {
  id: string
  subject: string
  page_number: number
  filename: string
  media_type: string
  byte_size: number
  rotation: number
  created_at: string | null
}

export interface SchoolExamReportScanResult {
  discovered: number
  skipped: number
  reports: SchoolExamReport[]
}

export interface SchoolExamResult {
  id: string
  status?: string
  confirmed_by_user?: boolean
  earned_points?: number
  max_points?: number
  knowledge_evidence_created: boolean
}
