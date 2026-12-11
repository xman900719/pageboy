import type {
  Subject,
  LearningSubject,
  SchoolSubject,
  SchoolArchiveSubject,
  Purpose,
} from './subjects'
import type {
  SchoolErrorCategory,
  SchoolExam,
  SchoolPaperAttachment,
  SchoolExamItem,
  SchoolCoachSession,
  StudentSchoolReflectionItem,
  StudentSchoolReflectionsPayload,
  SchoolExamItemInput,
  SchoolItemConfirmInput,
  SchoolItemConfirmBatchEntry,
  ParseDraftsResult,
  SchoolExamErrorAnalysis,
  SchoolExamDetail,
} from './school-exams'
import type {
  SchoolExamPaper,
  K12100SyncedReportSummary,
  K12100SyncReadiness,
  SchoolExamSyncCenter,
  SchoolExamScanResult,
  SchoolExamMatchResult,
  SchoolExamRank,
  SchoolExamRanksPayload,
  K12100BackfillResult,
  K12100SyncJob,
  K12100RuntimeStatus,
  K12100BackfillOptions,
  SchoolExamReport,
  SchoolExamReportAttachment,
  SchoolExamReportScanResult,
  SchoolExamResult,
} from './school-exam-sync'
import type {
  NextItem,
  PracticeSession,
  WrongQuestionSummary,
  AdminWrongDiagnosticListItem,
  AdminWrongDiagnosticDetail,
  PracticeSessionComplete,
  TutorSession,
  GrowthStatus,
  KnowledgeGraph,
  KnowledgeGameSubjectConfig,
  KnowledgeGameConfigMap,
  AttemptResult,
  ReferenceAnswer,
  SelfAssessmentResult,
  Plan,
  ProfileEntry,
  Validation,
  PoolHealth,
  AttemptRow,
  GoalResult,
} from './learning'
import type {
  RightsStatus,
  SourceReviewMeta,
  AttachmentOut,
  SourceDetail,
  QuestionVersion,
  QuestionDraftInput,
} from './question-bank'
import type {
  CurriculumClause,
  CandidateNode,
  LegacyMappingResult,
  TaxonomyRelease,
} from './curriculum'
import type {
  TextbookIndex,
  TextbookAnnotation,
  ComparisonReview,
  ComparisonWorkspace,
  GrowthObservationResponse,
} from './growth'
import type {
  P2Specialty,
  P2PoolItem,
  P2Session,
  P2CreateInput,
  P2DraftInput,
} from './special-training'

export interface Client {
  verify(): Promise<unknown>
  nextItem(subject: Subject, purpose: Purpose, knowledgeId?: string): Promise<NextItem>
  resume(subject: Subject): Promise<{ item: NextItem | null }>
  submitAttempt(input: { exposureId: string; answer: string }): Promise<AttemptResult>
  reference(attemptId: string): Promise<ReferenceAnswer>
  selfAssessment(attemptId: string, points: number): Promise<SelfAssessmentResult>
  attempts(subject: Subject): Promise<AttemptRow[]>
  profile(subject: Subject): Promise<{ knowledge: ProfileEntry[] }>
  plan(subject: Subject): Promise<Plan>
  validation(subject: Subject): Promise<Validation>
  poolHealth(subject: Subject): Promise<PoolHealth>
  setGoal(input: { subject: LearningSubject; targetPoints: number; maxPoints: number; minutesPerDay: number }): Promise<GoalResult>
  schoolExams(subject: SchoolArchiveSubject): Promise<SchoolExam[]>
  schoolExamDetail(examId: string): Promise<SchoolExamDetail>
  deleteSchoolExam(examId: string): Promise<{ deleted: boolean; id: string; items_deleted: number; attachments_deleted: number; rank_snapshots_deleted: number; papers_unlinked: number }>
  addSchoolExam(input: {
    subject: SchoolArchiveSubject
    title: string
    examDate: string
    earnedPoints: number
    maxPoints: number
    confirmedByUser: boolean
  }): Promise<SchoolExamResult>
  confirmSchoolExam(examId: string, earnedPoints: number, subject?: string): Promise<SchoolExamResult>
  uploadSchoolPaper(examId: string, file: File): Promise<SchoolPaperAttachment>
  addSchoolExamItems(examId: string, items: SchoolExamItemInput[]): Promise<{ evidence_created: number }>
  confirmSchoolExamItem(
    examId: string,
    itemId: string,
    input: number | SchoolItemConfirmInput,
  ): Promise<SchoolExamItem>
  confirmSchoolExamItemsBatch(
    examId: string,
    items: SchoolItemConfirmBatchEntry[],
  ): Promise<{ items: SchoolExamItem[]; evidence_created: number }>
  discardSchoolExamItem(
    examId: string,
    itemId: string,
  ): Promise<{ status: string; id: string; question_label: string }>
  parseSchoolExamDrafts(
    examId: string,
    input: {
      attachmentIds: string[]
      mode?: 'auto' | 'skeleton_only'
      maskStudentHeader?: boolean
      replaceUnconfirmedDrafts?: boolean
    },
  ): Promise<ParseDraftsResult>
  autoAssociateSchoolExamItems(
    examId: string,
    input?: { useAi?: boolean; overwriteExisting?: boolean },
  ): Promise<{
    updated: number
    tier1_matched: number
    tier2_ai: number
    tier3_inferred: number
    skipped_confirmed: number
  }>
  updateSchoolExamItemAnalysis(
    examId: string,
    itemId: string,
    input: { errorCategory: SchoolErrorCategory | null; errorNote: string | null },
  ): Promise<SchoolExamItem>
  returnSchoolExamItemReflection(
    examId: string,
    itemId: string,
    reason: string,
  ): Promise<SchoolExamItem>
  extractSchoolExamStems(
    examId: string,
    options?: { maskStudentHeader?: boolean; batchSize?: number },
  ): Promise<{
    requested: number
    embedded: number
    vision: number
    not_found: number
    remaining_unextracted: number
    ai_called: boolean
    ai_unavailable_reason?: string | null
  }>
  patchSchoolExamItemStem(
    examId: string,
    itemId: string,
    input: {
      stem_text?: string | null
      student_answer_text?: string | null
      correct_answer_text?: string | null
      confirm?: boolean
    },
  ): Promise<SchoolExamItem>
  confirmSchoolExamStems(examId: string): Promise<{ confirmed_count: number }>
  schoolExamReflections(subject?: SchoolSubject): Promise<StudentSchoolReflectionsPayload>
  updateSchoolExamAnswerDraft(
    itemId: string,
    input: { correct_answer_text?: string | null; action: 'save_draft' | 'verify' | 'request_manual_confirm' },
  ): Promise<{ item_id: string; correct_answer_text?: string | null; answer_states?: Record<string, unknown> }>
  diagnoseSchoolExamRubric(
    itemId: string,
    input?: { rubric_source?: 'school_official' | 'ai_derived_reflection' },
  ): Promise<{ item_id: string; reflection_rubric: NonNullable<StudentSchoolReflectionItem['reflection_rubric']> }>
  updateSchoolExamRubricDraft(
    itemId: string,
    input: {
      step_evaluations?: Array<Record<string, unknown>>
      targeted_tasks?: Array<Record<string, unknown>>
      mark_correction_completed?: boolean
    },
  ): Promise<{ item_id: string; reflection_rubric: NonNullable<StudentSchoolReflectionItem['reflection_rubric']> }>
  fetchSchoolExamItemAssetBlob(itemId: string, assetId: string): Promise<Blob>
  incrementalBackfillSchoolExam(
    examId: string,
    input: { dry_run?: boolean; bundle?: Record<string, unknown> },
  ): Promise<{
    dry_run: boolean
    exam_id: string
    matched_records: number
    filled: number
    conflicts_added: number
    skipped_unchanged: number
    scope_excluded_marked: number
  }>
  auditDuplicatesSchoolExam(
    examId: string,
    input: { dry_run?: boolean },
  ): Promise<{
    dry_run: boolean
    exam_id: string
    duplicate_candidates: number
    deleted_duplicates: number
    protected_with_valid_info: number
    parent_child_conflict_count: number
    standalone_unconfirmed_count: number
  }>
  resolveSchoolExamItemConflict(
    examId: string,
    itemId: string,
    input: { field: string; action: 'keep_existing' | 'accept_incoming'; incoming_value?: unknown },
  ): Promise<SchoolExamItem>
  submitSchoolExamReflection(
    itemId: string,
    input: { errorCategory: SchoolErrorCategory; stuckPoint: string; fixStrategy: string },
  ): Promise<StudentSchoolReflectionItem>
  getSchoolReflectionCoach(itemId: string): Promise<SchoolCoachSession>
  startSchoolReflectionCoach(itemId: string, sceneHint?: string | null): Promise<SchoolCoachSession>
  sendSchoolReflectionCoachMessage(itemId: string, content: string): Promise<SchoolCoachSession>
  summarizeSchoolReflectionCoach(itemId: string): Promise<SchoolCoachSession>
  getAdminSchoolExamItemCoach(examId: string, itemId: string): Promise<SchoolCoachSession>
  schoolExamErrorAnalysis(examId: string, subject?: SchoolSubject): Promise<SchoolExamErrorAnalysis>
  schoolExamReports(): Promise<SchoolExamReport[]>
  scanSchoolExamReports(): Promise<SchoolExamReportScanResult>
  matchSchoolExamReport(reportId: string): Promise<{ report: SchoolExamReport; match: { match_state: string; unresolved_subjects: string[]; ambiguous_subjects: string[] } }>
  confirmSchoolExamReport(reportId: string): Promise<SchoolExamReport & { ledger?: { applied_subjects: string[]; conflict_subjects: string[]; skipped_subjects: string[] } }>
  updateSchoolExamReport(reportId: string, patch: Partial<Pick<SchoolExamReport, 'title' | 'academic_year' | 'grade' | 'exam_type' | 'exam_sequence' | 'report_time'>>): Promise<SchoolExamReport>
  supplementSchoolExamReportSubject(reportId: string, payload: { subject: string; score: number; max_score: number; class_rank?: number | null; grade_rank?: number | null; participants?: number | null }): Promise<SchoolExamReport>
  generateSchoolExamReportItemDrafts(reportId: string): Promise<{ created: number; skipped: number; unmapped_subjects: string[]; auto_mapped: number }>
  aiMapSchoolExamReportItems(reportId: string): Promise<{ mapped: number; failed_subjects: string[] }>
  listSchoolExamReportAnswerCards(reportId: string): Promise<SchoolExamReportAttachment[]>
  buildSchoolExamReportAnswerCards(reportId: string, rotation: number): Promise<{ created: number; attachments: SchoolExamReportAttachment[] }>
  fetchSchoolExamReportAnswerCardImage(reportId: string, attachmentId: string): Promise<Blob>
  k12100SyncStatus(): Promise<K12100RuntimeStatus>
  schoolExamSyncCenter(examId?: string): Promise<SchoolExamSyncCenter>
  scanSchoolExamPapers(options?: { applyImports?: boolean; examId?: string }): Promise<SchoolExamScanResult>
  acquireSchoolExamPapers(): Promise<{ source_adapter: string[]; acquired_count: number; files: string[] }>
  matchSchoolExamPaper(
    paperId: string,
    input?: { examId?: string; confirmedByHuman?: boolean },
  ): Promise<{ paper: SchoolExamPaper; match?: SchoolExamMatchResult }>
  importSchoolExamPaper(paperId: string): Promise<{
    already_imported: boolean
    paper: SchoolExamPaper
    attachment_created: boolean
    attachment?: SchoolPaperAttachment
    metadata_updates?: string[]
  }>
  rejectSchoolExamPaper(paperId: string): Promise<{ paper: SchoolExamPaper }>
  schoolExamRanks(examId: string): Promise<SchoolExamRanksPayload>
  confirmSchoolExamRank(examId: string, rankId: string): Promise<SchoolExamRank>
  startK12100ReflectionJob(examId: string): Promise<K12100SyncJob>
  startK12100SyncJob(options?: K12100BackfillOptions): Promise<K12100SyncJob>
  startK12100ReportJob(options?: { maxExams?: number; headless?: boolean; archiveExamId?: string }): Promise<K12100SyncJob>
  hydrateK12100LocalReports(): Promise<{
    deduped_reports: number
    reparsed_reports: number
    ranks_synced: number
    cards_synced: number
    drafts_created: number
    synced_reports: K12100SyncedReportSummary[]
    sync_readiness?: K12100SyncReadiness
  }>
  collectSchoolExamPaper(
    paperId: string,
    options?: {
      useAi?: boolean
      extractExistingPdfs?: boolean
      uploadMissingCards?: boolean
      replaceUnconfirmedDrafts?: boolean
      headless?: boolean
    },
  ): Promise<K12100SyncJob>
  k12100SyncJob(jobId: string): Promise<K12100SyncJob>
  importK12100Bundle(
    bundle: Record<string, unknown>,
    options?: Omit<K12100BackfillOptions, 'headless'>,
  ): Promise<K12100BackfillResult>
  fetchAttachment(attachmentId: string): Promise<Blob>

  adminSources(): Promise<SourceDetail[]>
  addSource(input: { title: string; subject: Subject; rightsStatus: RightsStatus }): Promise<{ id: string; status: string }>
  reviewSource(sourceId: string, review: SourceReviewMeta): Promise<unknown>
  uploadAttachment(sourceId: string, file: File): Promise<AttachmentOut>
  parseAttachment(attachmentId: string): Promise<AttachmentOut>
  confirmImport(attachmentId: string, questions: QuestionDraftInput[]): Promise<AttachmentOut>
  sourceQuestions(sourceId: string): Promise<QuestionVersion[]>
  reviewQuestion(versionId: string): Promise<unknown>
  publishQuestion(versionId: string): Promise<unknown>

  adminKnowledgeClauses(subject?: string, domain?: string): Promise<CurriculumClause[]>
  adminKnowledgeCandidates(subject?: Subject): Promise<CandidateNode[]>
  adminSeedCandidates(subject?: Subject): Promise<{ subject: Subject; seeded_count: number; total_nodes: number }>
  adminKnowledgeLegacyMapping(subject?: Subject): Promise<LegacyMappingResult>
  adminReviewNode(nodeId: string, review: { reviewer_id: string; review_status: 'approved' | 'rejected'; review_opinion: string }): Promise<unknown>
  adminBatchReviewNodes(items: { node_id: string; reviewer_id: string; review_status: 'approved' | 'rejected'; review_opinion: string }[]): Promise<{ reviewed_count: number }>
  adminPublishRelease(release: { subject: Subject; release_version: string; published_by: string; summary?: string }): Promise<unknown>
  adminKnowledgeReleases(subject?: Subject): Promise<TaxonomyRelease[]>
  adminP2Questions(params?: { specialty?: P2Specialty; pool?: 'training' | 'reserved'; status?: 'draft' | 'reviewed' | 'published' }): Promise<{ items: { id: string; question_id: string; source_document_id: string; subject: string; version: number; status: 'draft' | 'reviewed' | 'published'; stem: string; max_points: number; specialty: P2Specialty; pool: 'training' | 'reserved'; budget_seconds: number | null; reviewed_by_human: boolean; review_count: number }[] }>
  adminP2Review(versionId: string): Promise<{ status: string }>
  adminP2Publish(versionId: string): Promise<{ status: string }>
  adminTextbookIndex(): Promise<TextbookIndex>

  p2Pool(specialty: P2Specialty): Promise<P2PoolItem[]>
  p2Sessions(subject: 'math' | 'ethics'): Promise<P2Session[]>
  p2Session(id: string): Promise<P2Session>
  p2Create(input: P2CreateInput): Promise<P2Session>
  p2Action(id: string, action: 'resume' | 'renew' | 'pause' | 'seal', revision: number): Promise<P2Session>
  p2Draft(id: string, input: P2DraftInput): Promise<P2Session>
  p2SelfCheck(id: string, input: {item_id: string; scores: Record<string, string>; rubric_hash: string}): Promise<P2Session>
  createPracticeSession(input: { subject: Subject; targetCount?: number; purpose?: Purpose; focusKnowledgeCode?: string | null; goalId?: string | null; sourceItemIds?: string[]; specialty?: P2Specialty }): Promise<PracticeSession>
  getPracticeSession(sessionId: string): Promise<PracticeSession>
  nextPracticeSessionItem(sessionId: string): Promise<PracticeSession>
  completePracticeSession(sessionId: string): Promise<PracticeSessionComplete>
  wrongAttempts(subject: Subject, limit?: number): Promise<WrongQuestionSummary[]>
  getTutorForAttempt(attemptId: string): Promise<TutorSession>
  startTutorForAttempt(attemptId: string): Promise<TutorSession>
  sendTutorMessage(tutorSessionId: string, content: string): Promise<TutorSession>
  adminComparisons(): Promise<ComparisonWorkspace>
  reviewComparison(input: ComparisonReview): Promise<{id: string}>
  studentGrowthObservations(subject: LearningSubject): Promise<GrowthObservationResponse>
  textbookIndex(): Promise<TextbookIndex>
  annotations(): Promise<{annotations: TextbookAnnotation[]}>
  saveAnnotation(id: string, input: {search_terms: string[]; confusion: string; reminder: string; expected_updated_at?: string | null}): Promise<TextbookAnnotation>
  growthStatus(subject: LearningSubject): Promise<GrowthStatus>
  knowledgeGraph(subject: Subject): Promise<KnowledgeGraph>
  knowledgeGameConfig(): Promise<KnowledgeGameConfigMap>
  adminKnowledgeGameConfig(): Promise<KnowledgeGameConfigMap>
  adminUpdateKnowledgeGameConfig(
    subject: Subject,
    input: {
      alchemy_enabled: boolean
      expedition_enabled: boolean
      initial_shields: 1 | 2 | 3
      prioritize_weak: boolean
      practice_gate: 'recommended' | 'required'
      increment_reset_epoch?: boolean
    },
  ): Promise<KnowledgeGameSubjectConfig>
  adminWrongDiagnostics(subject: Subject, limit?: number): Promise<AdminWrongDiagnosticListItem[]>
  adminWrongDiagnosticDetail(attemptId: string): Promise<AdminWrongDiagnosticDetail>
  adminAnalyzeWrongDiagnostic(attemptId: string): Promise<AdminWrongDiagnosticDetail>
  adminSelectWrongDiagnosticSolution(
    attemptId: string,
    payload: { optionId: 'opt_1' | 'opt_2' | 'opt_3'; adminNote?: string | null }
  ): Promise<AdminWrongDiagnosticDetail>
}
