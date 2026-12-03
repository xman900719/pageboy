import { test as base, expect, type Page } from '@playwright/test'

const origin = `http://127.0.0.1:${process.env.E2E_WEB_PORT ?? '5173'}`
export { expect }
export const test = base.extend<{ guard: void }>({
  guard: [async ({ page, context, request }, use) => {
    // 先确认实际经前端代理访问的是本次候选测试 API，再允许页面交互。
    const health = await request.get(`${origin}/health/live`, { maxRedirects: 0 })
    expect(health.ok(), '隔离测试 API 健康探针').toBeTruthy()
    expect(await health.json()).toMatchObject({
      status: 'alive', env: 'test', app_revision: process.env.ACCEPTANCE_SHA,
    })
    const ready = await request.get(`${origin}/health/ready`, { maxRedirects: 0 })
    expect(ready.ok(), '隔离测试 DB 就绪').toBeTruthy()
    const blocked: string[] = []
    await context.route('**/*', async route => {
      const url = new URL(route.request().url())
      if (url.origin !== origin) {
        blocked.push(url.origin)
        await route.abort()
      } else await route.continue()
    })
    await use()
    expect(blocked, '不得访问外部 HTTP 站点').toEqual([])
    if (page.url() !== 'about:blank') expect(new URL(page.url()).origin).toBe(origin)
  }, { auto: true }],
})

export async function evidence(page: Page, name: string) {
  const info = test.info()
  const file = info.outputPath(name + '.png')
  await page.screenshot({ path: file, fullPage: true, animations: 'disabled' })
  await info.attach(name, { path: file, contentType: 'image/png' })
}
