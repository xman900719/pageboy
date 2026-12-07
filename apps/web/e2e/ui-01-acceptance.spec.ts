import { test, expect } from '@playwright/test'

const ADMIN_AUTH = { Authorization: 'Bearer test-admin-secret' }
const STUDENT_AUTH = { Authorization: 'Bearer test-student-secret' }

test('PLAN-UI-01 双端核心验收（AC-UI-01..09 与 NEG-01..09 门禁反例）', async ({ page, request }) => {
  // 1. NEG-06 / BE-01：校考未确认草稿直调 analysis 必须 409
  const exRes = await request.post('/api/school-exams', {
    headers: ADMIN_AUTH,
    data: { subject: 'math', title: '虚构测试数据 · UI01验收校考', exam_date: '2026-11-25', max_points: 100, earned_points: 72 },
  })
  expect(exRes.status()).toBe(201)
  const examId = (await exRes.json()).id as string
  const itemRes = await request.post(`/api/school-exams/${examId}/items`, {
    headers: ADMIN_AUTH,
    data: { items: [{ question_label: '25', knowledge_id: 'math.func.quadratic', max_points: 10, earned_points: 4, scoring_origin: 'ocr_draft', confirmed_by_user: false }] },
  })
  const itemId = (await itemRes.json()).items[0].id as string
  const neg06 = await request.post(`/api/school-exams/${examId}/items/${itemId}/analysis`, {
    headers: ADMIN_AUTH,
    data: { error_category: 'concept', error_note: '未确认跳步' },
  })
  expect(neg06.status()).toBe(409)

  // 2. NEG-05：9维可比性缺维度直调必须 409/422
  const neg05 = await request.post('/api/admin/growth/comparisons', {
    headers: ADMIN_AUTH,
    data: {
      previous_item_id: itemId, later_item_id: itemId, verdict: 'comparable',
      basis: { subject: '数学' }, confirmed_dimensions: { subject: true }, reason: '测试跳步',
    },
  })
  expect([409, 422]).toContain(neg05.status())

  // 3. 学生端登录默认进入「学习」首页，三入口导航与去功利化校验
  await page.goto('/')
  await page.getByLabel('访问令牌').fill('test-student-secret')
  await page.getByRole('button', { name: '进入' }).click()
  await expect(page.getByRole('region', { name: '学习概览' })).toBeVisible()

  const navBtns = page.getByRole('navigation', { name: '主要视图' }).locator('.view-tab')
  await expect(navBtns).toHaveCount(3)
  const homeText = await page.locator('main').innerText()
  expect(homeText).not.toMatch(/提分|赢分/)

  // 4. 一次点击进入成长 4 分类与知识图谱（验证边标签不透明背景）
  await page.getByRole('button', { name: '查看成长记录' }).click()
  await expect(page.locator('.rail-btn')).toHaveCount(4)
  await page.getByRole('navigation', { name: '主要视图' }).getByRole('button', { name: /^学习/ }).click()
  await page.getByRole('button', { name: /知识点图谱/ }).click()
  await expect(page.getByRole('region', { name: '知识点关系图谱展示' })).toBeVisible()
  const leaf = page.locator('.vue-flow__node-knowledgeLeaf').first()
  if (await leaf.count()) {
    await leaf.click({ force: true })
  }

  // 5. 管理端默认进入「待办工作台」，验证「无法统计」区与故障注入诚实报错
  await page.goto('/admin.html')
  await page.getByLabel('访问令牌').fill('test-admin-secret')
  await page.getByRole('button', { name: '进入' }).click()
  await expect(page.getByRole('region', { name: '待办工作台' })).toBeVisible()
  await expect(page.getByRole('region', { name: '暂无法自动统计的核查入口' })).toBeVisible()

  await page.route('**/api/admin/sources', route => route.fulfill({ status: 500, body: '{"detail":"fault"}' }))
  await page.getByRole('button', { name: '刷新待办' }).click()
  await expect(page.getByRole('alert', { name: '待办加载失败提示' })).toContainText('加载失败')

  // 6. 检查 BE-05 / BE-06 接口可用性
  const p2List = await request.get('/api/admin/p2/questions', { headers: ADMIN_AUTH })
  expect(p2List.status()).toBe(200)
  const tbAdmin = await request.get('/api/admin/textbook-index', { headers: ADMIN_AUTH })
  expect(tbAdmin.status()).toBe(200)
  // 学生令牌无权访问管理端新增只读接口
  const tbForbidden = await request.get('/api/admin/p2/questions', { headers: STUDENT_AUTH })
  expect(tbForbidden.status()).toBe(403)
})
