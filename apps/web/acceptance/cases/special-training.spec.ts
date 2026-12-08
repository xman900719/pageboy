import { test, evidence } from '../support/test'
import { exerciseP2 } from '../../e2e/special-training-flow'

test('P2 数学三阶段与道法四环节持续训练（虚构测试数据，真实 API 隔离临时库）', async ({ page, request }) => {
  test.setTimeout(180_000)
  await exerciseP2(page, request, (name, body) => test.step(name, body), evidence)
})
