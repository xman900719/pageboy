import { test, expect, evidence } from '../support/test'
import { syntheticPaper } from '../fixtures/synthetic-pdf'

if (process.env.ACCEPTANCE_NEGATIVE === '1') {
  test('NEGATIVE_PROBE: 错误页面预期必须失败', async ({ page }) => {
    await page.goto('/admin.html')
    await expect(page.getByLabel('访问令牌')).toBeVisible()
    await evidence(page, 'negative-before')
    await expect(page.getByText('ACCEPTANCE_INTENTIONALLY_ABSENT', { exact: true }),
      'NEGATIVE_EXPECTATION_MISMATCH').toBeVisible({ timeout: 1500 })
  })
} else {
  test('A01 校考：建档、上传、生成待核明细及未确认隔离', async ({ page }) => {
    const exam = page.getByRole('region', { name: '学校考试总分' })
    await test.step('01 管理员登录并进入学校考试', async () => {
      await page.goto('/admin.html')
      await page.getByLabel('访问令牌').fill('test-admin-secret')
      await page.getByRole('button', { name: '进入' }).click()
      const nav = page.getByRole('navigation', { name: '管理视图' })
      await expect(nav).toBeVisible()
      await nav.getByRole('button', { name: /学校考试/ }).click()
      await expect(exam).toBeVisible()
      await evidence(page, '01-admin')
    })
    await test.step('02 空档案不得跳过建档；录入虚构校考', async () => {
      const create = exam.getByRole('button', { name: '＋ 新建 / 暂存档案' })
      const title = exam.getByLabel('考试名称')
      await expect(create.or(title)).toBeVisible()
      if (await create.isVisible()) await create.click()
      await expect(exam.getByRole('button', { name: /2\. 上传原卷/ })).toHaveAttribute('aria-disabled', 'true')
      await title.fill('虚构测试数据：仿人工验收数学月考')
      await exam.getByLabel('考试日期').fill('2026-10')
      await exam.getByRole('button', { name: '提交考试信息并建档' }).click()
      await expect(page.getByRole('status')).toContainText('全科校考档案已创建')
      await evidence(page, '02-created')
    })
    const scores = exam.locator('#exam-panel-scores')
    const papers = exam.locator('#exam-panel-papers')
    await test.step('03 上传合成 PDF 并推进至明细阶段', async () => {
      await scores.getByLabel(/选择原卷文件/).setInputFiles({
        name: 'synthetic-math-paper.pdf', mimeType: 'application/pdf', buffer: syntheticPaper(),
      })
      await scores.getByRole('button', { name: '上传原卷', exact: true }).click()
      await expect(page.getByRole('status')).toContainText('已存入档案 exam-paper 目录')
      await scores.getByRole('button', { name: /下一步：3\. 全科校考同步/ }).click()
      await scores.getByRole('button', { name: /^核对入档/ }).click()
      await scores.getByRole('button', { name: /下一步：进入第二阶段 · 明细提取与核对/ }).click()
      await expect(papers.getByLabel('待核对明细提取方式')).toBeVisible()
      await evidence(page, '03-uploaded')
    })
    await test.step('04 生成待核明细并核对两道题', async () => {
      await papers.getByLabel('待核对明细提取方式').selectOption('skeleton_only')
      await papers.getByRole('button', { name: '生成待核对明细' }).click()
      const desk = papers.getByRole('region', { name: '逐题明细核对台' })
      await expect(desk).toBeVisible()
      await expect(desk).toContainText('第1题')
      await expect(desk).toContainText('第2题')
      await expect(desk).toContainText('未确认 · 不进画像')
      await evidence(page, '04-pending')
    })
    await test.step('05 未确认明细不得进入正式错误分析', async () => {
      await exam.getByRole('tab', { name: /错误分析与复盘/ }).click()
      await expect(exam.locator('#exam-panel-analysis')).toContainText('待补充逐题失分明细')
      await evidence(page, '05-unconfirmed')
    })
  })
}
