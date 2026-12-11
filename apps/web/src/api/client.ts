import type { Subject } from './subjects'
import type {
  SchoolExam,
  SchoolPaperAttachment,
  SchoolExamItem,
  SchoolCoachSession,
  StudentSchoolReflectionItem,
  StudentSchoolReflectionsPayload,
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
import type { AttachmentOut, SourceDetail, QuestionVersion } from './question-bank'
import type {
  CurriculumClause,
  CandidateNode,
  LegacyMappingResult,
  TaxonomyRelease,
} from './curriculum'
import { ApiError } from './errors'
import type {
  TextbookIndex,
  TextbookAnnotation,
  ComparisonWorkspace,
  GrowthObservationResponse,
} from './growth'
import type { P2PoolItem, P2Session } from './special-training'
import type { Client } from './client-contract'

export function createClient(token: string, role: 'student' | 'admin' = 'student'): Client {

  const request = async (path: string, init: RequestInit = {}): Promise<unknown> => {
    const res = await fetch(path, {
      ...init,
      headers: { Authorization: `Bearer ${token}`, ...(init.headers as Record<string, string>) },
    })
    const text = await res.text()
    let payload: unknown
    try {
      payload = text ? JSON.parse(text) : null
    } catch {
      payload = null
    }
    if (!res.ok) {
      const detail =
        payload !== null && typeof payload === 'object' && 'detail' in payload && typeof (payload as { detail: unknown }).detail === 'string'
          ? (payload as { detail: string }).detail
          : `HTTP ${res.status}`
      throw new ApiError(res.status, detail)
    }
    return payload
  }
  const call = async <T>(path: string, method = 'GET', body?: unknown): Promise<T> =>
    request(path, {
      method,
      ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    }) as Promise<T>

  return {
    verify: () => call<unknown>(role === 'admin' ? '/api/admin/verify' : '/api/student/verify'),
    nextItem: (subject, purpose, knowledgeId) =>
      call<NextItem>(`/api/practice/next?subject=${subject}&purpose=${purpose}${knowledgeId ? `&knowledge_id=${encodeURIComponent(knowledgeId)}` : ''}`),
    resume: subject => call<{ item: NextItem | null }>(`/api/practice/resume?subject=${subject}`),
    submitAttempt: ({ exposureId, answer }) =>
      call<AttemptResult>('/api/practice/attempts', 'POST', {
        client_attempt_id: crypto.randomUUID(),
        exposure_id: exposureId,
        answer,
        hints_used: false,
      }),
    reference: attemptId => call<ReferenceAnswer>(`/api/practice/attempts/${attemptId}/reference`),
    selfAssessment: (attemptId, points) =>
      call<SelfAssessmentResult>(`/api/practice/attempts/${attemptId}/self-assessment`, 'POST', { self_earned_points: points }),
    attempts: subject => call<AttemptRow[]>(`/api/practice/attempts?subject=${subject}`),
    profile: subject => call<{ knowledge: ProfileEntry[] }>(`/api/guidance/profile?subject=${subject}`),
    plan: subject => call<Plan>(`/api/guidance/plan?subject=${subject}`),
    validation: subject => call<Validation>(`/api/guidance/validation?subject=${subject}`),
    poolHealth: subject => call<PoolHealth>(`/api/guidance/pool-health?subject=${subject}`),
    setGoal: ({ subject, targetPoints, maxPoints, minutesPerDay }) =>
      call<GoalResult>('/api/goals', 'POST', { subject, target_points: targetPoints, max_points: maxPoints, minutes_per_day: minutesPerDay }),
    schoolExams: subject => call<SchoolExam[]>(`/api/school-exams?subject=${subject}`),
    schoolExamDetail: examId => call<SchoolExamDetail>(`/api/school-exams/${encodeURIComponent(examId)}`),
    deleteSchoolExam: examId =>
      call<{ deleted: boolean; id: string; items_deleted: number; attachments_deleted: number; rank_snapshots_deleted: number; papers_unlinked: number }>(
        `/api/school-exams/${encodeURIComponent(examId)}?confirm=true`,
        'DELETE',
      ),
    addSchoolExam: ({ subject, title, examDate, earnedPoints, maxPoints, confirmedByUser }) =>
      call<SchoolExamResult>('/api/school-exams', 'POST', {
        subject,
        title,
        exam_date: examDate,
        earned_points: earnedPoints,
        max_points: maxPoints,
        confirmed_by_user: confirmedByUser,
      }),
    confirmSchoolExam: (examId, earnedPoints, subject) =>
      call<SchoolExamResult>(`/api/school-exams/${encodeURIComponent(examId)}/confirm`, 'POST', {
        confirmed_by_user: true,
        earned_points: earnedPoints,
        ...(subject ? { subject } : {}),
      }),

    uploadSchoolPaper: (examId, file) =>
      request(`/api/school-exams/${encodeURIComponent(examId)}/paper?filename=${encodeURIComponent(file.name)}`, {
        method: 'POST',
        headers: { 'Content-Type': file.type },
        body: file,
      }) as Promise<SchoolPaperAttachment>,
    addSchoolExamItems: (examId, items) =>
      call<{ evidence_created: number }>(`/api/school-exams/${encodeURIComponent(examId)}/items`, 'POST', { items }),
    confirmSchoolExamItem: (examId, itemId, input) => {
      const norm = typeof input === 'number' ? { earnedPoints: input } : input
      const body: Record<string, unknown> = {
        confirmed_by_human: true,
        earned_points: norm.earnedPoints,
      }
      if (norm.maxPoints !== undefined) body.max_points = norm.maxPoints
      if (norm.knowledgeId !== undefined) body.knowledge_id = norm.knowledgeId
      if ('errorCategory' in norm) body.error_category = norm.errorCategory ?? null
      if ('errorNote' in norm) body.error_note = norm.errorNote ?? null
      return call<SchoolExamItem>(
        `/api/school-exams/${encodeURIComponent(examId)}/items/${encodeURIComponent(itemId)}/confirm`,
        'POST',
        body,
      )
    },
    confirmSchoolExamItemsBatch: (examId, items) =>
      call<{ items: SchoolExamItem[]; evidence_created: number }>(
        `/api/school-exams/${encodeURIComponent(examId)}/items/confirm-batch`,
        'POST',
        {
          items: items.map(it => ({
            item_id: it.itemId,
            confirmed_by_human: true,
            earned_points: it.earnedPoints,
            ...(it.maxPoints !== undefined ? { max_points: it.maxPoints } : {}),
            ...(it.knowledgeId !== undefined ? { knowledge_id: it.knowledgeId } : {}),
            ...('errorCategory' in it ? { error_category: it.errorCategory ?? null } : {}),
            ...('errorNote' in it ? { error_note: it.errorNote ?? null } : {}),
          })),
        },
      ),
    discardSchoolExamItem: (examId, itemId) =>
      call<{ status: string; id: string; question_label: string }>(
        `/api/school-exams/${encodeURIComponent(examId)}/items/${encodeURIComponent(itemId)}/discard`,
        'POST',
      ),
    parseSchoolExamDrafts: (examId, { attachmentIds, mode = 'auto', maskStudentHeader = true, replaceUnconfirmedDrafts = false }) =>
      call<ParseDraftsResult>(`/api/school-exams/${encodeURIComponent(examId)}/parse-drafts`, 'POST', {
        attachment_ids: attachmentIds,
        mode,
        mask_student_header: maskStudentHeader,
        replace_unconfirmed_drafts: replaceUnconfirmedDrafts,
      }),
    autoAssociateSchoolExamItems: (examId, input = {}) =>
      call<{
        updated: number
        tier1_matched: number
        tier2_ai: number
        tier3_inferred: number
        skipped_confirmed: number
      }>(`/api/school-exams/${encodeURIComponent(examId)}/items/auto-associate`, 'POST', {
        use_ai: input.useAi ?? true,
        overwrite_existing: input.overwriteExisting ?? false,
      }),
    updateSchoolExamItemAnalysis: (examId, itemId, { errorCategory, errorNote }) =>
      call<SchoolExamItem>(
        `/api/school-exams/${encodeURIComponent(examId)}/items/${encodeURIComponent(itemId)}/analysis`,
        'POST',
        { error_category: errorCategory, error_note: errorNote },
      ),
    returnSchoolExamItemReflection: (examId, itemId, reason) =>
      call<SchoolExamItem>(
        `/api/school-exams/${encodeURIComponent(examId)}/items/${encodeURIComponent(itemId)}/return-reflection`,
        'POST',
        { reason },
      ),
    extractSchoolExamStems: (examId, options) =>
      call(`/api/school-exams/${encodeURIComponent(examId)}/extract-stems`, 'POST', {
        mask_student_header: options?.maskStudentHeader ?? true,
        batch_size: options?.batchSize ?? 3,
      }),
    patchSchoolExamItemStem: (examId, itemId, input) =>
      call<SchoolExamItem>(
        `/api/school-exams/${encodeURIComponent(examId)}/items/${encodeURIComponent(itemId)}/stem`,
        'PATCH',
        input,
      ),
    confirmSchoolExamStems: examId =>
      call<{ confirmed_count: number }>(
        `/api/school-exams/${encodeURIComponent(examId)}/confirm-stems`,
        'POST',
      ),
    schoolExamReflections: subject =>
      call<StudentSchoolReflectionsPayload>(
        subject
          ? `/api/student/school-exam-reflections?subject=${encodeURIComponent(subject)}`
          : '/api/student/school-exam-reflections',
      ),
    updateSchoolExamAnswerDraft: (itemId, input) =>
      call(`/api/student/school-exam-reflections/${encodeURIComponent(itemId)}/answer-draft`, 'PUT', input),
    diagnoseSchoolExamRubric: (itemId, input = {}) =>
      call(`/api/student/school-exam-reflections/${encodeURIComponent(itemId)}/rubric-diagnose`, 'POST', input),
    updateSchoolExamRubricDraft: (itemId, input) =>
      call(`/api/student/school-exam-reflections/${encodeURIComponent(itemId)}/rubric-draft`, 'PUT', input),
    fetchSchoolExamItemAssetBlob: async (itemId, assetId) => {
      const res = await fetch(
        `/api/student/school-exam-reflections/${encodeURIComponent(itemId)}/assets/${encodeURIComponent(assetId)}`,
        { headers: { Authorization: `Bearer ${token}` }, cache: 'no-store' },
      )
      if (!res.ok) throw new Error(`HTTP_${res.status}`)
      return res.blob()
    },
    incrementalBackfillSchoolExam: (examId, input) =>
      call(`/api/school-exams/${encodeURIComponent(examId)}/incremental-backfill`, 'POST', input),
    auditDuplicatesSchoolExam: (examId, input) =>
      call(`/api/school-exams/${encodeURIComponent(examId)}/audit-duplicates`, 'POST', input),
    resolveSchoolExamItemConflict: (examId, itemId, input) =>
      call(`/api/school-exams/${encodeURIComponent(examId)}/items/${encodeURIComponent(itemId)}/resolve-conflict`, 'POST', input),
    submitSchoolExamReflection: (itemId, { errorCategory, stuckPoint, fixStrategy }) =>
      call<StudentSchoolReflectionItem>(
        `/api/student/school-exam-reflections/${encodeURIComponent(itemId)}`,
        'POST',
        {
          error_category: errorCategory,
          stuck_point: stuckPoint,
          fix_strategy: fixStrategy,
        },
      ),
    getSchoolReflectionCoach: itemId =>
      call<SchoolCoachSession>(`/api/student/school-exam-reflections/${encodeURIComponent(itemId)}/coach`),
    startSchoolReflectionCoach: (itemId, sceneHint) =>
      call<SchoolCoachSession>(
        `/api/student/school-exam-reflections/${encodeURIComponent(itemId)}/coach/start`,
        'POST',
        sceneHint ? { scene_hint: sceneHint } : {},
      ),
    sendSchoolReflectionCoachMessage: (itemId, content) =>
      call<SchoolCoachSession>(
        `/api/student/school-exam-reflections/${encodeURIComponent(itemId)}/coach/message`,
        'POST',
        { content },
      ),
    summarizeSchoolReflectionCoach: itemId =>
      call<SchoolCoachSession>(
        `/api/student/school-exam-reflections/${encodeURIComponent(itemId)}/coach/summarize`,
        'POST',
      ),
    getAdminSchoolExamItemCoach: (examId, itemId) =>
      call<SchoolCoachSession>(
        `/api/school-exams/${encodeURIComponent(examId)}/items/${encodeURIComponent(itemId)}/coach`,
      ),
    schoolExamErrorAnalysis: (examId, subject) =>
      call<SchoolExamErrorAnalysis>(
        `/api/school-exams/${encodeURIComponent(examId)}/error-analysis${subject ? `?subject=${encodeURIComponent(subject)}` : ''}`,
      ),
    schoolExamReports: () => call<SchoolExamReport[]>('/api/school-exams/reports'),
    scanSchoolExamReports: () => call<SchoolExamReportScanResult>('/api/school-exams/reports/scan', 'POST', {}),
    matchSchoolExamReport: reportId =>
      call<{ report: SchoolExamReport; match: { match_state: string; unresolved_subjects: string[]; ambiguous_subjects: string[] } }>(
        `/api/school-exams/reports/${encodeURIComponent(reportId)}/match`,
        'POST',
        {},
      ),
    confirmSchoolExamReport: reportId =>
      call<SchoolExamReport & { ledger?: { applied_subjects: string[]; conflict_subjects: string[]; skipped_subjects: string[] } }>(
        `/api/school-exams/reports/${encodeURIComponent(reportId)}/confirm`,
        'POST',
        { confirmed: true },
      ),
    updateSchoolExamReport: (reportId, patch) =>
      call<SchoolExamReport>(`/api/school-exams/reports/${encodeURIComponent(reportId)}`, 'PATCH', patch),
    supplementSchoolExamReportSubject: (reportId, payload) =>
      call<SchoolExamReport>(`/api/school-exams/reports/${encodeURIComponent(reportId)}/subjects`, 'POST', payload),
    generateSchoolExamReportItemDrafts: reportId =>
      call<{ created: number; skipped: number; unmapped_subjects: string[]; auto_mapped: number }>(
        `/api/school-exams/reports/${encodeURIComponent(reportId)}/items/drafts`,
        'POST',
        {},
      ),
    aiMapSchoolExamReportItems: reportId =>
      call<{ mapped: number; failed_subjects: string[] }>(
        `/api/school-exams/reports/${encodeURIComponent(reportId)}/items/ai-map`,
        'POST',
        {},
      ),
    listSchoolExamReportAnswerCards: reportId =>
      call<SchoolExamReportAttachment[]>(`/api/school-exams/reports/${encodeURIComponent(reportId)}/answer-cards`),
    buildSchoolExamReportAnswerCards: (reportId, rotation) =>
      call<{ created: number; attachments: SchoolExamReportAttachment[] }>(
        `/api/school-exams/reports/${encodeURIComponent(reportId)}/answer-cards?rotation=${rotation}`,
        'POST',
        {},
      ),
    fetchSchoolExamReportAnswerCardImage: async (reportId, attachmentId) => {
      const res = await fetch(
        `/api/school-exams/reports/${encodeURIComponent(reportId)}/answer-cards/${encodeURIComponent(attachmentId)}/image`,
        { headers: { Authorization: `Bearer ${token}` }, cache: 'no-store' },
      )
      if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`)
      return res.blob()
    },
    k12100SyncStatus: () => call<K12100RuntimeStatus>('/api/school-exams/k12100-sync/status'),
    schoolExamSyncCenter: examId =>
      call<SchoolExamSyncCenter>(
        examId ? `/api/school-exams/sync-center?exam_id=${encodeURIComponent(examId)}` : '/api/school-exams/sync-center',
      ),
    scanSchoolExamPapers: options =>
      call<SchoolExamScanResult>('/api/school-exams/pipeline/scan', 'POST', {
        apply_imports: options?.applyImports ?? false,
        ...(options?.examId ? { exam_id: options.examId } : {}),
      }),
    acquireSchoolExamPapers: () =>
      call<{ source_adapter: string[]; acquired_count: number; files: string[] }>(
        '/api/school-exams/pipeline/acquire',
        'POST',
        {},
      ),
    matchSchoolExamPaper: (paperId, input = {}) =>
      call<{ paper: SchoolExamPaper; match?: SchoolExamMatchResult }>(
        `/api/school-exams/pipeline/papers/${encodeURIComponent(paperId)}/match`,
        'POST',
        {
          ...(input.examId ? { exam_id: input.examId } : {}),
          confirmed_by_human: input.confirmedByHuman ?? false,
        },
      ),
    importSchoolExamPaper: paperId =>
      call<{
        already_imported: boolean
        paper: SchoolExamPaper
        attachment_created: boolean
        attachment?: SchoolPaperAttachment
        metadata_updates?: string[]
      }>(`/api/school-exams/pipeline/papers/${encodeURIComponent(paperId)}/import`, 'POST'),
    rejectSchoolExamPaper: paperId =>
      call<{ paper: SchoolExamPaper }>(
        `/api/school-exams/pipeline/papers/${encodeURIComponent(paperId)}/reject`,
        'POST',
      ),
    schoolExamRanks: examId =>
      call<SchoolExamRanksPayload>(`/api/school-exams/${encodeURIComponent(examId)}/ranks`),
    confirmSchoolExamRank: (examId, rankId) =>
      call<SchoolExamRank>(
        `/api/school-exams/${encodeURIComponent(examId)}/ranks/${encodeURIComponent(rankId)}/confirm`,
        'POST',
        { confirmed_by_human: true },
      ),
    collectSchoolExamPaper: (paperId, options = {}) =>
      call<K12100SyncJob>(
        `/api/school-exams/pipeline/papers/${encodeURIComponent(paperId)}/collect`,
        'POST',
        {
          use_ai: options.useAi ?? true,
          extract_existing_pdfs: options.extractExistingPdfs ?? true,
          upload_missing_cards: options.uploadMissingCards ?? true,
          replace_unconfirmed_drafts: options.replaceUnconfirmedDrafts ?? true,
          headless: options.headless ?? false,
        },
      ),
    startK12100SyncJob: (options = {}) =>
      call<K12100SyncJob>('/api/school-exams/k12100-sync/jobs', 'POST', {
        ...(options.examKeyword ? { exam_keyword: options.examKeyword } : {}),
        ...(options.targetExamDate ? { target_exam_date: options.targetExamDate } : {}),
        ...(options.seriesTitlePrefix ? { series_title_prefix: options.seriesTitlePrefix } : {}),
        max_exams: options.maxExams ?? 1,
        confirm_total_scores: options.confirmTotalScores ?? false,
        extract_existing_pdfs: options.extractExistingPdfs ?? true,
        upload_missing_cards: options.uploadMissingCards ?? true,
        replace_unconfirmed_drafts: options.replaceUnconfirmedDrafts ?? true,
        use_ai: options.useAi ?? true,
        headless: options.headless ?? true,
        ...(options.archiveExamId ? { archive_exam_id: options.archiveExamId } : {}),
      }),
    startK12100ReflectionJob: examId =>
      call<K12100SyncJob>(`/api/school-exams/${encodeURIComponent(examId)}/reflection-sync`, 'POST'),
    startK12100ReportJob: (options = {}) =>
      call<K12100SyncJob>('/api/school-exams/k12100-sync/report-jobs', 'POST', {
        max_exams: options.maxExams ?? 3,
        headless: options.headless ?? false,
        ...(options.archiveExamId ? { archive_exam_id: options.archiveExamId } : {}),
      }),
    hydrateK12100LocalReports: () =>
      call<{
        deduped_reports: number
        reparsed_reports: number
        ranks_synced: number
        cards_synced: number
        drafts_created: number
        synced_reports: K12100SyncedReportSummary[]
        sync_readiness?: K12100SyncReadiness
      }>('/api/school-exams/k12100-sync/hydrate-local', 'POST'),
    k12100SyncJob: jobId => call<K12100SyncJob>(`/api/school-exams/k12100-sync/jobs/${encodeURIComponent(jobId)}`),
    importK12100Bundle: (bundle, options = {}) =>
      call<K12100BackfillResult>('/api/school-exams/k12100-sync/import-bundle', 'POST', {
        bundle,
        ...(options.examKeyword ? { exam_keyword: options.examKeyword } : {}),
        ...(options.targetExamDate ? { target_exam_date: options.targetExamDate } : {}),
        ...(options.seriesTitlePrefix ? { series_title_prefix: options.seriesTitlePrefix } : {}),
        max_exams: options.maxExams ?? 1,
        confirm_total_scores: options.confirmTotalScores ?? false,
        extract_existing_pdfs: options.extractExistingPdfs ?? true,
        upload_missing_cards: options.uploadMissingCards ?? true,
        replace_unconfirmed_drafts: options.replaceUnconfirmedDrafts ?? true,
        use_ai: options.useAi ?? true,
        ...(options.archiveExamId ? { archive_exam_id: options.archiveExamId } : {}),
      }),
    fetchAttachment: async attachmentId => {
      const res = await fetch(`/api/admin/attachments/${attachmentId}/download`, { headers: { Authorization: `Bearer ${token}` } })
      if (!res.ok) throw new ApiError(res.status, 'ATTACHMENT_UNAVAILABLE')
      return await res.blob()
    },
    adminSources: () => call<SourceDetail[]>('/api/admin/sources'),
    addSource: ({ title, subject, rightsStatus }) =>
      call<{ id: string; status: string }>('/api/admin/sources', 'POST', { title, subject, rights_status: rightsStatus }),
    reviewSource: (sourceId, review) => call<unknown>(`/api/admin/sources/${encodeURIComponent(sourceId)}/review`, 'POST', review),

    uploadAttachment: (sourceId, file) =>
      request(`/api/admin/sources/${encodeURIComponent(sourceId)}/attachments?filename=${encodeURIComponent(file.name)}`, {
        method: 'POST',
        headers: { 'Content-Type': file.type },
        body: file,
      }) as Promise<AttachmentOut>,
    parseAttachment: attachmentId => call<AttachmentOut>(`/api/admin/attachments/${encodeURIComponent(attachmentId)}/parse`, 'POST'),
    confirmImport: (attachmentId, questions) =>
      call<AttachmentOut>(`/api/admin/attachments/${encodeURIComponent(attachmentId)}/confirm`, 'POST', {
        confirmed_by_human: true,
        questions,
      }),
    sourceQuestions: sourceId => call<QuestionVersion[]>(`/api/admin/sources/${encodeURIComponent(sourceId)}/questions`),
    reviewQuestion: versionId => call<unknown>(`/api/admin/questions/${encodeURIComponent(versionId)}/review`, 'POST'),
    publishQuestion: versionId => call<unknown>(`/api/admin/questions/${encodeURIComponent(versionId)}/publish`, 'POST'),
    adminKnowledgeClauses: (subject = 'math', domain) =>
      call<CurriculumClause[]>(`/api/admin/knowledge/clauses?subject=${encodeURIComponent(subject)}${domain ? `&domain=${encodeURIComponent(domain)}` : ''}`),
    adminKnowledgeCandidates: (subject = 'math') =>
      call<CandidateNode[]>(`/api/admin/knowledge/candidates?subject=${encodeURIComponent(subject)}`),
    adminSeedCandidates: (subject = 'math') =>
      call<{ subject: Subject; seeded_count: number; revised_count?: number; total_nodes: number }>(`/api/admin/knowledge/candidates/seed?subject=${encodeURIComponent(subject)}`, 'POST'),
    adminKnowledgeLegacyMapping: (subject = 'math') =>
      call<LegacyMappingResult>(`/api/admin/knowledge/legacy-mapping?subject=${encodeURIComponent(subject)}`),
    adminReviewNode: (nodeId, review) =>
      call<unknown>(`/api/admin/knowledge/nodes/${encodeURIComponent(nodeId)}/review`, 'POST', review),
    adminBatchReviewNodes: items =>
      call<{ reviewed_count: number }>('/api/admin/knowledge/nodes/batch-review', 'POST', { items }),
    adminPublishRelease: release => call<unknown>('/api/admin/knowledge/releases', 'POST', release),
    adminKnowledgeReleases: (subject = 'math') =>
      call<TaxonomyRelease[]>(`/api/admin/knowledge/releases?subject=${encodeURIComponent(subject)}`),
    p2Pool: specialty => call<P2PoolItem[]>(`/api/practice/p2/pool?specialty=${specialty}`),
    p2Sessions: subject => call<P2Session[]>(`/api/practice/p2/sessions?subject=${subject}`),
    p2Session: id => call<P2Session>(`/api/practice/p2/sessions/${encodeURIComponent(id)}`),
    p2Create: input => call<P2Session>('/api/practice/p2/sessions', 'POST', input),
    p2Action: (id, action, revision) => call<P2Session>(`/api/practice/p2/sessions/${encodeURIComponent(id)}/action`, 'POST', {action, expected_revision: revision}),
    p2Draft: (id, input) => call<P2Session>(`/api/practice/p2/sessions/${encodeURIComponent(id)}/draft`, 'POST', input),
    p2SelfCheck: (id, input) => call<P2Session>(`/api/practice/p2/sessions/${encodeURIComponent(id)}/self-check`, 'POST', input),
    createPracticeSession: ({ subject, targetCount = 5, purpose = 'training', focusKnowledgeCode = null, goalId = null, sourceItemIds = [] }) =>
      call<PracticeSession>('/api/practice/sessions', 'POST', {
        subject,
        target_count: targetCount,
        purpose,
        focus_knowledge_code: focusKnowledgeCode,
        goal_id: goalId,
        source_item_ids: sourceItemIds,
      }),
    getPracticeSession: sessionId => call<PracticeSession>(`/api/practice/sessions/${encodeURIComponent(sessionId)}`),
    nextPracticeSessionItem: sessionId =>
      call<PracticeSession>(`/api/practice/sessions/${encodeURIComponent(sessionId)}/next`, 'POST'),
    completePracticeSession: sessionId =>
      call<PracticeSessionComplete>(`/api/practice/sessions/${encodeURIComponent(sessionId)}/complete`, 'POST'),
    wrongAttempts: (subject, limit = 20) =>
      call<WrongQuestionSummary[]>(`/api/practice/wrong-attempts?subject=${subject}&limit=${limit}`),
    getTutorForAttempt: attemptId =>
      call<TutorSession>(`/api/tutor/attempts/${encodeURIComponent(attemptId)}`),
    startTutorForAttempt: attemptId =>
      call<TutorSession>(`/api/tutor/attempts/${encodeURIComponent(attemptId)}/start`, 'POST'),
    sendTutorMessage: (tutorSessionId, content) =>
      call<TutorSession>(`/api/tutor/sessions/${encodeURIComponent(tutorSessionId)}/message`, 'POST', { content }),
    adminComparisons: () => call<ComparisonWorkspace>("/api/admin/growth/comparisons"),
    reviewComparison: input => call<{id: string}>("/api/admin/growth/comparisons", "POST", input),
    studentGrowthObservations: subject =>
      call<GrowthObservationResponse>(`/api/student/growth/observations?subject=${encodeURIComponent(subject)}`),
    textbookIndex: () => call<TextbookIndex>("/api/student/textbook-index"),
    adminTextbookIndex: () => call<TextbookIndex>("/api/admin/textbook-index"),
    adminP2Questions: params => {
      const qs = new URLSearchParams()
      if (params?.specialty) qs.set('specialty', params.specialty)
      if (params?.pool) qs.set('pool', params.pool)
      if (params?.status) qs.set('status', params.status)
      const q = qs.toString()
      return call(`/api/admin/p2/questions${q ? `?${q}` : ''}`)
    },
    adminP2Review: versionId => call(`/api/admin/p2/questions/${encodeURIComponent(versionId)}/review`, 'POST'),
    adminP2Publish: versionId => call(`/api/admin/p2/questions/${encodeURIComponent(versionId)}/publish`, 'POST'),
    annotations: () => call<{annotations: TextbookAnnotation[]}>("/api/student/textbook-annotations"),
    saveAnnotation: (id, input) => call<TextbookAnnotation>(`/api/student/textbook-annotations/${encodeURIComponent(id)}`, "PUT", input),
    growthStatus: subject => call<GrowthStatus>(`/api/growth/status?subject=${subject}`),
    knowledgeGraph: subject => call<KnowledgeGraph>(`/api/knowledge/graph?subject=${subject}`),
    knowledgeGameConfig: () => call<KnowledgeGameConfigMap>('/api/knowledge/game-config'),
    adminKnowledgeGameConfig: () => call<KnowledgeGameConfigMap>('/api/admin/knowledge/game-config'),
    adminUpdateKnowledgeGameConfig: (subject, input) =>
      call<KnowledgeGameSubjectConfig>(
        `/api/admin/knowledge/game-config/${encodeURIComponent(subject)}`,
        'PUT',
        { increment_reset_epoch: false, ...input },
      ),
    adminWrongDiagnostics: (subject, limit = 20) =>
      call<AdminWrongDiagnosticListItem[]>(`/api/admin/wrong-diagnostics?subject=${subject}&limit=${limit}`),
    adminWrongDiagnosticDetail: attemptId =>
      call<AdminWrongDiagnosticDetail>(`/api/admin/wrong-diagnostics/${encodeURIComponent(attemptId)}`),
    adminAnalyzeWrongDiagnostic: attemptId =>
      call<AdminWrongDiagnosticDetail>(`/api/admin/wrong-diagnostics/${encodeURIComponent(attemptId)}/analyze`, 'POST'),
    adminSelectWrongDiagnosticSolution: (attemptId, { optionId, adminNote }) =>
      call<AdminWrongDiagnosticDetail>(
        `/api/admin/wrong-diagnostics/${encodeURIComponent(attemptId)}/select-solution`,
        'POST',
        { option_id: optionId, admin_note: adminNote ?? null }
      ),
  }
}

export type ApiClient = ReturnType<typeof createClient>
