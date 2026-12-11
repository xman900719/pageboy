import { test, type Request } from '@playwright/test'
import { exerciseP2 } from './special-training-flow'

test('P2 完整专项训练链不改变校考或客观画像（虚构临时测试数据）', async ({ page, request }) => {
  test.setTimeout(180_000)
  const operation = (request: Request) => {
    if (request.method() !== 'POST') return null
    const match = new URL(request.url()).pathname.match(/\/api\/practice\/p2\/sessions\/[^/]+\/(draft|action)$/)
    if (!match) return null
    return match[1] === 'action' ? `action:${request.postDataJSON()?.action}` : 'draft'
  }
  page.on('request', request => {
    const op = operation(request)
    if (op) console.log(`P2 request ${op}`)
  })
  page.on('response', response => {
    const op = operation(response.request())
    if (op) console.log(`P2 response ${op} HTTP ${response.status()}`)
  })
  page.on('requestfailed', request => {
    const op = operation(request)
    if (op) console.log(`P2 request failed ${op}: ${request.failure()?.errorText}`)
  })
  await exerciseP2(page, request, (name, body) => test.step(name, body), async () => {})
})
