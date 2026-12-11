import type {
  Subject,
  LearningSubject,
  Kind,
  Purpose,
  GapType,
} from './subjects'

export interface NextItem {
  exposure_id: string
  question_version_id: string
  purpose: Purpose
  unseen_at_exposure: boolean
  stem: string
  kind: Kind
  group_context: string | null
  media_attachment_id: string | null
  options: string[]
  max_points: number
  subject: Subject
  selection_reason?: string | null
  knowledge_titles?: string[]
}

export interface PracticeSessionItemPlan {
  seq: number
  question_version_id: string
  selection_reason: string
  focus_knowledge_codes: string[]
  answered: boolean
  attempt_id: string | null
  earned_points: number | null
  max_points: number
}

export interface PracticeSession {
  id: string
  subject: Subject
  purpose: Purpose
  status: 'active' | 'in_progress' | 'completed'
  target_count: number
  total_items: number
  completed_count: number
  focus_knowledge_code?: string | null
  composition_summary: Record<string, number>
  items: PracticeSessionItemPlan[]
  current_item: NextItem | null
}

export interface WrongQuestionSummary {
  attempt_id: string
  question_version_id: string
  subject: Subject
  stem: string
  kind: Kind
  options: string[]
  student_answer: string
  correct_answer?: string | null
  earned_points: number | null
  max_points: number
  selection_reason?: string | null
  knowledge_codes: string[]
  knowledge_titles: string[]
  tutor_session_id?: string | null
  adopted_solution?: AdoptedSolution | null
  created_at?: string | null
}

export interface AdoptedSolution {
  option_id: string
  title: string
  approach_focus: string
  action_steps: string[]
  admin_note?: string | null
  selected_at?: string | null
}

export type CognitiveGapType =
  | 'concept_confusion'
  | 'condition_omission'
  | 'method_misuse'
  | 'reasoning_break'
  | 'calculation_slip'

export interface DiagnosisSolutionOption {
  option_id: 'opt_1' | 'opt_2' | 'opt_3'
  title: string
  approach_focus: string
  rationale: string
  action_steps: string[]
}

export interface AdminErrorDiagnosis {
  id: string
  attempt_id: string
  tutor_session_id?: string | null
  root_cause_summary: string
  cognitive_gap_type: CognitiveGapType
  evidence_from_dialogue: string
  solutions: DiagnosisSolutionOption[]
  selected_option_id?: 'opt_1' | 'opt_2' | 'opt_3' | null
  admin_note?: string | null
  model_used?: string | null
  created_at: string
  updated_at: string
  selected_at?: string | null
}

export interface AdminWrongDiagnosticListItem {
  attempt_id: string
  question_version_id: string
  subject: Subject
  stem_excerpt: string
  kind: Kind
  options?: string[]
  correct_answer?: string
  student_answer: string
  earned_points: number | null
  max_points: number
  knowledge_codes: string[]
  knowledge_titles: string[]
  tutor_session_id?: string | null
  tutor_turn_count: number
  has_diagnosis: boolean
  selected_option_id?: string | null
  selected_solution_title?: string | null
  cognitive_gap_type?: string | null
  created_at: string
}

export interface AdminWrongDiagnosticDetail {
  attempt_id: string
  question_version_id: string
  subject: Subject
  stem: string
  kind: Kind
  options: string[]
  correct_answer: string
  student_answer: string
  earned_points: number | null
  max_points: number
  knowledge_codes: string[]
  knowledge_titles: string[]
  tutor_session_id?: string | null
  tutor_turns: TutorTurn[]
  diagnosis?: AdminErrorDiagnosis | null
  created_at: string
}

export interface PracticeSessionComplete {
  session_id: string
  status: 'completed'
  answered_count: number
  correct_count: number
  wrong_count: number
  subjective_count: number
  wrong_items: WrongQuestionSummary[]
}

export interface TutorTurn {
  id: string
  turn_index: number
  role: 'assistant' | 'user'
  content: string
  sanitized_guard_triggered: boolean
  created_at: string
}

export interface TutorSession {
  started: boolean
  id?: string | null
  attempt_id: string
  status?: string | null
  model_name?: string | null
  stem?: string | null
  student_answer?: string | null
  knowledge_titles: string[]
  turns: TutorTurn[]
}

export type MasteryStatus = 'mastered' | 'weak' | 'insufficient' | 'untested'

export interface KnowledgeMasteryItem {
  code: string
  name: string
  domain?: string | null
  parent_code?: string | null
  level: number
  description?: string | null
  is_leaf: boolean
  sample_size: number
  observed_rate: number | null
  mastery_status: MasteryStatus
}

export interface DomainRadarItem {
  domain_code: string
  domain_name: string
  total_topics: number
  tested_topics: number
  mastered_count: number
  weak_count: number
  insufficient_count: number
  untested_count: number
  observed_rate: number | null
}

export interface GrowthStatus {
  subject: LearningSubject
  school_exams?: GrowthExam[]
  opportunities?: GrowthOpportunity[]
  progress_records?: GrowthComparison[]
  evidence_gaps?: string[]
  model_version: string
  release_version?: string | null
  planning_threshold: number
  knowledge_status?: 'mapping_pending' | 'no_evidence' | 'available'
  summary_counts: Record<string, number> | null
  strengths: KnowledgeMasteryItem[]
  weaknesses: KnowledgeMasteryItem[]
  developing: KnowledgeMasteryItem[]
  untested_highlights: KnowledgeMasteryItem[]
  domain_radar: DomainRadarItem[]
  recent_wrong_count: number
  current_goal?: {
    id?: string
    version: number
    target_points: number
    max_points: number
    minutes_per_day: number
  } | null
  disclaimer: string
}

export interface KnowledgeEdge {
  source: string
  target: string
  relation: string
  edge_type: 'hierarchy' | 'prerequisite'
}

export interface KnowledgeGraph {
  subject: Subject
  release_version?: string | null
  model_version: string
  summary_counts: Record<string, number>
  nodes: KnowledgeMasteryItem[]
  edges: KnowledgeEdge[]
}

export interface KnowledgeGameSubjectConfig {
  subject: Subject
  alchemy_enabled: boolean
  expedition_enabled: boolean
  initial_shields: 1 | 2 | 3
  prioritize_weak: boolean
  practice_gate: 'recommended' | 'required'
  reset_epoch: number
  updated_at?: string | null
}

export interface KnowledgeGameConfigMap {
  subjects: Record<Subject, KnowledgeGameSubjectConfig>
}

export interface AttemptResult {
  id: string
  status: 'recorded' | 'already_recorded'
  earned_points: number | null
  max_points: number
  scoring_origin: 'reviewed_answer_key' | 'ungraded_subjective'
  evaluation_valid_unseen?: boolean
}

export interface ReferenceAnswer {
  reference_answer: string
  max_points: number
}

export interface SelfAssessmentResult {
  id: string
  attempt_id: string
  self_earned_points: number
  max_points: number
  scoring_origin: string
}

export interface PlanStep {
  topic: string
  gap_type: GapType
  action: string
  reason: string
  advice?: string
  priority: number
  observed_rate?: number
}

export interface Plan {
  subject: Subject
  goal_version: number
  model_version: string
  target_mapping_status: string
  planning_threshold: number
  minutes_per_day: number
  steps: PlanStep[]
  disclaimer: string
}

export interface ProfileEntry {
  topic: string
  status?: string
  sample_size: number
  observed_rate?: number
  score_rate?: number
  evidence_status?: string
  advice?: string
}

export type ValidationVerdict = 'CANNOT_COMPARE' | 'IMPROVED_ON_COMPARABLE_SCOPE' | 'NO_OBSERVED_IMPROVEMENT'

export interface KnowledgeComparison {
  topic: string
  verdict: 'improved' | 'no_improvement' | 'cannot_compare'
  baseline_rate?: number
  retest_rate?: number
  baseline_items: number
  retest_items: number
  reason?: string
}

export interface Validation {
  subject: Subject
  model_version: string
  verdict: ValidationVerdict
  comparable: boolean
  knowledge: KnowledgeComparison[]
  disclaimer: string
}

export interface PoolHealthKnowledge {
  knowledge_id: string
  published: number
  unseen_for_evaluation: number
  exposed: number
}

export interface PoolHealth {
  subject: Subject
  model_version: string
  knowledge: PoolHealthKnowledge[]
  questions_published: number
  questions_unseen_for_evaluation: number
  evaluation_available: boolean
  disclaimer: string
}

export interface AttemptRow {
  id: string
  question_version_id: string
  purpose: Purpose
  kind: Kind
  answer: string
  earned_points: number | null
  max_points: number
  scoring_origin: string
  hints_used: boolean
  self_assessment: { id: string; self_earned_points: number; max_points: number; scoring_origin: string } | null
  created_at: string
}

export interface GoalResult {
  id: string
  version: number
  status: string
}

export interface GrowthExam { exam_id: string; title: string; exam_date: string; earned_points: number | null; max_points: number | null; confirmed_by_user: boolean; missing_reason: string | null }
export interface GrowthOpportunity { practice_knowledge_code?: string | null; knowledge_id: string; knowledge_name: string; exam_count: number; sample_count: number; reason: string; records: { exam_id: string; item_id: string; exam_date: string; earned_points: number; max_points: number; question_label: string }[] }
export interface GrowthComparison { id: string; previous: {exam_date: string; earned_points: number; max_points: number}; later: {exam_date: string; earned_points: number; max_points: number}; basis: Record<string, {evidence: string; confirmed: boolean}>; change: string }
