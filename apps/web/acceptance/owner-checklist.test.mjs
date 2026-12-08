import { test } from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import os from 'node:os'
import { buildChecklist, plans, writeChecklist } from './owner-checklist.mjs'

const plan = plans.find(p => p.file === 'cases/school-exam.spec.ts')
const p1Plan = plans.find(p => p.file === 'cases/learning-growth.spec.ts')
function fixture(t, selectedPlan = plan) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pageboy-checklist-unit-'))
  t.after(() => fs.rmSync(root, { recursive: true, force: true }))
  const explicitlySelected = selectedPlan.file !== 'cases/school-exam.spec.ts'
  const meta = {
    source_git_sha: 'a'.repeat(40), device: 'ipad', environment: 'test',
    mode: 'candidate-snapshot', source_snapshot_sha256: 'b'.repeat(64),
    args: explicitlySelected
      ? ['--candidate-snapshot', '--ipad', '--headed', selectedPlan.file]
      : ['--candidate-snapshot', '--ipad', '--headed'],
  }
  const exit = { exit_code: 0, signal: null }
  const names = [...selectedPlan.steps.map(s => s[1]), 'trace']
  const attachments = names.map(name => {
    const file = path.join(root, name)
    fs.writeFileSync(file, 'synthetic evidence')
    return { name, path: file }
  })
  const result = { status: 'passed', steps: selectedPlan.steps.map(s => ({ title: s[0] })), attachments }
  const report = { config: { metadata: { ...meta } }, errors: [],
    suites: [{ specs: [{ title: selectedPlan.title, tests: [{ results: [result] }] }] }] }
  return { root, meta, exit, result, report }
}
function states(f) {
  return buildChecklist(f.root, f.meta, f.exit, f.report).items.map(i => i.suggested)
}
test('complete evidence presets five passes, never Owner sign-off', t => {
  const f = fixture(t)
  assert.deepEqual(states(f), ['pass', 'pass', 'pass', 'pass', 'pass', 'review'])
  fs.writeFileSync(path.join(f.root, 'report.json'), JSON.stringify(f.report))
  const c = writeChecklist(f.root, f.meta, f.exit)
  assert.equal(c.owner_confirmed, false)
  const md = fs.readFileSync(path.join(f.root, 'owner-checklist.md'), 'utf8')
  assert.equal((md.match(/- \[x\] 建议通过/g) ?? []).length, 5)
  assert.equal((md.match(/- \[ \] Owner 已复核本项/g) ?? []).length, 6)
  assert.doesNotMatch(md, /- \[x\] 通过/)
})
test('failure stops subsequent steps', t => {
  const f = fixture(t)
  f.result.status = 'failed'
  f.exit.exit_code = 1
  f.result.steps = f.result.steps.slice(0, 3)
  f.result.steps[2].error = { message: 'assertion failed' }
  assert.deepEqual(states(f), ['pass', 'pass', 'halt', 'blocked', 'blocked', 'review'])
})
test('missing or empty evidence and path escape never passes', t => {
  const f = fixture(t)
  fs.unlinkSync(path.join(f.root, '02-created'))
  fs.writeFileSync(path.join(f.root, '03-uploaded'), '')
  f.result.attachments.find(a => a.name === '04-pending').path = '/etc/hosts'
  assert.deepEqual(states(f), ['pass', 'review', 'review', 'review', 'pass', 'review'])
})
test('invalid report, guard failure, skipped or missing report fail closed', t => {
  const f = fixture(t)
  const blocked = ['blocked', 'blocked', 'blocked', 'blocked', 'blocked', 'review']
  f.report.config.metadata.source_git_sha = 'b'.repeat(40)
  assert.deepEqual(states(f), blocked)
  f.report.config.metadata.source_git_sha = f.meta.source_git_sha
  f.result.status = 'skipped'
  assert.deepEqual(states(f), blocked)
  f.result.status = 'failed'
  f.exit.exit_code = 1
  assert.deepEqual(states(f), blocked)
  f.report = undefined
  assert.deepEqual(states(f), blocked)
})

test('maxFailures stop notification is not an independent infrastructure failure', t => {
  const f = fixture(t)
  f.result.status = 'failed'
  f.exit.exit_code = 1
  f.result.steps = f.result.steps.slice(0, 2)
  f.result.steps[1].error = { message: 'strict mode violation' }
  f.report.errors = [{ message: '\x1b[31mTesting stopped early after 1 maximum allowed failures.\x1b[39m' }]
  assert.deepEqual(states(f), ['pass', 'halt', 'blocked', 'blocked', 'blocked', 'review'])
  f.report.errors.push({ message: 'unrelated webServer failure' })
  assert.deepEqual(states(f), ['blocked', 'blocked', 'blocked', 'blocked', 'blocked', 'review'])
})

test('actual V4 shape: timedOut step halts, later steps block, failure screenshot linked', t => {
  const f = fixture(t)
  f.result.status = 'timedOut'
  f.exit.exit_code = 1
  f.result.steps = f.result.steps.slice(0, 1)
  f.result.steps[0].error = { message: 'locator.click: Test timeout of 90000ms exceeded.' }
  f.report.errors = [{ message: 'Testing stopped early after 1 maximum allowed failures.' }]
  const screenshot = path.join(f.root, 'test-failed-1.png')
  fs.writeFileSync(screenshot, 'synthetic failure screenshot')
  f.result.attachments = f.result.attachments.filter(a => a.name === 'trace')
  f.result.attachments.push({ name: 'screenshot', path: screenshot })
  const checklist = buildChecklist(f.root, f.meta, f.exit, f.report)
  assert.deepEqual(checklist.items.map(i => i.suggested), ['halt', 'blocked', 'blocked', 'blocked', 'blocked', 'review'])
  assert.equal(checklist.items[0].screenshot, 'test-failed-1.png')
  assert.equal(checklist.owner_confirmed, false)
  f.report.errors.push({ message: 'unrelated infrastructure failure' })
  assert.deepEqual(states(f), ['blocked', 'blocked', 'blocked', 'blocked', 'blocked', 'review'])
})

test('P1 case is registered and complete step evidence never signs Owner approval', t => {
  assert.ok(p1Plan, 'P1 acceptance case must be registered')
  assert.equal(p1Plan.steps.length, 6)
  const f = fixture(t, p1Plan)
  const checklist = buildChecklist(f.root, f.meta, f.exit, f.report)
  assert.deepEqual(
    checklist.items.map(i => i.suggested),
    ['pass', 'pass', 'pass', 'pass', 'pass', 'pass', 'review'],
  )
  assert.equal(checklist.items[0].screenshot, 'p1-growth-open')
  assert.equal(checklist.items[5].screenshot, 'p1-personal-annotation-restored')
  assert.equal(checklist.owner_confirmed, false)
})

test('P1 missing screenshot requires Owner review and cannot be auto-approved', t => {
  assert.ok(p1Plan, 'P1 acceptance case must be registered')
  const f = fixture(t, p1Plan)
  fs.unlinkSync(path.join(f.root, 'p1-nine-lower-not-published'))
  const checklist = buildChecklist(f.root, f.meta, f.exit, f.report)
  assert.deepEqual(
    checklist.items.map(i => i.suggested),
    ['pass', 'pass', 'pass', 'pass', 'review', 'pass', 'review'],
  )
  assert.equal(checklist.owner_confirmed, false)
})

test('P1 failed step halts subsequent steps and keeps Owner unconfirmed', t => {
  assert.ok(p1Plan, 'P1 acceptance case must be registered')
  const f = fixture(t, p1Plan)
  f.result.status = 'failed'
  f.exit.exit_code = 1
  f.result.steps = f.result.steps.slice(0, 4)
  f.result.steps[3].error = { message: 'assertion failed' }
  const checklist = buildChecklist(f.root, f.meta, f.exit, f.report)
  assert.deepEqual(
    checklist.items.map(i => i.suggested),
    ['pass', 'pass', 'pass', 'halt', 'blocked', 'blocked', 'review'],
  )
  assert.equal(checklist.owner_confirmed, false)
})

test('P2 complete automation leaves exactly four Owner choices unselected for every item', t => {
  const p2 = plans.find(p => p.file === 'cases/special-training.spec.ts')
  assert.ok(p2)
  assert.equal(p2.steps.length, 8)
  const f = fixture(t, p2)
  fs.writeFileSync(path.join(f.root, 'report.json'), JSON.stringify(f.report))
  const checklist = writeChecklist(f.root, f.meta, f.exit)
  assert.equal(checklist.owner_confirmed, false)
  assert.equal(checklist.items.length, p2.steps.length + p2.manual.length)
  assert.deepEqual(checklist.items.slice(0, 8).map(i => i.suggested), Array(8).fill('pass'))
  const md = fs.readFileSync(path.join(f.root, 'owner-checklist.md'), 'utf8')
  assert.doesNotMatch(md, /- \[x\]/)
  for (const label of ['不通过', '暂时中断，先修Bug', '前置阻塞，未启动']) {
    assert.equal(md.split('- [ ] ' + label).length - 1, checklist.items.length)
  }
})

test('P2 missing evidence or changed candidate blocks automated pass without Owner sign-off', t => {
  const p2 = plans.find(p => p.file === 'cases/special-training.spec.ts')
  const f = fixture(t, p2)
  fs.unlinkSync(path.join(f.root, 'p2-answer-guard'))
  assert.equal(buildChecklist(f.root, f.meta, f.exit, f.report).items[2].suggested, 'review')
  f.meta.snapshot_invalid = true
  const checklist = buildChecklist(f.root, f.meta, f.exit, f.report)
  assert.deepEqual(checklist.items.slice(0, 8).map(i => i.suggested), Array(8).fill('blocked'))
  assert.equal(checklist.owner_confirmed, false)
})

test('registered acceptance plan titles and step labels match actual spec/flow sources', () => {
  const acceptanceRoot = path.dirname(new URL(import.meta.url).pathname)
  const sharedSources = [
    fs.readFileSync(path.resolve(acceptanceRoot, '../e2e/special-training-flow.ts'), 'utf8'),
    fs.readFileSync(path.resolve(acceptanceRoot, '../e2e/effect-observation-flow.ts'), 'utf8'),
  ].join('\n')
  for (const plan of plans) {
    const specText = fs.readFileSync(path.join(acceptanceRoot, plan.file), 'utf8') + '\n' + sharedSources
    assert.ok(specText.includes(plan.title), `${plan.file}: registered title not found in source: ${plan.title}`)
    for (const [stepTitle, shotName] of plan.steps) {
      assert.ok(specText.includes(stepTitle), `${plan.file}: registered step not found in source: ${stepTitle}`)
      assert.ok(specText.includes(shotName), `${plan.file}: registered screenshot not found in source: ${shotName}`)
    }
  }
})
