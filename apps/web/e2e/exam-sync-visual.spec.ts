/* ST-EXAM-AUTOSYNC-01：Review 包界面证据截图（仅在 EXAM_SYNC_VISUALS=1 时运行）。
 *
 * 全部使用虚构数据与 API mock；不读取真实县/校/学生、私有附件或凭据。
 * 桌面通道：npx playwright test e2e/exam-sync-visual.spec.ts
 * iPad WebKit：E2E_DEVICE=ipad npx playwright test e2e/exam-sync-visual.spec.ts
 */
import { test, expect, devices, type APIRequestContext, type Browser, type BrowserContextOptions, type Page } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import fs from 'node:fs'
import path from 'node:path'

const ADMIN_TOKEN = 'test-admin-secret'
const enabled = process.env.EXAM_SYNC_VISUALS === '1'
const ipadMode = process.env.E2E_DEVICE === 'ipad'
const outputDir = process.env.EXAM_SYNC_VISUAL_DIR ?? '/tmp/exam-sync-visuals'
const AUTH = { Authorization: `Bearer ${ADMIN_TOKEN}` }

interface VisualState {
  status: 'needs_review' | 'imported'
  jobState: 'completed' | 'failed' | null
  totalConfirmed: boolean
  examId: string
  mockExamData?: boolean
  withTotalRanks?: boolean
  isolated?: boolean
  reportRunnerReady?: boolean
  reflectionFixture?: { ready: boolean; complete: boolean }
}

const source = {
  environment: 'development',
  directory: '/tmp/pageboy-visual-home/development/data/school-exams/inbox',
  directory_display: '$PAGEBOY_HOME/development/data/school-exams/inbox',
  real_source_configured: false,
  source_kind: 'local_inbox',
  ready: true,
  source_code: 'SOURCE_NOT_CONFIGURED',
  message: '未配置真实授权学校试卷来源；可扫描收件箱中已有文件，但不会伪造远程下载。',
  supported_formats: ['PDF', 'DOCX', 'PNG', 'JPG/JPEG'],
  max_file_bytes: 36700160,
}

function paperPayload(state: VisualState) {
  const imported = state.status === 'imported'
  return {
    id: 'visual-paper-1',
    filename: '虚构测试数据_九年级数学月考试卷.docx',
    sha256: 'd'.repeat(64),
    media_type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    byte_size: 20480,
    source_kind: 'local_scan',
    source_name: 'inbox',
    source_ref: 'inbox/虚构测试数据_九年级数学月考试卷.docx',
    header: {
      subject: 'math',
      academic_year: '2025-2026',
      grade: '9',
      exam_type: 'monthly',
      exam_type_label: '月考',
      exam_date: '2025-10-12',
      confidence: 'high',
      complete: true,
      fields: {
        academic_year: { status: 'found', value: '2025-2026', evidence: '2025—2026学年度' },
        grade: { status: 'found', value: '9', evidence: '九年级10月月考' },
        exam_type: { status: 'found', value: 'monthly', evidence: '10月月考' },
        subject: { status: 'found', value: 'math', evidence: '文件名：九年级数学月考试卷.docx' },
        exam_date: { status: 'found', value: '2025-10-12', evidence: '考试时间：2025年10月12日' },
      },
      text_excerpt: '2025—2026学年度九年级10月月考\n数学\n2025.10.12\n姓名：[已脱敏] 学号：[已脱敏]',
      warnings: [],
    },
    candidates: [
      {
        exam_id: state.examId,
        title: '虚构测试数据 · 九上10月月考 UI 核对',
        exam_date: '2025-11-15',
        score: 9,
        exact: false,
        comparisons: [
          { field: 'subject', label: '学科', expected: 'math', actual: 'math', state: 'match' },
          { field: 'academic_year', label: '学年度', expected: '2025-2026', actual: '2025-2026', state: 'match' },
          { field: 'grade', label: '年级', expected: '9', actual: '9', state: 'match' },
          { field: 'exam_type', label: '考试类型', expected: '月考', actual: '月考', state: 'match' },
          { field: 'exam_date', label: '考试日期', expected: '2025-10', actual: '2025-11', state: 'conflict' },
        ],
        conflicts: ['exam_date'],
        missing: [],
      },
    ],
    status: imported ? 'imported' : 'needs_review',
    match_state: imported ? 'MANUAL_CONFIRMED' : 'CONFLICT',
    school_exam_id: imported ? state.examId : null,
    exam: imported
      ? {
          id: state.examId,
          title: '虚构测试数据 · 九上10月月考 UI 核对',
          subject: 'math',
          exam_date: '2025-10-12',
          confirmed_by_user: state.totalConfirmed,
        }
      : null,
    error_code: null,
    imported_at: imported ? '2026-11-15T00:00:03Z' : null,
    created_at: '2026-11-15T00:00:00Z',
    updated_at: '2026-11-15T00:00:00Z',
  }
}

async function stabilize(page: Page): Promise<void> {
  const closeNotice = page.getByRole('button', { name: '关闭提示' })
  if (await closeNotice.count()) {
    await closeNotice.first().click()
  }
  await page.evaluate(() => Promise.allSettled(Array.from(document.getAnimations()).map(animation => animation.finished)))
  await page.waitForTimeout(80)
}

async function setupVisualPage(browser: Browser, contextOptions: BrowserContextOptions, state: VisualState): Promise<Page> {
  const context = await browser.newContext(contextOptions)
  const page = await context.newPage()
  let buildSyncedReports: () => unknown[] = () => []
  if (state.mockExamData) {
    const exam = {
      id: state.examId,
      subject: 'all',
      title: '虚构测试数据 · 全科月考科目确认回归',
      exam_date: '2025-10-12',
      earned_points: 430,
      max_points: 500,
      confirmed_by_user: false,
      school_name: '虚构测试数据实验学校',
      grade: '九年级',
      exam_type: 'monthly',
      exam_type_label: '月考',
      academic_year: '2025-2026',
      term: 'first',
      series_title: '2025—2026学年第一学期 九年级10月月考',
      items: [],
      attachments: [],
    }
    const subjects = [
      { subject: 'chinese', subject_label: '语文', earned_points: 86, max_points: 100 },
      { subject: 'math', subject_label: '数学', earned_points: 94, max_points: 100 },
      { subject: 'english', subject_label: '英语', earned_points: 91, max_points: 100 },
      { subject: 'physics', subject_label: '物理', earned_points: 74, max_points: 100 },
      { subject: 'ethics', subject_label: '道德与法治', earned_points: 85, max_points: 100 },
    ]
    const confirmedSubjects = new Set<string>()
    const confirmedRankIds = new Set<string>()
    const subjectRanks = [
      {
        id: 'visual-rank-class',
        subject_scope: 'math',
        scope: 'class',
        rank_value: 5,
        participant_count: 320,
        percentile: 0.96,
        source_name: 'k12100',
        source_field: 'classrank',
        ownership_status: 'verified',
        ownership_basis: 'single_student_ref_authenticated_subject_response',
        captured_at: '2026-11-15T00:00:04Z',
        history_count: 1,
      },
      {
        id: 'visual-rank-school',
        subject_scope: 'math',
        scope: 'school',
        rank_value: 18,
        participant_count: 320,
        percentile: null,
        source_name: 'k12100',
        source_field: 'schoolrank',
        ownership_status: 'verified',
        ownership_basis: 'single_student_ref_authenticated_subject_response',
        captured_at: '2026-11-15T00:00:04Z',
        history_count: 1,
      },
    ]
    const totalRanks = [
      {
        id: 'visual-rank-total-class',
        subject_scope: 'total',
        scope: 'class',
        rank_value: 2,
        participant_count: 30,
        percentile: 0.93,
        highest_score: 470,
        source_name: 'k12100',
        source_field: 'report.total.class_rank',
        ownership_status: 'verified',
        ownership_basis: 'k12100_total_report_pdf',
        captured_at: '2026-11-15T00:00:04Z',
        history_count: 1,
      },
    ]
    const rankPayload = (rows: typeof subjectRanks) =>
      rows.map(row => ({ ...row, review_status: confirmedRankIds.has(row.id) ? 'confirmed' : 'pending' }))
    buildSyncedReports = () => [{
      id: 'visual-report-subject-retention',
      title: '虚构测试数据 · 全科月考成绩分析',
      external_exam_id: 'visual-exam-subject-retention',
      exam_date: exam.exam_date,
      academic_year: exam.academic_year,
      grade: exam.grade,
      exam_type: exam.exam_type,
      status: 'synced',
      match_state: 'EXACT_MATCH',
      report_total_score: 430,
      report_total_max: 500,
      total_class_rank: 2,
      total_grade_rank: 5,
      total_participants: 30,
      total_class_highest: 470,
      total_grade_highest: 485,
      pages: 13,
      updated_at: '2026-11-15T00:00:00Z',
      exams: subjects.map(item => ({
        ...item,
        exam_id: state.examId,
        exam_title: exam.title,
        exam_date: exam.exam_date,
        confirmed_by_user: confirmedSubjects.has(item.subject),
        draft_count: 0,
        confirmed_item_count: 0,
        attachment_count: 0,
        class_rank: null,
        grade_rank: null,
        participants: null,
        class_highest: null,
        grade_highest: null,
        rank_synced_count: 0,
      })),
      ...(state.reflectionFixture ? {
        completeness: { complete: true, missing: [] },
        reflection_targets: [{ exam_id: state.examId, subject: 'all', eligible: 2, excluded: 0,
          complete: state.reflectionFixture.complete ? 2 : 0, pending_stem: state.reflectionFixture.complete ? 0 : 1,
          pending_correct: state.reflectionFixture.complete ? 0 : 2, pending_actual: state.reflectionFixture.complete ? 0 : 1,
          pending_kind: 0, conflicts: 0, unconfirmed: state.reflectionFixture.ready ? 0 : 1,
          ready: state.reflectionFixture.ready, all_complete: state.reflectionFixture.complete }],
      } : {}),
      unlinked_subjects: [],
    }]
    await page.route(url => {
      const parsed = new URL(url)
      return parsed.pathname === '/api/school-exams' && parsed.searchParams.has('subject')
    }, route => route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([exam]),
    }))
    await page.route(url => new URL(url).pathname === `/api/school-exams/${state.examId}`, route =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(exam) }),
    )
    await page.route(url => new URL(url).pathname === `/api/school-exams/${state.examId}/error-analysis`, route =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          exam_id: state.examId,
          subject: 'all',
          title: exam.title,
          exam_date: exam.exam_date,
          confirmed_by_user: false,
          has_taxonomy: false,
          status: 'insufficient_items',
          overview: {
            confirmed_item_count: 0,
            lost_item_count: 0,
            unconfirmed_draft_count: 0,
            earned_points: 430,
            max_points: 500,
            paper_lost_points: null,
            itemized_earned_points: 0,
            itemized_max_points: 0,
            itemized_lost_points: 0,
            unaccounted_lost_points: null,
            categorized_item_count: 0,
            uncategorized_item_count: 0,
            primary_error_category: null,
            primary_knowledge_id: null,
            primary_knowledge_name: null,
          },
          diagnosis_summary: '待补充逐题明细',
          by_category: [],
          by_knowledge: [],
          lost_items: [],
          history_summary: { same_subject_exam_count: 1, same_subject_exams_with_items: 0, recurring_count: 0 },
          recurring_knowledge: [],
          disclaimer: '虚构测试数据，不产生能力画像。',
        }),
      }),
    )
    await page.route(url => new URL(url).pathname === `/api/school-exams/${state.examId}/ranks`, route =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          exam_id: state.examId,
          ranks: rankPayload(subjectRanks),
          total_ranks: state.withTotalRanks ? rankPayload(totalRanks) : [],
          report_total: state.withTotalRanks
            ? {
                report_total_score: 430,
                report_total_max: 500,
                total_class_rank: 2,
                total_grade_rank: 5,
                total_participants: 30,
                total_class_highest: 470,
                total_grade_highest: 485,
              }
            : null,
          missing_scopes: ['grade', 'region'],
          disclaimer: '虚构测试数据。',
        }),
      }),
    )
    await page.route(url => {
      const pathname = new URL(url).pathname
      return pathname.startsWith(`/api/school-exams/${state.examId}/ranks/`) && pathname.endsWith('/confirm')
    }, async route => {
      const rankId = new URL(route.request().url()).pathname.split('/').at(-2) ?? ''
      const payload = route.request().postDataJSON() as { confirmed_by_human?: boolean } | null
      const rank = [...subjectRanks, ...totalRanks].find(row => row.id === rankId)
      if (payload?.confirmed_by_human !== true) {
        await route.fulfill({
          status: 422,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'confirmed_by_human must be true' }),
        })
        return
      }
      if (!rank || rank.ownership_status !== 'verified') {
        await route.fulfill({
          status: 404,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'rank not found' }),
        })
        return
      }
      confirmedRankIds.add(rankId)
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ...rank, review_status: 'confirmed' }),
      })
    })
    await page.route(url => new URL(url).pathname === `/api/school-exams/${state.examId}/confirm`, async route => {
      if (route.request().method() !== 'POST') return route.continue()
      const payload = route.request().postDataJSON() as {
        subject?: string
        earned_points?: number
        confirmed_by_user?: boolean
      } | null
      const target = subjects.find(item => item.subject === payload?.subject)
      if (!target || payload?.confirmed_by_user !== true || typeof payload.earned_points !== 'number') {
        await route.fulfill({
          status: 422,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'INVALID_SUBJECT_CONFIRMATION_FIXTURE' }),
        })
        return
      }
      confirmedSubjects.add(target.subject)
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          id: state.examId,
          subject: target.subject,
          title: exam.title,
          exam_date: exam.exam_date,
          earned_points: payload.earned_points,
          max_points: target.max_points,
          confirmed_by_user: true,
          knowledge_evidence_created: false,
        }),
      })
    })
  }
  await page.route('**/api/school-exams/sync-center*', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        source,
        latest_scan: {
          id: 'visual-scan-1',
          status: 'completed',
          discovered_count: 1,
          imported_count: state.status === 'imported' ? 1 : 0,
          duplicate_count: 0,
          invalid_count: 0,
          needs_review_count: state.status === 'needs_review' ? 1 : 0,
          error_count: 0,
          errors: [],
          started_at: '2026-11-15T00:00:00Z',
          finished_at: '2026-11-15T00:00:02Z',
        },
        counts: {
          total: 1,
          needs_review: state.status === 'needs_review' ? 1 : 0,
          matched: state.status === 'imported' ? 1 : 0,
          imported: state.status === 'imported' ? 1 : 0,
          rejected: 0,
        },
        papers: [paperPayload(state)],
        synced_reports: buildSyncedReports(),
      }),
    }),
  )
  const job = state.jobState
    ? {
        job_id: state.jobState === 'failed' ? 'visual-job-failed' : 'visual-job-done',
        state: state.jobState,
        stage_message:
          state.jobState === 'failed'
            ? '检测到 HTTP 429，已立即熔断止损。'
            : '采集任务结束：逐题信息已作为待核对草稿保存。',
        created_at: '2026-11-15T00:00:00Z',
        updated_at: '2026-11-15T00:00:05Z',
        exam_keyword: '2025—2026学年第一学期 九年级10月月考',
        confirm_total_scores: false,
        error_code: state.jobState === 'failed' ? 'K12100_CIRCUIT_BREAKER' : null,
        error_message: state.jobState === 'failed' ? '检测到 HTTP 429，已立即熔断止损。' : null,
        result:
          state.jobState === 'completed'
            ? {
                source_exam_title: '2025—2026学年第一学期 九年级10月月考',
                source_exam_date: '2025-10-12',
                subjects: [
                  {
                    subject: 'math',
                    subject_label: '数学',
                    exam_id: state.examId,
                    exam_title: '虚构测试数据 · 九上10月月考 UI 核对',
                    exam_date: '2025-10-12',
                    earned_points: 88,
                    max_points: 100,
                    confirmed_by_user: false,
                    score_status: 'updated_unconfirmed',
                    stem_mode: 'pdf_local_regex',
                    parser_mode_used: 'local_rules',
                    attachments_uploaded: 1,
                    drafts_created: 3,
                    skipped_labels: [],
                    warning: null,
                    match_state: 'EXACT_MATCH',
                    ranks_created: 2,
                    rank_issues: [],
                  },
                ],
                totals: {
                  subjects_processed: 1,
                  subjects_blocked: 0,
                  created_exams: 0,
                  confirmed_now: 0,
                  locked_conflicts: 0,
                  attachments_uploaded: 1,
                  drafts_created: 3,
                  ranks_created: 2,
                },
                knowledge_evidence_created: 0,
              }
            : null,
      }
    : null
  await page.route('**/api/school-exams/k12100-sync/status', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        environment: state.isolated ? 'production' : 'development',
        mode: state.isolated ? 'isolated_import_only' : 'host_direct',
        can_run_local: !state.isolated,
        can_run_report: !state.isolated || state.reportRunnerReady === true,
        report_runner_ready: state.reportRunnerReady === true,
        is_isolated: state.isolated === true,
        browser_ready: !state.isolated,
        node_available: !state.isolated,
        playwright_available: !state.isolated,
        unavailable_code: state.isolated ? 'K12100_LOCAL_RUNNER_UNAVAILABLE' : null,
        unavailable_reason: state.isolated ? '机构凭据隔离' : null,
        credentials: {
          status: 'ready',
          username_masked: '139****1111',
          deepseek_configured: true,
          deepseek_masked: 'sk-****',
          message: '已就绪',
        },
        deepseek_configured: true,
        active_job_id: job && (job.state === 'queued' || job.state === 'collecting' || job.state === 'backfilling') ? job.job_id : null,
        latest_job: job,
        recommended_cli_command: 'uv run python scripts/k12100_sync.py collect --env development',
      }),
    }),
  )
  await page.route(`**/api/school-exams/${state.examId}/ranks`, route => {
    if (state.mockExamData) return route.fallback()
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        exam_id: state.examId,
        ranks: [
          {
            id: 'visual-rank-class',
            subject_scope: 'math',
            scope: 'class',
            rank_value: 5,
            participant_count: 320,
            percentile: 0.96,
            source_name: 'k12100',
            source_field: 'classrank',
            ownership_status: 'verified',
            ownership_basis: 'single_student_ref_authenticated_subject_response',
            review_status: 'pending',
            captured_at: '2026-11-15T00:00:04Z',
            history_count: 1,
          },
          {
            id: 'visual-rank-school',
            subject_scope: 'math',
            scope: 'school',
            rank_value: 18,
            participant_count: 320,
            percentile: null,
            source_name: 'k12100',
            source_field: 'schoolrank',
            ownership_status: 'verified',
            ownership_basis: 'single_student_ref_authenticated_subject_response',
            review_status: 'pending',
            captured_at: '2026-11-15T00:00:04Z',
            history_count: 1,
          },
        ],
        missing_scopes: ['grade', 'region'],
        disclaimer: '本人排名仅为平台来源快照，不进入知识点能力画像，也不预测中考成绩。',
      }),
    })
  })

  await page.goto('/admin.html')
  await page.getByLabel('访问令牌').fill(ADMIN_TOKEN)
  await page.getByRole('button', { name: '进入' }).click()
  await expect(page.getByRole('navigation', { name: '管理视图' })).toBeVisible()
  await page.getByRole('navigation', { name: '管理视图' }).getByRole('button', { name: '学校考试' }).click()
  const enterBtn = page.getByRole('button', { name: '提交考试信息' }).first()
  const titleInput = page.getByLabel('考试名称')
  await expect(enterBtn.or(titleInput)).toBeVisible()
  if (await enterBtn.isVisible()) {
    await enterBtn.click()
  } else {
    await titleInput.fill('视觉巡检占位校考（虚构测试数据）')
    await page.getByLabel('获得分数').fill('88')
    await page.getByRole('button', { name: /提交考试信息并建档|暂存全科档案/ }).click()
  }
  await page.locator('ol.step-pill-bar').getByRole('button', { name: /3\. 全科校考同步/ }).click()
  await expect(page.getByRole('region', { name: '全科校考同步中心' })).toBeVisible()
  await stabilize(page)
  return page
}

async function createVisualExam(request: APIRequestContext): Promise<string> {
  const response = await request.post('/api/school-exams', {
    headers: AUTH,
    data: {
      subject: 'math',
      title: '虚构测试数据 · 九上10月月考 UI 核对',
      exam_date: '2025-10-12',
      earned_points: 88,
      max_points: 100,
      confirmed_by_user: false,
      school_name: '虚构测试数据实验学校',
      grade: '九年级',
      exam_type: 'monthly',
      academic_year: '2025-2026',
      term: 'first',
      series_title: '2025—2026学年第一学期 九年级10月月考',
    },
  })
  expect(response.status()).toBe(201)
  return ((await response.json()) as { id: string }).id
}

test('V1 桌面：冲突、429 停止与核对入档界面证据', async ({ browser, request }) => {
  test.skip(!enabled, '仅在 EXAM_SYNC_VISUALS=1 时生成界面证据')
  test.skip(ipadMode, '桌面证据只在 Chromium 通道生成')
  fs.mkdirSync(outputDir, { recursive: true })
  const examId = await createVisualExam(request)

  const conflict = await setupVisualPage(browser, { viewport: { width: 1280, height: 1000 } }, {
    status: 'needs_review',
    jobState: null,
    totalConfirmed: false,
    examId,
  })
  await expect(conflict.getByRole('region', { name: '全科校考同步中心' })).toContainText('身份字段冲突')
  await stabilize(conflict)
  await conflict.screenshot({ path: path.join(outputDir, 'sync-center-desktop-conflict.png'), fullPage: true })

  const axe = await new AxeBuilder({ page: conflict })
    .include('.exam-sync-center')
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze()
  fs.writeFileSync(
    path.join(outputDir, 'a11y-exam-sync.txt'),
    [
      `violations=${axe.violations.length}`,
      `blocking=${axe.violations.filter(v => v.impact === 'critical' || v.impact === 'serious').length}`,
      ...axe.violations.flatMap(v => [
        `${v.id} | ${v.impact} | nodes=${v.nodes.length} | ${v.help}`,
        ...v.nodes.map(node => `  target=${JSON.stringify(node.target)} html=${node.html.slice(0, 160)} detail=${(node.failureSummary ?? '').split('\n').slice(-1)[0]?.slice(0, 160)}`),
      ]),
    ].join('\n') + '\n',
    'utf-8',
  )

  const failed = await setupVisualPage(browser, { viewport: { width: 1280, height: 1000 } }, {
    status: 'imported',
    jobState: 'failed',
    totalConfirmed: false,
    examId,
  })
  await failed.getByRole('button', { name: /k12100 报告同步/ }).click()
  await expect(failed.getByRole('region', { name: '全科校考同步中心' })).toContainText('429')
  await stabilize(failed)
  await failed.screenshot({ path: path.join(outputDir, 'sync-center-desktop-stop.png'), fullPage: true })

  const review = await setupVisualPage(browser, { viewport: { width: 1280, height: 1000 } }, {
    status: 'imported',
    jobState: 'completed',
    totalConfirmed: false,
    examId,
  })
  await review.getByRole('button', { name: /^核对入档/ }).click()
  await expect(review.getByRole('region', { name: '全科校考同步中心' })).toContainText('第 5 名 / 320 人')
  await stabilize(review)
  await review.screenshot({ path: path.join(outputDir, 'sync-center-desktop-review.png'), fullPage: true })
  await conflict.context().close()
  await failed.context().close()
  await review.context().close()
})

test('V2 iPad：竖屏与横屏界面证据', async ({ browser, request }) => {
  test.skip(!enabled, '仅在 EXAM_SYNC_VISUALS=1 时生成界面证据')
  test.skip(!ipadMode, 'iPad 证据只在 WebKit iPad 通道生成')
  fs.mkdirSync(outputDir, { recursive: true })
  const examId = await createVisualExam(request)
  for (const [name, descriptor] of [
    ['portrait', devices['iPad (gen 7)']],
    ['landscape', devices['iPad (gen 7) landscape']],
  ] as const) {
    const visual = await setupVisualPage(browser, { ...descriptor }, {
      status: 'needs_review',
      jobState: null,
      totalConfirmed: false,
      examId,
    })
    await visual.getByRole('button', { name: /虚构测试数据_九年级数学月考试卷.docx/ }).click()
    await stabilize(visual)
    await visual.screenshot({ path: path.join(outputDir, `sync-center-ipad-${name}.png`), fullPage: true })
    await visual.context().close()
  }
})


test('隔离生产报告执行器就绪后允许无头报告同步，未就绪时阻断', async ({ browser }) => {
  const state: VisualState = { status: 'imported', jobState: null, totalConfirmed: false,
    examId: 'synthetic-report-runner', mockExamData: true, isolated: true, reportRunnerReady: false }
  const page = await setupVisualPage(browser, { viewport: { width: 1280, height: 1000 } }, state)
  try {
    const sync = page.getByRole('region', { name: '全科校考同步中心' })
    await sync.getByRole('button', { name: /^k12100 报告同步/ }).click()
    const button = sync.getByRole('button', { name: '从 k12100 下载总分报告并同步' })
    await expect(button).toBeDisabled()
    await expect(sync).toContainText('宿主机报告执行器未就绪')
    state.reportRunnerReady = true
    await sync.getByRole('button', { name: '刷新环境状态' }).click()
    await expect(button).toBeEnabled()
    await expect(sync).toContainText('宿主机报告执行器已就绪')
    await expect(sync.getByText('显示宿主机浏览器窗口', { exact: false })).toHaveCount(0)
    let submitted: unknown = null
    await page.route('**/api/school-exams/k12100-sync/report-jobs', async route => {
      submitted = route.request().postDataJSON()
      await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: 'K12100_SYNC_ALREADY_RUNNING' }) })
    })
    await button.click()
    await expect.poll(() => submitted).toMatchObject({ headless: true })
  } finally {
    await page.context().close()
  }
})


test('确认物理科目总分后保留当前科目，且先刷新报告摘要再刷新详情', async ({ browser }) => {
  const examId = 'visual-subject-retention-isolated'
  const page = await setupVisualPage(browser, { viewport: { width: 1280, height: 1000 } }, {
    status: 'imported',
    jobState: null,
    totalConfirmed: false,
    examId,
    mockExamData: true,
  })
  const sync = page.getByRole('region', { name: '全科校考同步中心' })
  await sync.getByRole('button', { name: /^核对入档/ }).click()

  const physicsTab = sync.getByRole('tab', { name: /物理/ })
  await expect(physicsTab).toBeVisible()
  await physicsTab.click()
  await expect(physicsTab).toHaveAttribute('aria-selected', 'true')
  await expect(physicsTab).toContainText('待核')

  const observed: Array<{ method: string; path: string; body?: unknown }> = []
  page.on('request', request => {
    const url = new URL(request.url())
    const requestPath = url.pathname
    if (
      requestPath === `/api/school-exams/${examId}/confirm`
      || requestPath === '/api/school-exams/sync-center'
      || requestPath === `/api/school-exams/${examId}`
      || requestPath === `/api/school-exams/${examId}/ranks`
    ) {
      observed.push({
        method: request.method(),
        path: requestPath,
        ...(request.method() === 'POST' ? { body: request.postDataJSON() } : {}),
      })
    }
  })

  await sync.getByLabel('实得总分').fill('74')
  await sync.getByLabel('我已对照成绩单人工核对').check()
  await sync.getByRole('button', { name: '确认并锁定总分' }).click()

  await expect(physicsTab).toHaveAttribute('aria-selected', 'true')
  await expect(physicsTab).toContainText('已核')
  await expect(sync.getByRole('tab', { name: /语文/ })).toContainText('待核')
  await expect(sync).toContainText('总分已人工锁定')

  const confirmIndex = observed.findIndex(item =>
    item.method === 'POST' && item.path === `/api/school-exams/${examId}/confirm`,
  )
  expect(confirmIndex).toBeGreaterThanOrEqual(0)
  expect(observed[confirmIndex].body).toMatchObject({
    confirmed_by_user: true,
    earned_points: 74,
    subject: 'physics',
  })
  const refreshRequests = observed.slice(confirmIndex + 1)
  const centerIndex = refreshRequests.findIndex(item =>
    item.method === 'GET' && item.path === '/api/school-exams/sync-center',
  )
  const detailIndex = refreshRequests.findIndex(item =>
    item.method === 'GET' && item.path === `/api/school-exams/${examId}`,
  )
  const ranksIndex = refreshRequests.findIndex(item =>
    item.method === 'GET' && item.path === `/api/school-exams/${examId}/ranks`,
  )
  expect(centerIndex).toBeGreaterThanOrEqual(0)
  expect(detailIndex).toBeGreaterThan(centerIndex)
  expect(ranksIndex).toBeGreaterThan(centerIndex)

  await page.context().close()
})


test('排名维度刷新后保持：单科与全科排名确认', async ({ browser }) => {
  const examId = 'visual-rank-retention-isolated'
  const page = await setupVisualPage(browser, { viewport: { width: 1280, height: 1000 } }, {
    status: 'imported',
    jobState: null,
    totalConfirmed: false,
    examId,
    withTotalRanks: true,
    mockExamData: true,
  })
  const sync = page.getByRole('region', { name: '全科校考同步中心' })
  const rankResponsePromise = page.waitForResponse(response =>
    new URL(response.url()).pathname === `/api/school-exams/${examId}/ranks`,
  )
  await sync.getByRole('button', { name: /^核对入档/ }).click()
  const rankResponse = await rankResponsePromise
  const rankPayload = await rankResponse.json() as { total_ranks?: unknown[]; report_total?: unknown }
  expect(rankResponse.status()).toBe(200)
  expect(rankPayload.total_ranks).toHaveLength(1)
  expect(rankPayload.report_total).toBeTruthy()
  await sync.getByRole('tab', { name: /数学/ }).click()

  const totalTab = sync.getByRole('tab', { name: '同场全科总分排名与最高分' })
  await expect(totalTab).toBeVisible()
  await totalTab.click()
  const totalRanks = sync.getByLabel('全科总分排名列表')
  await expect(totalRanks).toBeVisible()
  const firstTotalRank = totalRanks.locator('li').first()
  await firstTotalRank.getByRole('button', { name: '确认排名来源', exact: true }).click()
  await expect(totalRanks).toBeVisible()
  await expect(firstTotalRank).toContainText('已人工确认')

  await sync.getByRole('tab', { name: '本学科排名' }).click()
  const subjectRanks = sync.getByLabel('本人排名列表')
  await expect(subjectRanks).toBeVisible()
  const firstSubjectRank = subjectRanks.locator('li').first()
  await firstSubjectRank.getByRole('button', { name: '确认排名来源', exact: true }).click()
  await expect(subjectRanks).toBeVisible()
  await expect(firstSubjectRank).toContainText('已人工确认')

  await page.context().close()
})


test('复盘同步独立入口、阻断、结果反馈与重复保护', async ({ browser }) => {
  const fixture = { ready: false, complete: false }
  const state: VisualState = { status: 'imported', jobState: null, totalConfirmed: true,
    examId: 'synthetic-reflection-ui', mockExamData: true, isolated: true, reportRunnerReady: false, reflectionFixture: fixture }
  const opts = ipadMode ? { ...devices['iPad (gen 7)'] } : { viewport: { width: 1280, height: 1000 } }
  const open = async (options: BrowserContextOptions = opts) => {
    const page = await setupVisualPage(browser, options, state)
    const sync = page.getByRole('region', { name: '全科校考同步中心' })
    await sync.getByRole('button', { name: /^k12100 报告同步/ }).click()
    return { page, sync, start: sync.getByRole('button', { name: '同步复盘信息（不重下报告）', exact: true }) }
  }
  const blocked = await open()
  try {
    await expect(blocked.start).toHaveCount(1)
    await expect(blocked.start).toBeDisabled()
    await expect(blocked.sync).toContainText('档案完整')
    await expect(blocked.sync).toContainText('请先核对考试身份、总分及逐题明细')
  } finally { await blocked.page.context().close() }
  fixture.ready = true
  const { page, sync, start } = await open()
  let submissions = 0, polls = 0, reportCalls = 0, finish = false
  const job = (phase: 'queued' | 'completed') => ({ job_id: 'reflection-ui-job', kind: 'reflection', state: phase,
    stage_message: phase === 'queued' ? '准备同步校考逐题复盘数据' : '复盘增量同步结束，仍有待核实事项',
    progress_percent: phase === 'queued' ? 5 : 100, created_at: '2026-10-10T00:00:00Z', updated_at: '2026-10-10T00:00:01Z',
    exam_keyword: null, confirm_total_scores: false, error_code: null, error_message: null, result: null,
    reflection_result: phase === 'completed' ? { exam_id: state.examId, filled: 1, student_answer_filled: 1,
      correct_answer_filled: 1, blocked_matches: 1, conflicts_added: 0, scope_excluded_marked: 0,
      materials: { stem_drafts_added: 1, handwriting_assets_added: 0,
        pending: [{ item_id: 'synthetic-q2', label: '数学·2', reason: 'correct_answer_review_required' }] } } : null })
  try {
    await expect(start).toBeDisabled()
    await expect(sync).toContainText('宿主机同步执行器未就绪')
    await page.route('**/api/school-exams/k12100-sync/report-jobs', route => { reportCalls++; return route.fulfill({ status: 409, json: { detail: 'unexpected report request' } }) })
    await page.route(`**/api/school-exams/${state.examId}/reflection-sync`, route => {
      expect(route.request().method()).toBe('POST'); submissions++
      return route.fulfill({ status: 202, json: job('queued') })
    })
    await page.route('**/api/school-exams/k12100-sync/jobs/reflection-ui-job', route => {
      polls++; return route.fulfill({ json: job(finish ? 'completed' : 'queued') })
    })
    state.reportRunnerReady = true
    await sync.getByRole('button', { name: '刷新环境状态' }).click()
    await expect(start).toBeEnabled()
    await start.click()
    await expect(start).toBeDisabled()
    await expect.poll(() => polls).toBeGreaterThan(0)
    finish = true
    await expect(sync.getByRole('heading', { name: '本次复盘同步结果' })).toBeVisible()
    await sync.getByText(/查看待核实事项/).click()
    await expect(sync.getByRole('list', { name: '复盘待核实事项' })).toContainText('正确答案待核实')
    expect(submissions).toBe(1); expect(reportCalls).toBe(0)
    fs.mkdirSync(outputDir, { recursive: true })
    await page.screenshot({ path: path.join(outputDir, `reflection-${ipadMode ? 'ipad-portrait' : 'chromium'}.png`), fullPage: true })
  } finally { await page.context().close() }
  fixture.complete = true
  const completed = await open(ipadMode ? { ...devices['iPad (gen 7) landscape'] } : opts)
  try {
    await expect(completed.sync.getByRole('button', { name: '无需重复同步', exact: true })).toBeDisabled()
    await expect(completed.sync).toContainText('复盘记录已就绪')
    if (ipadMode) await completed.page.screenshot({ path: path.join(outputDir, 'reflection-ipad-landscape.png'), fullPage: true })
  } finally { await completed.page.context().close() }
})
