import AxeBuilder from '@axe-core/playwright'
import { expect, type APIRequestContext, type Page } from '@playwright/test'
import { adminHeaders, p2Get, p2Post, studentHeaders } from './special-training-fixtures'
import { exerciseP2 } from './special-training-flow'

type Step = (name: string, body: () => Promise<void>) => Promise<void>

export async function exerciseP3(
  page: Page,
  request: APIRequestContext,
  step: Step,
  evidence: (page: Page, name: string) => Promise<void>,
) {
  let prevItemId = ''
  let later1ItemId = ''
  let later2ItemId = ''
  const marker = `P3-${Date.now()}`

  const fixture = await exerciseP2(page, request, step, async () => {})

  await step('09 补录两次后续真实校考与非专项学科失分复盘', async () => {
    const obs0 = await p2Get(request, '/api/student/growth/observations?subject=math')
    expect(obs0.threads.length).toBeGreaterThanOrEqual(1)
    const matchingThreads = obs0.threads.filter(
      (thread: { anchor: { item_id: string } }) => thread.anchor.item_id === fixture.sourceItemId,
    )
    expect(matchingThreads).toHaveLength(1)
    const mathThread = matchingThreads[0]
    prevItemId = mathThread.anchor.item_id
    expect(['passed', 'needs_remediation']).toContain(mathThread.latest_training_status)

    // 两次后续校考日期均晚于今日训练完成日（2026-12-06 -> 2026-12-20, 2026-12-28）
    const exam2 = await p2Post(
      request,
      '/api/school-exams',
      {
        subject: 'math',
        title: `${marker}后续校考一`,
        exam_date: '2026-12-20',
        earned_points: 86,
        max_points: 100,
        confirmed_by_user: true,
      },
      true,
    )
    const items2 = await p2Post(
      request,
      `/api/school-exams/${exam2.id}/items`,
      {
        items: [
          {
            question_label: `${marker}-L1`,
            knowledge_id: mathThread.anchor.knowledge_code,
            earned_points: 9,
            max_points: mathThread.anchor.max_points,
            scoring_origin: 'manual_entry',
          },
        ],
      },
      true,
    )
    later1ItemId = items2.items[0].id

    const exam3 = await p2Post(
      request,
      '/api/school-exams',
      {
        subject: 'math',
        title: `${marker}后续校考二`,
        exam_date: '2026-12-28',
        earned_points: 88,
        max_points: 100,
        confirmed_by_user: true,
      },
      true,
    )
    const items3 = await p2Post(
      request,
      `/api/school-exams/${exam3.id}/items`,
      {
        items: [
          {
            question_label: `${marker}-L2`,
            knowledge_id: mathThread.anchor.knowledge_code,
            earned_points: 8,
            max_points: mathThread.anchor.max_points,
            scoring_origin: 'manual_entry',
          },
        ],
      },
      true,
    )
    later2ItemId = items3.items[0].id

    // 非专项学科（物理）失分题
    const phyExam = await p2Post(
      request,
      '/api/school-exams',
      {
        subject: 'physics',
        title: `${marker}物理校考`,
        exam_date: '2026-12-10',
        earned_points: 60,
        max_points: 80,
        confirmed_by_user: true,
      },
      true,
    )
    await p2Post(
      request,
      `/api/school-exams/${phyExam.id}/items`,
      {
        items: [
          {
            question_label: `${marker}-PHY`,
            knowledge_id: 'physics.mechanics.force',
            earned_points: 3,
            max_points: 6,
            scoring_origin: 'manual_entry',
          },
        ],
      },
      true,
    )
    await evidence(page, 'p3-exams-created')
  })

  await step('10 管理端待审核队列载入并完成九维审核（可比与不可比）', async () => {
    await page.goto('/admin.html')
    await page.getByLabel('访问令牌').fill('test-admin-secret')
    await page.getByRole('button', { name: '进入', exact: true }).click()
    await page.getByRole('navigation', { name: '管理视图' }).getByRole('button', { name: /^学校考试/ }).click()
    await page.getByRole('tab', { name: /九维可比性审核/ }).click()

    const reviewDetails = page.locator('section[aria-label="校考可比性审核"]')
    await reviewDetails.getByRole('button', { name: '刷新待审与审核记录', exact: true }).click()

    const queue = reviewDetails.getByRole('region', { name: '待人工九维审核队列', exact: true })
    await expect(queue).toBeVisible()
    await expect(queue).toContainText(`${marker}后续校考一`)
    await expect(queue).toContainText(`${marker}后续校考二`)

    // 载入第一组配对并核实九维与复选框已强制清空
    const firstCard = queue.locator('button.wb-list-item')
      .filter({ hasText: `${fixture.marker}函数失分题` })
      .filter({ hasText: `${marker}-L1` })
    await expect(firstCard).toHaveCount(1)
    await firstCard.click()
    await expect(reviewDetails.getByLabel('前次考试条目')).toHaveValue(fixture.sourceItemId)
    await expect(reviewDetails.getByLabel('后次考试条目')).toHaveValue(later1ItemId)
    const dimLabels = [
      '学科',
      '知识点',
      '题型',
      '小问及能力要求',
      '评分规则',
      '满分',
      '难度依据',
      '开闭卷条件',
      '试卷来源',
    ]
    for (const label of dimLabels) {
      const dimBox = reviewDetails.locator('.cmp-dim-list details', { hasText: label })
      if (!(await dimBox.evaluate(el => (el as HTMLDetailsElement).open))) {
        await dimBox.locator('summary').click()
      }
      await expect(reviewDetails.getByLabel(`${label}依据`, { exact: true })).toHaveValue('')
      await expect(reviewDetails.getByLabel(`${label}已核实可比`, { exact: true })).not.toBeChecked()
      await reviewDetails.getByLabel(`${label}依据`, { exact: true }).fill('人工逐项核实一致')
      await reviewDetails.getByLabel(`${label}已核实可比`, { exact: true }).check()
    }
    await reviewDetails.getByLabel('审核理由', { exact: true }).fill('同考点同满分同要求，可比')
    const saveRes1 = page.waitForResponse(
      r => r.url().endsWith('/api/admin/growth/comparisons') && r.request().method() === 'POST',
    )
    await reviewDetails.getByRole('button', { name: '确认可比', exact: true }).click()
    const saved1 = await saveRes1
    expect(saved1.ok()).toBeTruthy()
    expect(saved1.request().postDataJSON()).toMatchObject({
      previous_item_id: fixture.sourceItemId, later_item_id: later1ItemId,
    })

    // 载入第二组配对并判定不可比
    const secondCard = queue.locator('button.wb-list-item')
      .filter({ hasText: `${fixture.marker}函数失分题` })
      .filter({ hasText: `${marker}-L2` })
    await expect(secondCard).toHaveCount(1)
    await secondCard.click()
    await expect(reviewDetails.getByLabel('前次考试条目')).toHaveValue(fixture.sourceItemId)
    await expect(reviewDetails.getByLabel('后次考试条目')).toHaveValue(later2ItemId)
    await reviewDetails.getByLabel('审核理由', { exact: true }).fill('题干条件差异大，不可比')
    const saveRes2 = page.waitForResponse(
      r => r.url().endsWith('/api/admin/growth/comparisons') && r.request().method() === 'POST',
    )
    await reviewDetails.getByRole('button', { name: '拒绝比较／撤销', exact: true }).click()
    const saved2 = await saveRes2
    expect(saved2.ok()).toBeTruthy()
    expect(saved2.request().postDataJSON()).toMatchObject({
      previous_item_id: fixture.sourceItemId, later_item_id: later2ItemId,
    })
    await evidence(page, 'p3-admin-reviewed')
  })

  await step('11 学生成长页核验五科效果观察闭环、三类证据隔离与无障碍', async () => {
    await page.goto('/')
    await page.getByLabel('访问令牌').fill('test-student-secret')
    await page.getByRole('button', { name: '进入', exact: true }).click()
    await page.getByRole('navigation', { name: '主要视图' }).getByRole('button', { name: /^成长/ }).click()
    await page.getByRole('button', { name: /效果观察闭环/ }).click()

    const panel = page.getByRole('region', { name: '学习效果观察闭环', exact: true })
    await expect(panel).toBeVisible()
    const anchorTab = panel.getByRole('tab').filter({ hasText: `${fixture.marker}函数失分题` }).first()
    await expect(anchorTab).toBeVisible()
    await anchorTab.click()
    const mathAnchor = panel.getByRole('article', {
      name: `校考失分锚点 ${fixture.marker}校考 第${fixture.marker}函数失分题题`, exact: true,
    })
    await expect(mathAnchor).toHaveCount(1)
    await expect(mathAnchor).toContainText(`${marker}后续校考一`)
    await expect(mathAnchor).toContainText('人工核实可比（学校考试事实）')
    await expect(mathAnchor).toContainText('得分高于前次')
    await expect(mathAnchor).toContainText(`${marker}后续校考二`)
    await expect(mathAnchor).toContainText('人工判定不可比／证据不足')
    await page.getByRole('button', { name: /独立复测/ }).click()
    await expect(page.getByRole('region', { name: '独立未见题复测' })).toContainText(/可观察对比：基线 → 复测|证据不足，无法比较/)
    await page.getByRole('button', { name: /效果观察闭环/ }).click()

    // 确认三类证据隔离与答案保护（观察接口绝无泄露）
    const obsMath = await p2Get(request, '/api/student/growth/observations?subject=math')
    const rawMath = JSON.stringify(obsMath)
    expect(rawMath).not.toContain('missing_steps')
    expect(rawMath).not.toContain('reference_answer')
    const matchingThreads = obsMath.threads.filter(
      (thread: { anchor: { item_id: string } }) => thread.anchor.item_id === fixture.sourceItemId,
    )
    expect(matchingThreads).toHaveLength(1)
    expect(matchingThreads[0].later_comparisons.length).toBe(2)
    expect(matchingThreads[0].later_comparisons).toEqual(expect.arrayContaining([
      expect.objectContaining({ previous_item_id: fixture.sourceItemId, later_item_id: later1ItemId }),
      expect.objectContaining({ previous_item_id: fixture.sourceItemId, later_item_id: later2ItemId }),
    ]))

    await evidence(page, 'p3-student-math')

    // 切换道法与物理验证五科衔接
    await page.getByRole('group', { name: '科目', exact: true }).getByRole('button', { name: '道法', exact: true }).click()
    await expect(panel).toContainText('道法知识点映射当前处于人工待审核状态')
    await expect(panel).toContainText('道法独立开卷训练')
    await evidence(page, 'p3-student-ethics')

    await page.getByRole('group', { name: '科目', exact: true }).getByRole('button', { name: '物理', exact: true }).click()
    await expect(panel).toContainText('非专项训练学科')
    await expect(panel).toContainText('待完成校考复盘')

    // 验证列表项 ID 与 API 一致
    expect(prevItemId).toBeTruthy()
    expect(later1ItemId).toBeTruthy()
    expect(later2ItemId).toBeTruthy()

    await page.evaluate(() => Promise.allSettled(Array.from(document.getAnimations()).map(a => a.finished)))
    const a11y = await new AxeBuilder({ page }).include('.p3-observation-card').withTags(['wcag2a', 'wcag2aa']).analyze()
    expect(a11y.violations).toEqual([])
    await evidence(page, 'p3-student-physics-a11y')
  })

  // 验证 P1 既有利润/成长接口与管理端 API 无异常
  const adminCheck = await request.get('/api/admin/growth/comparisons', { headers: adminHeaders })
  expect(adminCheck.ok()).toBeTruthy()
  const stuCheck = await request.get('/api/student/growth/comparisons?subject=math', { headers: studentHeaders })
  expect(stuCheck.ok()).toBeTruthy()
}
