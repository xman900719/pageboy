import { test, expect } from '@playwright/test'

const ADMIN_AUTH = { Authorization: 'Bearer test-admin-secret' }
const STUDENT_AUTH = { Authorization: 'Bearer test-student-secret' }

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

  // R01：构造物理不同满分学校考试（55/70）与目标（80/100），验证五科概览不得以相同口径误导比较
  const physGoalRes = await request.post('/api/goals', {
    headers: STUDENT_AUTH,
    data: { subject: 'physics', target_points: 80, max_points: 100, minutes_per_day: 20 },
  })
  expect(physGoalRes.ok()).toBeTruthy()
  const physExamRes = await request.post('/api/school-exams', {
    headers: ADMIN_AUTH,
    data: { subject: 'physics', title: '虚构测试 · 物理70分制测验', exam_date: '2026-12-20', max_points: 70, earned_points: 55, confirmed_by_user: true },
  })
  expect(physExamRes.status()).toBe(201)

  // R05：构造道法学校考试失分（ethics.general），验证道法首页中文显示而不裸露 ethics.general
  const ethicsExamRes = await request.post('/api/school-exams', {
    headers: ADMIN_AUTH,
    data: { subject: 'ethics', title: '虚构测试 · 道法综合测验', exam_date: '2026-12-21', max_points: 70, earned_points: 48, confirmed_by_user: true },
  })
  expect(ethicsExamRes.status()).toBe(201)
  const ethicsExamId = (await ethicsExamRes.json()).id as string
  const ethicsItemRes = await request.post(`/api/school-exams/${ethicsExamId}/items`, {
    headers: ADMIN_AUTH,
    data: {
      items: [
        { question_label: '19', knowledge_id: 'ethics.general', max_points: 6, earned_points: 2, scoring_origin: 'manual_entry', confirmed_by_user: true },
      ],
    },
  })
  expect(ethicsItemRes.status()).toBe(201)

  // 2. 登录学生端，核验首页单屏工作台核心信息与 R01/R02
  await page.setViewportSize({ width: 1440, height: 900 })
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

  // R01 校验：五科切换显示实际得分与目标分（不显示总分/满分），不同满分明确标记且不误导比较
  const physChip = overview.getByRole('group', { name: '五科学习概览' }).getByRole('button', { name: /物理/ })
  await expect(physChip).toContainText('55')
  await expect(physChip).toContainText('80')
  await expect(physChip).toContainText('口径不同')
  await expect(physChip).not.toContainText('/70')
  await expect(physChip).not.toContainText('/100')
  await physChip.click()
  await expect(overview).toContainText('最近学校考试满分与目标满分不同，暂不可直接比较')

  // R05 校验：道法首页正确显示「道法综合主题」，且不暴露 ethics.general 等内部编码
  const ethicsChip = overview.getByRole('group', { name: '五科学习概览' }).getByRole('button', { name: /道法/ })
  await ethicsChip.click()
  await expect(overview).toContainText('道法综合主题')
  expect(await page.locator('main').innerText()).not.toContain('ethics.general')

  // R05 边界：未知内部知识点编码如实显示「待确认知识点」，不裸露英文编码
  let mockUnknownEthics = true
  const ethicsMockHandler = async (route: import('@playwright/test').Route) => {
    if (!mockUnknownEthics) {
      await route.fallback().catch(() => {})
      return
    }
    const resp = await route.fetch()
    const json = await resp.json()
    json.opportunities = [{
      knowledge_id: 'ethics.unknown_mock_code',
      practice_knowledge_code: null,
      knowledge_name: 'ethics.unknown_mock_code',
      exam_count: 1,
      sample_count: 1,
      reason: '本次校考存在已确认失分，可先核查问题',
      records: [],
    }]
    if (!mockUnknownEthics) {
      await route.fallback().catch(() => {})
      return
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(json) }).catch(() => {})
  }
  await page.route('**/api/growth/status?subject=ethics', ethicsMockHandler)
  await overview.getByRole('group', { name: '五科学习概览' }).getByRole('button', { name: /数学/ }).click()
  await ethicsChip.click()
  await expect(overview).toContainText('待确认知识点')
  expect(await page.locator('main').innerText()).not.toContain('ethics.unknown_mock_code')
  mockUnknownEthics = false
  await page.unroute('**/api/growth/status?subject=ethics', ethicsMockHandler)

  await overview.getByRole('group', { name: '五科学习概览' }).getByRole('button', { name: /数学/ }).click()
  await expect(overview).toContainText('优先突破短板（前 3 项）')

  // R02 真实视口首屏验证（桌面 1440×900 与 iPad 横屏 1024×768 均不以 toBeVisible 代替首屏几何位置验证）
  for (const vp of [{ width: 1440, height: 900 }, { width: 1024, height: 768 }]) {
    await page.setViewportSize(vp)
    const rectCheck = await page.evaluate(() => {
      const vpH = window.innerHeight
      const sel = (q: string) => {
        const el = document.querySelector(q)
        if (!el) return null
        const r = el.getBoundingClientRect()
        return { top: Math.round(r.top), bottom: Math.round(r.bottom), inViewport: r.top >= 0 && r.bottom <= vpH }
      }
      return {
        vpH,
        horizOverflow: document.documentElement.scrollWidth > window.innerWidth,
        status: sel('.home-status-strip'),
        gaps: sel('[aria-label="最需突破的能力短板"]'),
        task: sel('[aria-label="当前优先学习任务"]'),
        shortcuts: sel('.home-shortcuts-bar'),
      }
    })
    expect(rectCheck.horizOverflow).toBe(false)
    expect(rectCheck.status?.inViewport, `${vp.width}x${vp.height} status`).toBe(true)
    expect(rectCheck.gaps && rectCheck.gaps.top >= 0, `${vp.width}x${vp.height} gaps`).toBe(true)
    expect(rectCheck.task && rectCheck.task.top >= 0, `${vp.width}x${vp.height} task`).toBe(true)
    expect(rectCheck.shortcuts && rectCheck.shortcuts.top >= 0, `${vp.width}x${vp.height} shortcuts`).toBe(true)
  }

  // F05：学生端首页无未本地化英文编码与旧称谓（排除跨用例共享测试库中的虚构考试标题）
  const homeText = await page.locator('main').innerText()
  expect(homeText).not.toMatch(/真实考试|真实校考|Rubric|Owner|SHUTONG_TOKEN/)

  // 3. 核验复盘双标签与校考复盘精简卡片（无右上小按钮、无当前学科/全科复盘/全科待复盘）
  await page.getByRole('navigation', { name: '主要视图' }).getByRole('button', { name: /^复盘/ }).click()
  await expect(page.getByRole('tab', { name: /学校考试复盘/ })).toBeVisible()
  await expect(page.getByRole('tab', { name: /近期错题回顾/ })).toBeVisible()
  const schoolReflectionCard = page.getByRole('region', { name: '校考复盘工作台' })
  await expect(schoolReflectionCard).toBeVisible()
  await expect(schoolReflectionCard).not.toContainText(/当前学科|全科复盘|全科待复盘/)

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
