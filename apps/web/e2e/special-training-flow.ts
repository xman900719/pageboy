import AxeBuilder from '@axe-core/playwright'
import { expect, type APIRequestContext, type Page } from '@playwright/test'
import { createP2Fixtures, p2Get, studentHeaders } from './special-training-fixtures'

type Step = (name: string, body: () => Promise<void>) => Promise<void>
type Session = {
  id: string; stage: string; status: string; revision: number; used_ms: number;
  goal_id: string; source_item_id: string; predecessor_id: string | null;
  items: Array<{ id: string; question_version_id: string; draft: string; attempt_id: string;
    rubric?: unknown[]; reference_answer?: string; rubric_hash?: string; ethics_steps?: Record<string, string> }>;
  result?: { complete: boolean; passed: boolean | null; earned: string; max_points: string };
}

export async function exerciseP2(page: Page, request: APIRequestContext, step: Step,
  evidence: (page: Page, name: string) => Promise<void>) {
  let fixture!: Awaited<ReturnType<typeof createP2Fixtures>>
  let correction!: Session, variation!: Session, timed!: Session, ethics!: Session
  let originalFacts: unknown, originalProfile: unknown
  const math = page.getByRole('region', { name: '数学函数专项训练', exact: true })
  const ethicsPanel = page.getByRole('region', { name: '道法开卷专项训练', exact: true })
  const actions = async (label: string, action: string, panel = math) => {
    const result = page.waitForResponse(r => /\/api\/practice\/p2\/sessions\/[^/]+\/action$/.test(r.url()) &&
      r.request().method() === 'POST' && r.request().postDataJSON()?.action === action)
    await panel.getByRole('button', { name: label, exact: true }).click()
    const response = await result
    expect(response.ok(), await response.text()).toBeTruthy()
    return await response.json() as Session
  }
  const begin = async (label: string, panel = math) => {
    const result = page.waitForResponse(r => r.url().endsWith('/api/practice/p2/sessions') && r.request().method() === 'POST')
    await panel.getByRole('button', { name: label, exact: true }).click()
    const response = await result
    expect(response.ok(), await response.text()).toBeTruthy()
    return await response.json() as Session
  }
  const login = async () => {
    await page.goto('/')
    await page.getByLabel('访问令牌').fill('test-student-secret')
    await page.getByRole('button', { name: '进入', exact: true }).click()
  }
  const openMath = async () => {
    await page.getByRole('navigation', { name: '主要视图' }).getByRole('button', { name: /^成长/ }).click()
    await page.getByRole('group', { name: '科目', exact: true }).getByRole('button', { name: '数学', exact: true }).click()
    await page.getByRole('button', { name: /当前关注重点/ }).click()
    await page.getByRole('button', { name: '进入函数专项训练', exact: true }).click()
    await expect(math).toBeVisible()
  }

  await step('01 准备隔离虚构题源并从 P1 目标进入专项', async () => {
    fixture = await createP2Fixtures(request)
    originalFacts = (await p2Get(request, '/api/growth/status?subject=math')).school_exams
    originalProfile = await p2Get(request, '/api/guidance/profile?subject=math')
    await login()
    await openMath()
    await math.getByLabel('原校考失分问题', { exact: true }).selectOption(fixture.sourceItemId)
    await expect(math).toContainText('已关联学科目标')
    await evidence(page, 'p2-entry')
  })

  await step('02 完成纠错与同类变式并核对持久关联', async () => {
    correction = await begin('开始纠错训练')
    expect(correction.goal_id).toBe(fixture.goalId)
    expect(correction.source_item_id).toBe(fixture.sourceItemId)
    expect(correction.items[0].id).toBe('source')
    await actions('继续作答', 'resume')
    await math.getByLabel('原校考题修正作答', { exact: true }).fill('虚构测试数据：修正原校考作答，补写函数定义与结论。')
    await math.getByLabel('错误原因及修正说明', { exact: true }).fill('虚构测试数据：原作答遗漏理由，现已补上。')
    correction = await actions('手动封卷', 'seal')
    expect(correction.status).toBe('sealed')
    await math.getByRole('button', { name: '进入同类变式', exact: true }).click()
    await math.getByRole('checkbox', { name: fixture.math[0].label, exact: true }).check()
    variation = await begin('开始同类变式')
    expect(variation.predecessor_id).toBe(correction.id)
    expect(variation.goal_id).toBe(fixture.goalId)
    expect(variation.source_item_id).toBe(fixture.sourceItemId)
    await actions('继续作答', 'resume')
    await math.getByLabel('第1题作答', { exact: true }).fill('虚构测试数据：同类变式先独立推理，再核对参考内容。')
    await expect(math.getByText('查看参考答案与采分要求', { exact: true })).toHaveCount(0)
    variation = await actions('手动封卷', 'seal')
    expect(variation.status).toBe('sealed')
    expect(variation.items[0].reference_answer).toContain('参考答案')
    const restored = await p2Get(request, `/api/practice/p2/sessions/${variation.id}`)
    expect(restored.predecessor_id).toBe(correction.id)
    expect(restored.items[0].draft).toContain('同类变式先独立推理')
    await evidence(page, 'p2-stages')
  })

  await step('03 开始未曝光保留题检验并核验答案隔离', async () => {
    await math.getByRole('button', { name: '进入限时独立检验', exact: true }).click()
    for (const q of fixture.math.filter(q => q.pool === 'reserved')) {
      await math.getByRole('checkbox', { name: `${q.label} · 预算900秒`, exact: true }).check()
    }
    await expect(math).toContainText('所选题预算 1800 / 1800秒')
    timed = await begin('开始限时独立检验')
    expect(timed.predecessor_id).toBe(variation.id)
    expect(timed.items).toHaveLength(2)
    expect(timed.items.every(item => !('reference_answer' in item) && !('rubric' in item))).toBeTruthy()
    timed = await actions('继续作答', 'resume')
    await expect(math.getByText('查看参考答案与采分要求', { exact: true })).toHaveCount(0)
    await expect(math.getByRole('spinbutton')).toHaveCount(0)
    const blocked = await request.post(`/api/practice/p2/sessions/${timed.id}/self-check`, {
      headers: studentHeaders, data: { item_id: timed.items[0].id, scores: { s1: '5', s2: '5' }, rubric_hash: 'unknown' },
    })
    expect(blocked.status()).toBe(403)
    const wrong = await p2Get(request, '/api/practice/wrong-attempts?subject=math')
    for (const q of fixture.math.filter(q => q.pool === 'reserved')) expect(JSON.stringify(wrong)).not.toContain(q.label)
    const normal = await request.get('/api/practice/next?subject=math', { headers: studentHeaders })
    expect([200, 404]).toContain(normal.status())
    if (normal.ok()) expect(fixture.math.filter(q => q.pool === 'reserved').map(q => q.id)).not.toContain((await normal.json()).question_version_id)
    // A completed ordinary training item remains eligible for its own reference answer.
    expect((await request.get(`/api/practice/attempts/${variation.items[0].attempt_id}/reference`, { headers: studentHeaders })).ok()).toBeTruthy()
    await evidence(page, 'p2-answer-guard')
  })

  await step('04 保存草稿、暂停及刷新后主动恢复计时', async () => {
    await math.getByLabel('第1题作答', { exact: true }).fill('虚构测试数据：限时第一题已保存推理。')
    await math.getByLabel('第2题作答', { exact: true }).fill('虚构测试数据：限时第二题已保存推理。')
    await math.getByRole('button', { name: '保存当前作答', exact: true }).click()
    await expect(math.getByRole('status').filter({ hasText: '草稿已保存到服务端' })).toBeVisible()
    timed = await actions('暂停并保存', 'pause')
    const pausedMs = timed.used_ms
    expect(pausedMs).toBeGreaterThanOrEqual(0)
    expect(timed.status).toBe('paused')
    await expect(math.getByLabel('第1题作答', { exact: true })).toHaveCount(0)
    await login()
    await openMath()
    await math.getByLabel('已保存专项会话', { exact: true }).selectOption(timed.id)
    await math.getByRole('button', { name: '恢复所选会话', exact: true }).click()
    await expect(math).toContainText('限时独立检验 · 已暂停')
    const restored = await p2Get(request, `/api/practice/p2/sessions/${timed.id}`)
    expect(restored.used_ms).toBe(pausedMs)
    expect(restored.items.map((item: { draft: string }) => item.draft)).toEqual(timed.items.map(item => item.draft))
    timed = await actions('继续作答', 'resume')
    await expect(math.getByLabel('第1题作答', { exact: true })).toHaveValue('虚构测试数据：限时第一题已保存推理。')
    await expect(math.getByLabel('第2题作答', { exact: true })).toHaveValue('虚构测试数据：限时第二题已保存推理。')
    await evidence(page, 'p2-restored')
  })

  await step('05 手动封卷冻结草稿并拒绝迟到覆盖', async () => {
    timed = await actions('手动封卷', 'seal')
    expect(timed.status).toBe('sealed')
    expect(timed.items.every(item => item.draft.includes('已保存推理'))).toBeTruthy()
    expect(timed.items.every(item => item.attempt_id && item.rubric?.length && item.reference_answer)).toBeTruthy()
    const late = await request.post(`/api/practice/p2/sessions/${timed.id}/draft`, {
      headers: studentHeaders, data: { item_id: timed.items[0].id, answer: '迟到覆盖不得保存', expected_revision: timed.revision },
    })
    expect(late.status()).toBe(409)
    const frozen = await p2Get(request, `/api/practice/p2/sessions/${timed.id}`)
    expect(frozen.items.map((item: { draft: string }) => item.draft)).toEqual(timed.items.map(item => item.draft))
    const reference = await request.get(`/api/practice/attempts/${timed.items[0].attempt_id}/reference`, { headers: studentHeaders })
    expect(reference.ok()).toBeTruthy()
    const bypass = await request.post(`/api/practice/attempts/${timed.items[0].attempt_id}/self-assessment`, {
      headers: studentHeaders, data: { self_earned_points: 10 },
    })
    expect(bypass.status()).toBe(403)
    await evidence(page, 'p2-sealed')
  })

  await step('06 逐采分点自检并核对真实校考未被改写', async () => {
    for (const [i, item] of timed.items.entries()) {
      const q = fixture.math.find(q => q.id === item.question_version_id)!
      await math.getByLabel(`${q.requirements[0]}（满分5）`, { exact: true }).fill('5')
      await math.getByLabel(`${q.requirements[1]}（满分5）`, { exact: true }).fill('3.5')
      const saved = page.waitForResponse(r => r.url().endsWith(`/${timed.id}/self-check`) && r.request().method() === 'POST')
      await math.getByRole('button', { name: `保存第${i + 1}题自检`, exact: true }).click()
      expect((await saved).ok()).toBeTruthy()
    }
    await expect(math.getByRole('region', { name: '训练自检结果' })).toContainText('训练达标，等待考试验证')
    const checked = await p2Get(request, `/api/practice/p2/sessions/${timed.id}`)
    expect(checked.result).toMatchObject({ complete: true, passed: true })
    expect(Number(checked.result.earned)).toBe(17)
    expect(Number(checked.result.max_points)).toBe(20)
    expect((await p2Get(request, '/api/growth/status?subject=math')).school_exams).toEqual(originalFacts)
    expect(await p2Get(request, '/api/guidance/profile?subject=math')).toEqual(originalProfile)
    await evidence(page, 'p2-self-check')
  })

  await step('07 道法四环节保存恢复且个人标注不覆盖索引', async () => {
    await page.getByRole('group', { name: '科目', exact: true }).getByRole('button', { name: '道法', exact: true }).click()
    await expect(ethicsPanel).toBeVisible()
    await expect(ethicsPanel).toContainText('正式知识点映射待审核')
    await ethicsPanel.getByRole('checkbox', { name: fixture.ethics[0].label, exact: true }).check()
    ethics = await begin('开始开卷专项训练', ethicsPanel)
    ethics = await actions('继续作答', 'resume', ethicsPanel)
    const answers = { '知识检索': '虚构测试数据：查到教材课节与页码', '知识匹配及理由': '虚构测试数据：本材料与此知识相符，因为情境特征一致',
      '材料运用': '虚构测试数据：引用情境事实说明观点', '规范答题': '虚构测试数据：观点、材料分析、结论完整表达' }
    for (const [label, answer] of Object.entries(answers)) {
      await ethicsPanel.getByRole('tab', { name: new RegExp(label) }).click()
      await ethicsPanel.getByLabel(label, { exact: true }).fill(answer)
    }
    ethics = await actions('暂停并保存', 'pause', ethicsPanel)
    await login()
    await page.locator('.subject-summary-btn', { hasText: '道法' }).click()
    await page.getByRole('button', { name: /继续学习|开始开卷/ }).click()
    if (await ethicsPanel.getByLabel('已保存专项会话', { exact: true }).isVisible()) {
      await ethicsPanel.getByLabel('已保存专项会话', { exact: true }).selectOption(ethics.id)
      await ethicsPanel.getByRole('button', { name: '恢复所选会话', exact: true }).click()
    }
    await actions('继续作答', 'resume', ethicsPanel)
    for (const [label, answer] of Object.entries(answers)) {
      await ethicsPanel.getByRole('tab', { name: new RegExp(label) }).click()
      await expect(ethicsPanel.getByLabel(label, { exact: true })).toHaveValue(answer)
    }
    await ethicsPanel.locator('.p2-textbook-collapse > summary').click()
    const textbook = ethicsPanel.getByRole('region', { name: '道法教材索引与个人标注' })
    const entry = fixture.ethics[0].entry
    await textbook.getByLabel('教材册次').selectOption(entry.book_id)
    await textbook.getByLabel('教材页码', { exact: true }).fill(String(entry.page))
    await textbook.getByRole('button', { name: `${entry.chapter} · 第 ${entry.page} 页`, exact: true }).click()
    await textbook.getByLabel('检索词（用顿号分隔）').fill('虚构P2标注')
    await textbook.getByLabel('答题提醒', { exact: true }).fill('虚构测试数据：个人提醒与正式索引分开')
    await textbook.getByRole('button', { name: '保存个人标注', exact: true }).click()
    await expect(textbook.getByRole('status')).toContainText('个人标注已保存')
    expect(await p2Get(request, '/api/student/textbook-index')).toEqual(fixture.textbookIndex)
    ethics = await actions('手动封卷', 'seal', ethicsPanel)
    expect(ethics.items[0].ethics_steps).toEqual({ retrieval: answers['知识检索'], matching: answers['知识匹配及理由'],
      application: answers['材料运用'], expression: answers['规范答题'] })
    expect(ethics.result?.passed).toBeNull()
    await evidence(page, 'p2-ethics-restored')
  })

  await step('08 检查专项页面无障碍及横竖屏布局', async () => {
    const audit = await new AxeBuilder({ page }).include('.p2-training').withTags(['wcag2a', 'wcag2aa']).analyze()
    expect(audit.violations).toEqual([])
    for (const size of [{ width: 810, height: 1080 }, { width: 1080, height: 810 }]) {
      await page.setViewportSize(size)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy()
      await expect(ethicsPanel).toBeVisible()
    }
    await evidence(page, 'p2-layout')
  })

  return fixture
}
