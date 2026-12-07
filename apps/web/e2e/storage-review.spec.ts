import { test, expect } from '@playwright/test'

test('P1 最小校考审核区：切换清空依据、三种决定与撤销历史（虚构测试数据，模拟接口）', async ({page}) => {
  const items=[1,2,3].map(n=>({item_id:`synthetic-item-${n}`,exam_id:`synthetic-exam-${n}`,exam_title:`虚构测试数据${n}`,exam_date:`2026-01-0${n}`,subject:'math',question_label:'1',knowledge_code:'math.synthetic',earned_points:n,max_points:4,stem:'虚构测试题干',scoring_origin:'manual_entry'}))
  const records: Record<string,unknown>[]=[]
  await page.route('**/api/admin/growth/comparisons', async route=>{
    if(route.request().method()==='POST') {
      const input=route.request().postDataJSON()
      const id=`synthetic-review-${records.length}`
      records.unshift({id,...input,basis:Object.fromEntries(Object.entries(input.basis).map(([k,evidence])=>[k,{evidence,confirmed:input.confirmed_dimensions[k]??false}])),reviewed_by:'owner',reviewed_at:'2026-12-03',source_valid:true,source_snapshot:{previous:items[0],later:items[1]}})
      await route.fulfill({json:{id}})
    } else await route.fulfill({json:{items,records}})
  })
  await page.goto('/admin.html')
  await page.getByLabel('访问令牌').fill('test-admin-secret')
  await page.getByRole('button',{name:'进入',exact:true}).click()
  await page.getByRole('navigation',{name:'管理视图'}).getByRole('button',{name:/^学校考试/}).click()
  await page.getByRole('tab',{name:/九维可比性审核/}).click()
  const panel=page.locator('section[aria-label="校考可比性审核"]')
  await panel.getByRole('button',{name:'刷新待审与审核记录'}).click()
  await panel.getByLabel('前次考试条目').selectOption('synthetic-item-1')
  await panel.getByLabel('后次考试条目').selectOption('synthetic-item-2')
  await panel.getByLabel('学科依据',{exact:true}).fill('旧配对依据')
  await panel.getByLabel('学科已核实可比',{exact:true}).check()
  await panel.getByLabel('审核理由').fill('旧理由')
  await panel.getByLabel('后次考试条目').selectOption('synthetic-item-3')
  await expect(panel.getByLabel('学科依据',{exact:true})).toHaveValue('')
  await expect(panel.getByLabel('学科已核实可比',{exact:true})).not.toBeChecked()
  await expect(panel.getByLabel('审核理由')).toHaveValue('')
  const keys=['学科','知识点','题型','小问及能力要求','评分规则','满分','难度依据','开闭卷条件','试卷来源']
  for(const key of keys) {
    const dimBox=panel.locator('.cmp-dim-list details',{hasText:key})
    if(!(await dimBox.evaluate(el=>(el as HTMLDetailsElement).open))) await dimBox.locator('summary').click()
    await panel.getByLabel(`${key}依据`,{exact:true}).fill('虚构测试数据：人工核实')
    await panel.getByLabel(`${key}已核实可比`,{exact:true}).check()
  }
  await panel.getByLabel('审核理由').fill('虚构测试数据：确认理由')
  await panel.getByRole('button',{name:'确认可比',exact:true}).click()
  await panel.locator('.cmp-history-collapse > summary').click()
  await expect(panel).toContainText('comparable · owner')
  await panel.getByRole('button',{name:'复核／撤销此记录'}).first().click()
  await panel.getByLabel('审核理由').fill('虚构测试数据：撤销理由')
  await panel.getByRole('button',{name:'拒绝比较／撤销',exact:true}).click()
  await expect(panel).toContainText('cannot_compare · owner')
  await panel.getByRole('button',{name:'复核／撤销此记录'}).first().click()
  await panel.getByLabel('审核理由').fill('虚构测试数据：缺乏难度依据')
  await panel.getByRole('button',{name:'证据不足',exact:true}).click()
  await expect(panel).toContainText('evidence_insufficient · owner')
  expect(records).toHaveLength(3)
  expect(records[0]?.previous_review_id).toBe('synthetic-review-1')
})
