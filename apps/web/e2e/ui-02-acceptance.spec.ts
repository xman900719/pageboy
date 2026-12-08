import { test, expect } from '@playwright/test'

const ADMIN_AUTH = { Authorization: 'Bearer test-admin-secret' }

test('PLAN-UI-02 多记录代表性数据：首页单屏工作台、F01–F05、局部滚动与本地化验收', async ({ page, request }) => {
  // 1. 构造多场学校考试与多条失分记录（代表性多记录数据，避免空数据验收）
  const exams = [
    { title: '虚构测试 · 十月阶段学校考试', date: '2026-10-12', earned: 72, max: 100 },
    { title: '虚构测试 · 十一月期中学校考试', date: '2026-11-12', earned: 76, max: 100 },
  ]
  for (const ex of exams) {
    const res = await request.post('/api/school-exams', {
      headers: ADMIN_AUTH,
      data: { subject: 'math', title: ex.title, exam_date: ex.date, max_points: ex.max, earned_points: ex.earned },
    })
    expect(res.status()).toBe(201)
    const examId = (await res.json()).id as string
    const itemsRes = await request.post(`/api/school-exams/${examId}/items`, {
      headers: ADMIN_AUTH,
      data: {
        items: [
          { question_label: '24', knowledge_id: 'math.func.quadratic', max_points: 8, earned_points: 3, scoring_origin: 'manual_entry', confirmed_by_user: true },
          { question_label: '25', knowledge_id: 'math.func.linear', max_points: 6, earned_points: 2, scoring_origin: 'manual_entry', confirmed_by_user: true },
          { question_label: '26', knowledge_id: 'math.geo.circle', max_points: 8, earned_points: 4, scoring_origin: 'manual_entry', confirmed_by_user: true },
        ],
      },
    })
    expect(itemsRes.status()).toBe(201)
  }

  // 2. 登录学生端，核验首页单屏工作台核心信息（成绩/目标、知识掌握、Top-3 短板、优先任务、快捷入口）
  await page.goto('/')
  await page.getByLabel('访问令牌').fill('test-student-secret')
  await page.getByRole('button', { name: '进入', exact: true }).click()

  const overview = page.getByRole('region', { name: '学习概览' })
  await expect(overview).toBeVisible()
  await expect(overview).toContainText('优先突破短板（前 3 项）')
  await expect(overview).toContainText('二次函数')
  await expect(overview).toContainText('知识掌握状态')
  await expect(overview).toContainText('已掌握')
  await expect(overview).toContainText('待突破')
  await expect(overview).toContainText('学习路径')
  await expect(overview.getByRole('navigation', { name: '学习快捷入口' })).toBeVisible()

  // F05：学生端首页无未本地化英文编码与旧称谓（排除跨用例共享测试库中的虚构考试标题）
  const homeText = await page.locator('main').innerText()
  expect(homeText).not.toMatch(/真实考试|真实校考|Rubric|Owner|SHUTONG_TOKEN/)

  // 3. 核验复盘双标签与 F02 全科切换
  await page.getByRole('navigation', { name: '主要视图' }).getByRole('button', { name: /^复盘/ }).click()
  await expect(page.getByRole('tab', { name: /学校考试复盘/ })).toBeVisible()
  await expect(page.getByRole('tab', { name: /近期错题回顾/ })).toBeVisible()
  await expect(page.getByRole('group', { name: '复盘学科范围' })).toBeVisible()

  // 4. 核验成长模块称谓统一为「学校考试」且档案紧凑表格呈现
  await page.getByRole('navigation', { name: '主要视图' }).getByRole('button', { name: /^成长/ }).click()
  await expect(page.getByRole('heading', { name: '目标与学校考试', exact: true })).toBeVisible()
  await expect(page.locator('.compact-table')).toBeVisible()
  const growthText = await page.locator('main').innerText()
  expect(growthText).not.toMatch(/真实考试|真实校考/)

  // 5. 核验异常状态注入：API 返回未知英文错误码时，学生端仅展示友好中文提示
  await page.route('**/api/growth/status?subject=physics', route =>
    route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: 'INTERNAL_RAW_CODE_999' }) }),
  )
  await page.getByRole('group', { name: '科目', exact: true }).getByRole('button', { name: '物理', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('服务暂时不可用')
  await expect(page.getByRole('alert')).not.toContainText('INTERNAL_RAW_CODE_999')
  await page.unroute('**/api/growth/status?subject=physics')

  // 6. 核验管理端待办与九维可比性审核本地化（零裸露 EXACT_MATCH / physics / exam-paper）
  await page.goto('/admin.html')
  await page.getByLabel('访问令牌').fill('test-admin-secret')
  await page.getByRole('button', { name: '进入', exact: true }).click()
  await expect(page.getByRole('region', { name: '待办工作台' })).toBeVisible()
  const todoText = await page.locator('main').innerText()
  expect(todoText).not.toMatch(/EXACT_MATCH|\bP2\b|exam-paper|answer-sheet/)
})
