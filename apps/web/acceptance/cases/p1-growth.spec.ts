import { test, expect, evidence } from '../support/test'

test('P1 五科目标保存与已核实教材标注（虚构测试标注，真实 API 隔离临时库）', async ({ page, request }) => {
  const headers = { Authorization: 'Bearer test-student-secret' }
  const panel = page.getByRole('region', { name: '道法教材索引与个人标注' })
  type TextbookIndex = {
    books: unknown[]
    entries: Array<{
      review_status: string
      book_id: string
      page: number
      chapter: string
    }>
  }
  let source: TextbookIndex | undefined
  let entry: TextbookIndex['entries'][number] | undefined

  await test.step('01 登录并进入成长', async () => {
    await page.goto('/')
    await page.getByLabel('访问令牌').fill('test-student-secret')
    await page.getByRole('button', { name: '进入', exact: true }).click()
    await page.getByRole('navigation', { name: '主要视图' }).getByRole('button', { name: /^成长/ }).click()
    for (const heading of ['目标与真实校考', '已核实的可比进展']) {
      await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible()
    }
    await evidence(page, 'p1-growth-open')
  })

  await test.step('02 保存五科学习目标并核验 API', async () => {
    const labels = ['语文', '数学', '英语', '物理', '道法']
    for (const [i, name] of labels.entries()) {
      await page.getByRole('group', { name: '科目', exact: true }).getByRole('button', { name, exact: true }).click()
      const goal = page.getByRole('region', { name: '学科目标与真实校考' })
      await goal.getByRole('button', { name: '设定学习目标', exact: true }).click()
      await goal.getByLabel('科目目标分').fill(String(75 + i))
      await goal.getByRole('button', { name: '保存目标', exact: true }).click()
      await expect(goal).toContainText(`目标 ${75 + i} / 100 分`)
    }
    for (const [i, subject] of ['chinese', 'math', 'english', 'physics', 'ethics'].entries()) {
      const res = await request.get(`/api/growth/status?subject=${subject}`, { headers })
      expect(res.ok()).toBeTruthy()
      const status = await res.json()
      expect(status.current_goal.target_points).toBe(75 + i)
      expect(status.school_exams).toEqual([])
      expect(status.progress_records).toEqual([])
    }
    await evidence(page, 'p1-goals-saved')
  })

  await test.step('03 获取正式教材索引并打开已核实条目', async () => {
    await page.getByRole('button', { name: /知识掌握/ }).click()
    const response = await request.get('/api/student/textbook-index', { headers })
    expect(response.ok()).toBeTruthy()
    source = await response.json() as TextbookIndex
    expect(source.books).toHaveLength(6)
    const approved = source.entries.find(row => row.review_status === 'approved')
    expect(approved, '已核实教材目录').toBeTruthy()
    entry = approved!
    await panel.getByLabel('教材册次').selectOption(entry.book_id)
    await panel.getByLabel('教材页码', { exact: true }).fill(String(entry.page))
    await panel.getByRole('button', { name: `${entry.chapter} · 第 ${entry.page} 页`, exact: true }).click()
    await evidence(page, 'p1-textbook-index-open')
  })

  await test.step('04 保存道法个人标注', async () => {
    await panel.getByLabel('检索词（用顿号分隔）').fill('虚构测试标注检索词')
    await panel.getByLabel('答题提醒', { exact: true }).fill('虚构测试标注：记得核对题意')
    await panel.getByRole('button', { name: '保存个人标注', exact: true }).click()
    await expect(panel.getByRole('status')).toContainText('个人标注已保存')
    await evidence(page, 'p1-annotation-saved')
  })

  await test.step('05 核对九下尚未出版及更新入口禁用', async () => {
    await panel.getByLabel('教材册次').selectOption('ethics-pep-approved2024-g9-lower')
    await expect(panel.getByLabel('答题提醒', { exact: true })).toHaveCount(0)
    await expect(panel.getByText('暂无符合筛选条件的已核实索引。未收录的页码和知识点关联不足以判断。', { exact: true })).toBeVisible()
    await expect(panel.getByText(/九年级下册尚未出版/).first()).toBeVisible()
    const updateEntry = panel.getByRole('button', { name: '教材更新入口（正式出版后开放）' })
    await expect(updateEntry).toBeVisible()
    await expect(updateEntry).toBeDisabled()
    await evidence(page, 'p1-nine-lower-not-published')
  })

  await test.step('06 切换科目后恢复个人标注并核对索引未被修改', async () => {
    if (!source || !entry) throw new Error('教材索引前置步骤未完成')
    await page.getByRole('group', { name: '科目', exact: true }).getByRole('button', { name: '数学', exact: true }).click()
    await page.getByRole('group', { name: '科目', exact: true }).getByRole('button', { name: '道法', exact: true }).click()
    await panel.getByLabel('检索个人标注').fill('虚构测试标注检索词')
    await panel.getByRole('button', { name: `${entry.chapter} · 第 ${entry.page} 页`, exact: true }).click()
    await expect(panel.getByLabel('答题提醒', { exact: true })).toHaveValue('虚构测试标注：记得核对题意')
    const unchanged = await request.get('/api/student/textbook-index', { headers })
    expect(await unchanged.json()).toEqual(source)
    await evidence(page, 'p1-personal-annotation-restored')
  })
})
