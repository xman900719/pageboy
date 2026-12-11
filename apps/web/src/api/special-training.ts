export type P2Specialty = 'math_function' | 'ethics_open_book'
export type P2Stage = 'correction' | 'variation' | 'timed' | 'open_book'
export interface P2PoolItem {id: string; question_id: string; label: string; budget_seconds: number; pool: 'training' | 'reserved'; index_entry_id?: string | null}
export interface P2EthicsSteps {retrieval: string; matching: string; application: string; expression: string}
export interface P2RubricStep {id: string; requirement: string; max_points: string; omission: string; equivalent: string}
export interface P2SessionItem {
  id: string; question_version_id: string | null; stem: string; draft: string; budget_seconds: number; attempt_id: string | null;
  error_reason?: string; ethics_steps?: P2EthicsSteps; reference_answer?: string; rubric?: P2RubricStep[];
  prompts?: Partial<P2EthicsSteps>; rubric_hash?: string; scores?: Record<string, string> | null; index_entry_id?: string | null;
}
export interface P2Result {complete: boolean; earned: string | null; max_points: string | null; passed: boolean | null; message: string; missing_steps: string[]}
export interface P2Session {
  id: string; specialty: P2Specialty; stage: P2Stage; status: 'paused' | 'active' | 'sealed'; revision: number;
  used_ms: number; budget_ms: number | null; lease_until: number | null; goal_id: string | null; source_item_id: string | null;
  predecessor_id: string | null; source_question?: {exam_title?: string; stem: string | null; student_answer: string | null; question_label: string; earned_points: number; max_points: number} | null; items: P2SessionItem[]; result: P2Result | null;
}
export interface P2CreateInput {specialty: P2Specialty; stage: P2Stage; goal_id?: string | null; source_item_id?: string | null; predecessor_id?: string | null; question_version_ids: string[]}
export interface P2DraftInput {item_id: string; answer: string; expected_revision: number; error_reason?: string; ethics_steps?: P2EthicsSteps}
