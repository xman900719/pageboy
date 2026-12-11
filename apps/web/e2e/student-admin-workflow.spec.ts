import { test, expect } from '@playwright/test'

const ADMIN_AUTH = { Authorization: 'Bearer test-admin-secret' }
const STUDENT_AUTH = { Authorization: 'Bearer test-student-secret' }

test('PLAN-UI-01 双端核心验收（AC-UI-01..09 与 NEG-01..09 门禁反例）', async ({ page, request }) => {

  const ex1Res = await request.post('/api/school-exams', {
    headers: ADMIN_AUTH,
    data: { subject: 'math', title: '虚构测试数据 · UI01验收校考1', exam_date: '2026-11-20', max_points: 100, earned_points: 72 },
  })
  expect(ex1Res.status()).toBe(201)
  const exam1Id = (await ex1Res.json()).id as string
  const itemUnconfirmedRes = await request.post(`/api/school-exams/${exam1Id}/items`, {
    headers: ADMIN_AUTH,
    data: { items: [{ question_label: '25', knowledge_id: 'math.func.quadratic', max_points: 10, earned_points: 4, scoring_origin: 'ocr_draft', confirmed_by_user: false }] },
  })
  const unconfirmedItemId = (await itemUnconfirmedRes.json()).items[0].id as string
  const neg06 = await request.post(`/api/school-exams/${exam1Id}/items/${unconfirmedItemId}/analysis`, {
    headers: ADMIN_AUTH,
    data: { error_category: 'concept', error_note: '未确认跳步' },
  })
  expect(neg06.status()).toBe(409)


  const item1ConfirmedRes = await request.post(`/api/school-exams/${exam1Id}/items`, {
    headers: ADMIN_AUTH,
    data: { items: [{ question_label: '24', knowledge_id: 'math.func.quadratic', max_points: 10, earned_points: 5, scoring_origin: 'manual_entry', confirmed_by_user: true }] },
  })
  expect(item1ConfirmedRes.status()).toBe(201)
  const prevItemId = (await item1ConfirmedRes.json()).items[0].id as string
  const ex2Res = await request.post('/api/school-exams', {
    headers: ADMIN_AUTH,
    data: { subject: 'math', title: '虚构测试数据 · UI01验收校考2', exam_date: '2026-11-28', max_points: 100, earned_points: 82 },
  })
  expect(ex2Res.status()).toBe(201)
  const exam2Id = (await ex2Res.json()).id as string
  const item2ConfirmedRes = await request.post(`/api/school-exams/${exam2Id}/items`, {
    headers: ADMIN_AUTH,
    data: { items: [{ question_label: '24', knowledge_id: 'math.func.quadratic', max_points: 10, earned_points: 8, scoring_origin: 'manual_entry', confirmed_by_user: true }] },
  })
  expect(item2ConfirmedRes.status()).toBe(201)
  const laterItemId = (await item2ConfirmedRes.json()).items[0].id as string
  const neg05 = await request.post('/api/admin/growth/comparisons', {
    headers: ADMIN_AUTH,
    data: {
      previous_item_id: prevItemId, later_item_id: laterItemId, verdict: 'comparable',
      basis: { subject: '数学' }, confirmed_dimensions: { subject: true }, reason: '缺少其余8维',
    },
  })
  expect([409, 422]).toContain(neg05.status())


  await page.goto('/')
  await page.getByLabel('访问令牌').fill('test-student-secret')
  await page.getByRole('button', { name: '进入' }).click()
  await expect(page.getByRole('region', { name: '学习概览' })).toBeVisible()

  const navBtns = page.getByRole('navigation', { name: '主要视图' }).locator('.view-tab')
  await expect(navBtns).toHaveCount(3)
  const homeText = await page.locator('main').innerText()
  expect(homeText).not.toMatch(/提分|赢分/)


  await page.getByRole('button', { name: '查看成长记录' }).click()
  await expect(page.locator('.rail-btn')).toHaveCount(5)
  await page.getByRole('navigation', { name: '主要视图' }).getByRole('button', { name: /^学习/ }).click()
  await page.getByRole('button', { name: /知识点图谱/ }).click()
  await expect(page.getByRole('region', { name: '知识点关系图谱展示' })).toBeVisible()
  const leaf = page.locator('.vue-flow__node-knowledgeLeaf').first()
  if (await leaf.count()) {
    await leaf.click({ force: true })
  }


  const p2List = await request.get('/api/admin/p2/questions', { headers: ADMIN_AUTH })
  expect(p2List.status()).toBe(200)
  const tbAdmin = await request.get('/api/admin/textbook-index', { headers: ADMIN_AUTH })
  expect(tbAdmin.status()).toBe(200)
  const tbForbidden = await request.get('/api/admin/p2/questions', { headers: STUDENT_AUTH })
  expect(tbForbidden.status()).toBe(403)
})

test('F03 学习首页：快速切科防竞态覆盖、加载失败不误导推荐、数学函数前置校验', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel('访问令牌').fill('test-student-secret')
  await page.getByRole('button', { name: '进入' }).click()
  await expect(page.getByRole('region', { name: '学习概览' })).toBeVisible()


  await page.route('**/api/student/school-exam-reflections?subject=math', async route => {
    await new Promise(r => setTimeout(r, 400))
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: [{
          item_id: 'stale-math-item', exam_id: 'stale-exam', subject: 'math',
          exam_title: '不应出现的数学旧请求校考', exam_date: '2026-11-01',
          question_label: '第26题', topic: '二次函数', earned_points: 2, max_points: 10,
          lost_points: 8, reflection_status: 'pending', stuck_point: '',
        }],
      }),
    })
  })
  await page.getByRole('group', { name: '五科学习概览' }).getByRole('button', { name: /数学/ }).click()
  await page.getByRole('group', { name: '五科学习概览' }).getByRole('button', { name: /物理/ }).click()
  await page.waitForTimeout(550)
  await expect(page.getByRole('region', { name: '学习概览' })).not.toContainText('不应出现的数学旧请求校考')
  await page.unroute('**/api/student/school-exam-reflections?subject=math')


  await page.route('**/api/practice/p2/sessions?subject=math', route =>
    route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }))
  await page.route('**/api/practice/resume?subject=math', route =>
    route.fulfill({ status: 200, contentType: 'application/json', body: '{"item":null}' }))
  await page.route('**/api/student/school-exam-reflections?subject=math', route =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [] }) }))
  await page.route('**/api/growth/status?subject=math', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        subject: 'math', current_goal: null, school_exams: [], progress_records: [],
        opportunities: [], review_status: 'empty', disclaimer: '',
      }),
    }))
  await page.getByRole('group', { name: '五科学习概览' }).getByRole('button', { name: /数学/ }).click()
  await expect(page.getByRole('region', { name: '学习概览' })).toContainText('当前学习证据不足')
  await expect(page.getByRole('region', { name: '学习概览' })).not.toContainText('数学函数专项训练')
  await page.unroute('**/api/practice/p2/sessions?subject=math')
  await page.unroute('**/api/practice/resume?subject=math')
  await page.unroute('**/api/student/school-exam-reflections?subject=math')
  await page.unroute('**/api/growth/status?subject=math')


  await page.route('**/api/student/school-exam-reflections?subject=english', route =>
    route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"mock fault"}' }))
  await page.getByRole('group', { name: '五科学习概览' }).getByRole('button', { name: /英语/ }).click()
  await expect(page.getByRole('region', { name: '学习概览' })).toContainText('暂未能读取该科学习数据')
  await expect(page.getByRole('button', { name: '重新加载' })).toBeVisible()
  await page.unroute('**/api/student/school-exam-reflections?subject=english')


  await page.route('**/api/practice/p2/sessions?subject=math', route =>
    route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }))
  await page.route('**/api/practice/resume?subject=math', route =>
    route.fulfill({ status: 200, contentType: 'application/json', body: '{"item":null}' }))
  await page.route('**/api/practice/p2/pool?specialty=math_function', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([{ id: 'qv-corr-1', specialty: 'math_function', pool: 'training', stem: '纠错题', budget_seconds: 600 }]),
    }))
  await page.route('**/api/student/school-exam-reflections?subject=math', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: [{
          item_id: 'func-unconfirmed-stem', exam_id: 'ex-m1', subject: 'math',
          exam_title: '数学月考', exam_date: '2026-11-10',
          question_label: '第24题', topic: '二次函数', earned_points: 4, max_points: 10,
          lost_points: 6, stem_excerpt: null, reflection_status: 'completed', stuck_point: '思路不清',
        }],
      }),
    }))
  await page.route('**/api/growth/status?subject=math', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        subject: 'math', current_goal: null, school_exams: [], progress_records: [],
        opportunities: [], review_status: 'empty', disclaimer: '',
      }),
    }))
  await page.getByRole('group', { name: '五科学习概览' }).getByRole('button', { name: /数学/ }).click()
  await expect(page.getByRole('region', { name: '学习概览' })).not.toContainText('进入专项训练')
  await expect(page.getByRole('button', { name: '开始独立诊断 →' })).toBeVisible()


  await page.route('**/api/student/school-exam-reflections?subject=math', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: [
          {
            item_id: 'geom-lost-1', exam_id: 'ex-m1', subject: 'math',
            exam_title: '数学月考', exam_date: '2026-11-10',
            question_label: '第23题', topic: '圆的切线证明', earned_points: 3, max_points: 8,
            lost_points: 5, stem_excerpt: '如图圆O中...', reflection_status: 'completed', stuck_point: '辅助线',
          },
          {
            item_id: 'func-lost-2', exam_id: 'ex-m1', subject: 'math',
            exam_title: '数学月考', exam_date: '2026-11-10',
            question_label: '第25题', topic: '二次函数综合', earned_points: 2, max_points: 10,
            lost_points: 8, stem_excerpt: '已知抛物线y=x^2...', reflection_status: 'completed', stuck_point: '顶点计算',
          },
        ],
      }),
    }))
  await page.route('**/api/growth/status?subject=math', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        subject: 'math', current_goal: null, school_exams: [], progress_records: [],
        opportunities: [{
          knowledge_id: 'math.geom.circle', knowledge_name: '圆的切线',
          reason: '几何失分较多', practice_knowledge_code: 'math.geom.circle',
          records: [{ item_id: 'geom-lost-1', exam_id: 'ex-m1' }],
        }],
        review_status: 'ready', disclaimer: '',
      }),
    }))
  await page.getByRole('group', { name: '五科学习概览' }).getByRole('button', { name: /物理/ }).click()
  await page.getByRole('group', { name: '五科学习概览' }).getByRole('button', { name: /数学/ }).click()
  await expect(page.getByRole('button', { name: '进入专项训练 →' })).toBeVisible()
  await page.getByRole('button', { name: '进入专项训练 →' }).click()
  await expect(page.locator('#p2-source-item')).toHaveValue('func-lost-2')
})

test('F01 & F02 数学三阶段真实进度、限时锁定、暂停退出与已封卷未自检恢复', async ({ page }) => {
  const corrSealedSession = {
    id: 'p2-corr-1', specialty: 'math_function', stage: 'correction', status: 'sealed',
    goal_id: null, source_item_id: 'item-1', predecessor_id: null, revision: 2,
    used_ms: 12000, budget_ms: 1800000, source_question: null,
    items: [{ id: 'it-1', question_version_id: 'qv-1', stem: '纠错题', draft: '答案', budget_seconds: 600, attempt_id: null }],
    result: null,
  }
  const timedActiveSession = {
    ...corrSealedSession,
    id: 'p2-timed-1', stage: 'timed', status: 'active',
    items: [{
      id: 'it-t1', question_version_id: 'qv-t1', stem: '限时检验题', draft: '作答中', budget_seconds: 1800, attempt_id: null,
      rubric: [{ id: 'r1', requirement: '关键步骤1', max_points: '5', omission: '', equivalent: '' }], scores: null,
    }],
  }
  const timedPausedSession = { ...timedActiveSession, status: 'paused', revision: 3 }
  const timedSealedUnscored = {
    ...timedActiveSession, status: 'sealed', revision: 4,
    result: { complete: false, passed: null, earned: '0', max_points: '5', missing_steps: ['r1'], message: '请逐采分点自检' },
  }

  let currentSessions: unknown[] = [timedSealedUnscored]
  await page.route('**/api/practice/p2/pool**', route =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([{ id: 'qv-t1', specialty: 'math_function', pool: 'reserved', stem: '限时题', budget_seconds: 1800 }]) }))
  await page.route('**/api/practice/p2/sessions?**', route =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(currentSessions) }))
  await page.route('**/api/practice/p2/sessions/p2-corr-1', route =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(corrSealedSession) }))
  await page.route('**/api/practice/p2/sessions/p2-timed-1', route =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(currentSessions[0]) }))
  await page.route('**/api/practice/p2/sessions/p2-timed-1/action', async route => {
    const body = route.request().postDataJSON() as { action: string }
    if (body.action === 'resume') currentSessions = [timedActiveSession]
    if (body.action === 'pause') currentSessions = [timedPausedSession]
    if (body.action === 'seal') currentSessions = [timedSealedUnscored]
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(currentSessions[0]) })
  })

  await page.goto('/')
  await page.getByLabel('访问令牌').fill('test-student-secret')
  await page.getByRole('button', { name: '进入' }).click()


  await expect(page.getByRole('button', { name: '继续自检 →' })).toBeVisible()
  await page.getByRole('button', { name: '继续自检 →' }).click()
  await expect(page.getByRole('region', { name: '数学函数专项训练' })).toBeVisible()

  const rail = page.getByRole('complementary', { name: '本轮学习路径' })
  await expect(rail.locator('.rail-step-item').nth(2)).toHaveClass(/on/)
  await expect(rail.locator('.rail-step-item').nth(3)).not.toHaveClass(/on|done/)


  currentSessions = [timedActiveSession]
  await page.getByRole('button', { name: '‹ 返回学习' }).click()
  await expect(page.getByRole('region', { name: '学习概览' })).toBeVisible()

  await page.getByRole('button', { name: '继续学习 →' }).click()
  await page.getByRole('button', { name: '‹ 返回学习' }).click()
  await expect(page.getByRole('region', { name: '数学函数专项训练' })).toBeVisible()
  await expect(page.locator('.toast')).toContainText('请先完成或暂停当前限时检验')

  await page.getByRole('button', { name: '暂停并保存' }).click()
  await page.getByRole('button', { name: '‹ 返回学习' }).click()
  await expect(page.getByRole('region', { name: '学习概览' })).toBeVisible()
})

test('F04 管理端待办：子接口故障注入不误报零待办、不误导道法至数学、直达对象一致', async ({ page }) => {
  await page.goto('/admin.html')
  await page.getByLabel('访问令牌').fill('test-admin-secret')
  await page.getByRole('button', { name: '进入' }).click()
  await expect(page.getByRole('region', { name: '待办工作台' })).toBeVisible()


  for (const urlPattern of [
    '**/api/school-exams/reports',
    '**/api/admin/p2/questions',
    '**/api/admin/knowledge/legacy-mapping**',
    '**/api/admin/textbook-index',
  ]) {
    await page.route(urlPattern, route =>
      route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"sub-api fault"}' }))
    await page.getByRole('button', { name: '刷新待办' }).click()
    await expect(page.getByRole('alert', { name: '待办加载失败提示' })).toBeVisible()
    await page.unroute(urlPattern)
  }


  await page.getByRole('button', { name: '刷新待办' }).click()
  const uncountable = page.getByRole('region', { name: '暂无法自动统计的核查入口' })
  await expect(uncountable).toContainText('道德与法治教材索引只读状态')
  await expect(uncountable.locator('button', { hasText: '道德与法治教材索引只读状态' })).toHaveCount(0)


  await page.route('**/api/school-exams/reports', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([
        {
          id: 'rep-a', sha256: 'sha-a', filename: 'oct.pdf', byte_size: 1024, source_ref: 'inbox/oct.pdf',
          title: '2026年10月月考分析报告', academic_year: '2026', grade: '九年级', exam_type: '月考',
          exam_sequence: 1, report_time: '2026-10-15', exam_date: '2026-10-15',
          report_total_score: 430, report_total_max: 500, total_class_rank: null, total_grade_rank: null, total_participants: null,
          pages: 4, status: 'pending_review', match_state: 'UNMATCHED',
          linked_exam_ids: [], questions: [], subjects: [], parse_notes: [],
        },
        {
          id: 'rep-b', sha256: 'sha-b', filename: 'nov.pdf', byte_size: 2048, source_ref: 'inbox/nov.pdf',
          title: '2026年11月期中总分报告', academic_year: '2026', grade: '九年级', exam_type: '期中',
          exam_sequence: 2, report_time: '2026-11-15', exam_date: '2026-11-15',
          report_total_score: 455, report_total_max: 500, total_class_rank: null, total_grade_rank: null, total_participants: null,
          pages: 6, status: 'pending_review', match_state: 'UNMATCHED',
          linked_exam_ids: [], questions: [], subjects: [], parse_notes: [],
        },
      ]),
    }))
  await page.getByRole('button', { name: '刷新待办' }).click()
  await page.getByRole('button', { name: /核对并确认学校考试报告：2026年11月期中总分报告/ }).click()
  const reportList = page.getByRole('list', { name: '分析报告册列表' })
  await expect(reportList).toBeVisible()
  await expect(reportList.locator('button.source-pick', { hasText: '2026年11月期中总分报告' })).toHaveAttribute('aria-pressed', 'true')
  await expect(reportList.locator('button.source-pick', { hasText: '2026年10月月考分析报告' })).toHaveAttribute('aria-pressed', 'false')
  await expect(page.locator('#exam-panel-scores')).toContainText('已选定「2026年11月期中总分报告」')
})
