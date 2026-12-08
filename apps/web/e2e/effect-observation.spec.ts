import { test } from '@playwright/test'
import { exerciseP3 } from './effect-observation-flow'

test('P3 效果观察闭环：数学三阶段、两次后续校考、九维审核、道法开卷与非专项复盘', async ({ page, request }) => {
  test.setTimeout(240_000)
  await exerciseP3(page, request, (name, body) => test.step(name, body), async () => {})
})
