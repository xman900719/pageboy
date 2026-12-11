














import { test, expect, type Page } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'

const ADMIN_TOKEN = 'test-admin-secret'
const STUDENT_TOKEN = 'test-student-secret'
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']



async function enterSpace(page: Page): Promise<void> {
  await page.goto('/')
  await page.getByLabel('访问令牌').fill(STUDENT_TOKEN)
  await page.getByRole('button', { name: '进入' }).click()
  await expect(page.getByRole('navigation', { name: '主要视图' })).toBeVisible()
}

async function enterAdminSpace(page: Page): Promise<void> {
  await page.goto('/admin.html')
  await page.getByLabel('访问令牌').fill(ADMIN_TOKEN)
  await page.getByRole('button', { name: '进入' }).click()
  await expect(page.getByRole('navigation', { name: '管理视图' })).toBeVisible()
}

function navTab(page: Page, label: RegExp) {
  return page.getByRole('navigation', { name: '主要视图' }).getByRole('button', { name: label })
}


function firstDetail(node: { failureSummary?: string }): string {
  const detail = node.failureSummary?.split('\n').find(line => line.trim() !== '' && !line.startsWith('Fix'))
  return (detail ?? '').trim().slice(0, 200)
}



async function settleAnimations(page: Page): Promise<void> {
  await page.evaluate(() =>
    Promise.allSettled(Array.from(document.getAnimations()).map(animation => animation.finished)),
  )
}




async function scanAndReport(page: Page, view: string): Promise<void> {
  await settleAnimations(page)
  const results = await new AxeBuilder({ page }).withTags(TAGS).analyze()

  const lines: string[] = [`[a11y] ${view}：${results.violations.length} 条违规规则（wcag2a/2aa/21a/21aa）`]
  for (const violation of results.violations) {
    lines.push(
      `[a11y] ${view} | rule=${violation.id} | impact=${violation.impact ?? 'unknown'} | nodes=${violation.nodes.length} | ${violation.help}`,
    )
    for (const node of violation.nodes) {
      lines.push(`[a11y]   target=${JSON.stringify(node.target)} | html=${node.html.slice(0, 120)}`)
      const detail = firstDetail(node)
      if (detail) lines.push(`[a11y]   detail=${detail}`)
    }
  }
  if (results.incomplete.length > 0) {
    lines.push(`[a11y] ${view}：另 ${results.incomplete.length} 条待人工复核（incomplete，不计入门禁）`)
    for (const inc of results.incomplete) {
      lines.push(`[a11y] ${view} | incomplete=${inc.id} | nodes=${inc.nodes.length} | ${inc.help}`)
    }
  }
  console.log(lines.join('\n'))

  const blocking = results.violations.filter(v => v.impact === 'critical' || v.impact === 'serious')
  expect(
    blocking.map(v => `${v.id}(${v.impact}, ${v.nodes.length} 节点)`),
    `[a11y] ${view}：不允许出现 critical/serious 违规。完整发现：\n${lines.join('\n')}`,
  ).toEqual([])
}



test('A1 练习：智能练习大厅与题目卡 WCAG A/AA 扫描', async ({ page }) => {
  await enterSpace(page)
  await page.getByRole('button', { name: /自由练习/ }).click()


  const lobby = page.getByRole('region', { name: '智能综合练习编排' })
  await expect(lobby).toBeVisible()
  await lobby.getByRole('button', { name: '3 题' }).click()
  await lobby.getByRole('button', { name: /开始本轮智能练习/ }).click()

  const card = page.getByRole('region', { name: '题目' })
  await expect(card).toBeVisible()
  await expect(card.locator('p.stem')).toContainText('虚构测试数据')

  await scanAndReport(page, 'practice')
})

test('A2 成长状态：优势不足与阶段验证面板 WCAG A/AA 扫描', async ({ page }) => {
  await enterSpace(page)
  await navTab(page, /^成长/).click()

  await expect(page.getByRole('region', { name: '学科目标与学校考试' })).toContainText('目标版本 v1')
  await page.getByRole('button', { name: /独立复测/ }).click()
  await expect(page.getByRole('region', { name: '独立未见题复测' })).toContainText('证据不足，无法比较')
  await page.getByRole('button', { name: /知识掌握/ }).click()
  await expect(page.getByRole('region', { name: '成长状态总览' })).toBeVisible()

  await scanAndReport(page, 'growth')
})

test('A3 知识点展示：图谱画布、知识合成工坊与迷雾科技树探险 WCAG A/AA 扫描', async ({ page }) => {
  await enterSpace(page)
  await page.getByRole('button', { name: /知识点图谱/ }).click()

  await expect(page.getByRole('region', { name: '知识点关系图谱展示' })).toBeVisible()
  await expect(page.getByRole('complementary', { name: '选中知识点详情' })).toBeVisible()

  await scanAndReport(page, 'knowledge')

  await page.getByRole('button', { name: /知识合成工坊/ }).click()
  await expect(page.getByRole('region', { name: '知识合成工坊操作舞台' })).toBeVisible()
  await scanAndReport(page, 'knowledge-alchemy')

  await page.getByRole('button', { name: /迷雾科技树探险/ }).click()
  await expect(page.getByRole('region', { name: '迷雾科技树探险棋盘' })).toBeVisible()
  await scanAndReport(page, 'knowledge-expedition')
})

test('A4 审核台：题源台账与人工审核工作流的 WCAG A/AA 扫描', async ({ page }) => {
  await enterAdminSpace(page)
  await page.getByRole('navigation', { name: '管理视图' }).getByRole('button', { name: /^题库/ }).click()



  const ledger = page.getByRole('region', { name: '题源台账' })
  await expect(ledger.locator('li.source-item').first()).toBeVisible()
  await expect(page.locator('#ledger-panel-sources .step-stage-body section.card')).toHaveCount(1)
  await scanAndReport(page, 'admin-sources')


  await ledger.getByRole('button', { name: /下一步：题源概览与顺序核查/ }).click()
  await page.getByRole('button', { name: /下一步：来源人工审核/ }).click()
  await expect(page.getByRole('region', { name: '来源人工审核' })).toBeVisible()
  await expect(page.locator('#ledger-panel-sources .step-stage-body section.card')).toHaveCount(1)
  await scanAndReport(page, 'admin-sources-review')

  await page.getByRole('tab', { name: /附件解析与录入/ }).click()
  await expect(page.getByRole('region', { name: '附件与解析' })).toBeVisible()
  await scanAndReport(page, 'admin-attachments')

  await page.getByRole('tab', { name: /题目审核与发布/ }).click()
  const versions = page.getByRole('region', { name: '题目草稿与发布' })
  await expect(versions).toBeVisible()

  await expect(versions.locator('.badge.qstatus-published').first()).toBeVisible()
  await scanAndReport(page, 'admin-versions')
})
