import { test, expect, type Page } from '@playwright/test'

test('P1 可比性审核从真实界面持久化并在撤销后移除成长战绩（虚构测试数据）', async ({ page, request }) => {
  const admin = { Authorization: 'Bearer test-admin-secret' }
  const student = { Authorization: 'Bearer test-student-secret' }
  async function post(path: string, data: unknown, headers = admin) {
    const response = await request.post(path, { headers, data })
    expect(response.ok(), `${path}: ${await response.text()}`).toBeTruthy()
    return response.json()
  }
  const goalId = (await post('/api/goals', { subject: 'math', target_points: 3, max_points: 4, minutes_per_day: 20 }, student)).id
  let sessionId = '', attemptId = '', assessmentId = ''
  const examIds: string[] = []
  for (const [date, points] of [['2026-01-10', 1], ['2026-02-10', 3]] as const) {
    const exam = await request.post('/api/school-exams', { headers: admin, data: {
      subject: 'math', earned_points: points, max_points: 4, confirmed_by_user: true,
      title: `虚构测试数据：可比性真实界面 ${date}`, exam_date: date,
    } })
    expect(exam.ok()).toBeTruthy()
    const id = (await exam.json()).id as string
    examIds.push(id)
    const item = await request.post(`/api/school-exams/${id}/items`, { headers: admin, data: {
      items: [{ question_label: '虚构测试数据第1题', knowledge_id: 'math_cand.geo.circle_tangent', earned_points: points, max_points: 4, scoring_origin: 'manual_entry' }],
    } })
    expect(item.ok()).toBeTruthy()
    if (examIds.length === 1) {
      const rows = await (await request.get('/api/admin/growth/comparisons', { headers: admin })).json()
      const originalItemId = rows.items.find((row: { exam_id: string }) => row.exam_id === id).item_id
      const source = await post('/api/admin/sources', { title: '虚构测试数据：P1连续链题源', subject: 'math', rights_status: 'licensed', verified: true })
      await post(`/api/admin/sources/${source.id}/review`, {
        exam_year: 2026, source_url: 'https://example.org/synthetic-p1.pdf', acquired_at: '2026-01-10', rights_status: 'licensed',
        rights_basis: '虚构测试数据：合成题，无第三方版权内容', applicable: true, applicability_note: '虚构测试数据：仅隔离测试', reviewed_by_human: true,
      })
      const question = await post('/api/admin/questions', {
        source_document_id: source.id, stem: '虚构测试数据：说明圆切线与半径的关系', kind: 'subjective',
        correct_answer: '虚构测试数据：切线垂直于过切点的半径', knowledge_ids: ['math_cand.geo.circle_tangent'], max_points: 4,
      })
      await post(`/api/admin/questions/${question.id}/review`, undefined)
      await post(`/api/admin/questions/${question.id}/publish`, undefined)
      const sessionInput = { subject: 'math', target_count: 1, goal_id: goalId, source_item_ids: [originalItemId], focus_knowledge_code: 'math_cand.geo.circle_tangent' }
      const state = await post('/api/practice/sessions', sessionInput, student)
      sessionId = state.id
      let next = state
      // Complete every planned item; only the reviewed synthetic subjective item targets this leaf.
      for (let i = 0; next.current_item && i < 20; i++) {
        const current = next.current_item
        const attempt = await post('/api/practice/attempts', {
          client_attempt_id: `虚构测试数据-p1-chain-${sessionId}-${i}`, exposure_id: current.exposure_id,
          answer: current.kind === 'subjective' ? '虚构测试数据：独立解答' : 'A', hints_used: false,
        }, student)
        if (current.kind === 'subjective') {
          attemptId = attempt.id
          const assessment = await post(`/api/practice/attempts/${attemptId}/self-assessment`, { self_earned_points: 4 }, student)
          assessmentId = assessment.id
        }
        next = await post(`/api/practice/sessions/${sessionId}/next`, undefined, student)
      }
      expect(next.current_item).toBeNull()
      expect(attemptId).not.toBe('')
      await post(`/api/practice/sessions/${sessionId}/complete`, undefined, student)
      const complete = await (await request.get(`/api/practice/sessions/${sessionId}`, { headers: student })).json()
      expect(complete).toMatchObject({ status: 'completed', completed_count: state.total_items, goal_id: goalId, source_item_ids: [originalItemId] })
      expect(complete.items).toContainEqual(expect.objectContaining({ attempt_id: attemptId }))
      const attempts = await (await request.get('/api/practice/attempts?subject=math', { headers: student })).json()
      expect(attempts).toContainEqual(expect.objectContaining({ id: attemptId, earned_points: null,
        self_assessment: expect.objectContaining({ id: assessmentId, self_earned_points: 4, scoring_origin: 'self_assessment' }) }))
      expect((await (await request.get('/api/growth/status?subject=math', { headers: student })).json()).progress_records).toEqual([])
      // A new training session preserves the same goal and source anchors without replacing the first.
      expect((await post('/api/practice/sessions', sessionInput, student)).id).not.toBe(sessionId)
    }
  }
  const workspace = await (await request.get('/api/admin/growth/comparisons', { headers: admin })).json()
  const itemIds = examIds.map(id => workspace.items.find((item: { exam_id: string }) => item.exam_id === id).item_id)
  async function openAdmin() {
    await page.goto('/admin.html')
    await page.getByLabel('访问令牌').fill('test-admin-secret')
    await page.getByRole('button', { name: '进入', exact: true }).click()
    await page.getByRole('navigation', { name: '管理视图' }).getByRole('button', { name: /^学校考试/ }).click()
    await page.getByRole('tab', { name: /九维可比性审核/ }).click()
    const panel = page.locator('section[aria-label="校考可比性审核"]')
    await panel.getByRole('button', { name: '刷新待审与审核记录' }).click()
    return panel
  }
  let panel = await openAdmin()
  await panel.getByLabel('前次考试条目').selectOption(itemIds[0])
  await panel.getByLabel('后次考试条目').selectOption(itemIds[1])
  await panel.getByLabel('审核理由').fill('虚构测试数据：未填写依据不能确认')
  const rejected = page.waitForResponse(r => r.url().endsWith('/api/admin/growth/comparisons') && r.request().method() === 'POST')
  await panel.getByRole('button', { name: '确认可比', exact: true }).click()
  expect((await rejected).status()).toBe(422)
  await expect(panel.getByRole('alert')).toBeVisible()
  await panel.getByLabel('审核理由').fill('虚构测试数据：尚缺难度依据')
  const insufficient = page.waitForResponse(r => r.url().endsWith('/api/admin/growth/comparisons') && r.request().method() === 'POST')
  await panel.getByRole('button', { name: '证据不足', exact: true }).click()
  expect((await insufficient).ok()).toBeTruthy()
  await expect(panel.locator('.cmp-history-collapse')).toBeVisible()
  await panel.locator('.cmp-history-collapse > summary').click()
  await expect(panel).toContainText('evidence_insufficient · owner')
  expect((await (await request.get('/api/growth/status?subject=math', { headers: student })).json()).progress_records).toEqual([])
  const dimensions = ['学科', '知识点', '题型', '小问及能力要求', '评分规则', '满分', '难度依据', '开闭卷条件', '试卷来源']
  for (const dimension of dimensions) {
    const dimBox = panel.locator('.cmp-dim-list details', { hasText: dimension })
    if (!(await dimBox.evaluate(el => (el as HTMLDetailsElement).open))) {
      await dimBox.locator('summary').click()
    }
    await panel.getByLabel(`${dimension}依据`, { exact: true }).fill('虚构测试数据：人工核实依据')
    await panel.getByLabel(`${dimension}已核实可比`, { exact: true }).check()
  }
  await panel.getByLabel('审核理由').fill('虚构测试数据：完整比较审核')
  const accepted = page.waitForResponse(r => r.url().endsWith('/api/admin/growth/comparisons') && r.request().method() === 'POST')
  await panel.getByRole('button', { name: '确认可比', exact: true }).click()
  const response = await accepted
  expect(response.ok()).toBeTruthy()
  const comparisonId = (await response.json()).id as string
  await expect(panel).toContainText('comparable · owner')
  const persisted = await request.get(`/api/admin/growth/comparisons/${comparisonId}`, { headers: admin })
  expect(await persisted.json()).toMatchObject({ id: comparisonId, verdict: 'comparable', source_valid: true })
  const growth = async () => (await (await request.get('/api/growth/status?subject=math', { headers: student })).json()).progress_records
  expect(await growth()).toContainEqual(expect.objectContaining({ id: comparisonId, change: 'improved' }))
  const studentPage = await page.context().newPage()
  async function checkStudent(target: Page, improved: boolean) {
    await target.goto('/')
    await target.getByLabel('访问令牌').fill('test-student-secret')
    await target.getByRole('button', { name: '进入', exact: true }).click()
    await target.getByRole('navigation', { name: '主要视图' }).getByRole('button', { name: /^成长/ }).click()
    await target.getByRole('group', { name: '科目', exact: true }).getByRole('button', { name: '数学', exact: true }).click()
    const results = target.getByRole('region', { name: '已核实可比的小问表现' })
    if (improved) await expect(results).toContainText('本次表现提高')
    else await expect(results).not.toContainText('本次表现提高')
  }
  await checkStudent(studentPage, true)
  // A fresh navigation must read the committed review rather than component memory.
  panel = await openAdmin()
  await panel.locator('.cmp-history-collapse > summary').click()
  await panel.locator('article').filter({ hasText: 'comparable · owner' }).getByRole('button', { name: '复核／撤销此记录' }).click()
  await panel.getByLabel('审核理由').fill('虚构测试数据：撤销比较依据')
  const revoked = page.waitForResponse(r => r.url().endsWith('/api/admin/growth/comparisons') && r.request().method() === 'POST')
  await panel.getByRole('button', { name: '拒绝比较／撤销', exact: true }).click()
  expect((await revoked).ok()).toBeTruthy()
  await expect(panel).toContainText('cannot_compare · owner')
  expect((await growth()).some((row: { id: string }) => row.id === comparisonId)).toBeFalsy()
  const history = await (await request.get(`/api/admin/growth/comparisons/${comparisonId}`, { headers: admin })).json()
  expect(history.verdict).toBe('comparable')
  const retainedSession = await (await request.get(`/api/practice/sessions/${sessionId}`, { headers: student })).json()
  expect(retainedSession).toMatchObject({ status: 'completed', goal_id: goalId, source_item_ids: [history.previous_item_id] })
  expect(history.later_item_id).toBe(itemIds[1])
  expect(retainedSession.items).toContainEqual(expect.objectContaining({ attempt_id: attemptId }))
  await checkStudent(studentPage, false)
  await studentPage.close()
})
