import { test, expect, evidence } from '../support/test'
import { syntheticPaper } from '../fixtures/synthetic-pdf'

// Real isolated test API and UI. No production URL, credentials, browser collection or API mocks.
if (process.env.ACCEPTANCE_NEGATIVE !== '1') {
  test('A02 K12100：隔离状态、离线回退及 iPad 布局', async ({ page }) => {
    const exam = page.getByRole('region', { name: '学校考试总分' })
    const sync = page.getByRole('region', { name: '全科校考同步中心' })
    const download = sync.getByRole('button', { name: '从 k12100 下载总分报告并同步', exact: true })
    await test.step('01 管理员登录并创建隔离测试档案', async () => {
      await page.goto('/admin.html')
      await page.getByLabel('访问令牌').fill('test-admin-secret')
      await page.getByRole('button', { name: '进入' }).click()
      const nav = page.getByRole('navigation', { name: '管理视图' })
      await expect(nav).toBeVisible()
      await nav.getByRole('button', { name: /学校考试/ }).click()
      await expect(exam.getByLabel('考试名称')).toBeVisible()
      await exam.getByLabel('考试名称').fill('虚构测试数据：K12100 报告同步验收')
      await exam.getByLabel('考试日期').fill('2026-10')
      await exam.getByRole('button', { name: '提交考试信息并建档' }).click()
      await expect(page.getByRole('status')).toContainText('全科校考档案已创建')
      await evidence(page, '01-created')
    })
    await test.step('02 进入报告同步并核验不可用门禁', async () => {
      const scores = exam.locator('#exam-panel-scores')
      await scores.getByLabel(/选择原卷文件/).setInputFiles({
        name: 'synthetic-k12100-paper.pdf', mimeType: 'application/pdf', buffer: syntheticPaper(),
      })
      await scores.getByRole('button', { name: '上传原卷', exact: true }).click()
      await expect(page.getByRole('status')).toContainText('已存入档案 exam-paper 目录')
      await scores.getByRole('button', { name: /下一步：3\. 全科校考同步/ }).click()
      await expect(sync).toBeVisible()
      await sync.getByRole('button', { name: /^k12100 报告同步/ }).click()
      await expect(download).toBeDisabled()
      await expect(sync).toContainText('本机直连不可用')
      await expect(sync).toContainText('宿主机报告执行器未就绪')
      await expect(sync.getByText('显示宿主机浏览器窗口', { exact: false })).toHaveCount(0)
      await evidence(page, '02-blocked')
    })
    await test.step('03 刷新状态并检查离线回退入口', async () => {
      const response = page.waitForResponse(r => r.url().endsWith('/api/school-exams/k12100-sync/status') && r.request().method() === 'GET')
      await sync.getByRole('button', { name: '刷新环境状态', exact: true }).click()
      const status = await response
      expect(status.ok()).toBeTruthy()
      expect(await status.json()).toMatchObject({ can_run_local: false, can_run_report: false, report_runner_ready: false, is_isolated: true })
      await expect(download).toBeDisabled()
      await sync.getByRole('button', { name: '高级设置与离线包', exact: true }).click()
      await expect(sync.getByRole('button', { name: '选择离线采集包', exact: true })).toBeEnabled()
      await evidence(page, '03-offline')
    })
    await test.step('04 横屏检查报告同步操作区', async () => {
      await page.setViewportSize({ width: 1080, height: 810 })
      await expect(download).toBeVisible()
      await expect(download).toBeDisabled()
      await expect(sync.getByRole('button', { name: '选择离线采集包', exact: true })).toBeVisible()
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
      await evidence(page, '04-landscape')
    })
  })
}
