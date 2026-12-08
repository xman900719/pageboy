import { test, evidence } from '../support/test'
import { exerciseP3 } from '../../e2e/effect-observation-flow'

test('P3 效果观察闭环：数学训练、两次后续校考、九维审核、道法与非专项复盘（虚构测试数据，真实 API 隔离临时库）', async ({ page, request }) => {
  test.setTimeout(240_000)
  await exerciseP3(page, request, (name, body) => test.step(name, body), evidence)
})
