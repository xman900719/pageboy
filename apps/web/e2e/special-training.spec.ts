import { test } from '@playwright/test'
import { exerciseP2 } from './special-training-flow'

test('P2 完整专项训练链不改变校考或客观画像（虚构临时测试数据）', async ({ page, request }) => {
  test.setTimeout(180_000)
  await exerciseP2(page, request, (name, body) => test.step(name, body), async () => {})
})
