import { test } from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { execFileSync, spawnSync } from 'node:child_process'
import { createCandidateSnapshot } from './candidate-snapshot.mjs'
import { buildChecklist, plans } from './owner-checklist.mjs'

function fixture(t) {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'pageboy-snapshot-unit-')))
  t.after(() => fs.rmSync(root, { recursive: true, force: true }))
  const repo = path.join(root, 'repo')
  fs.mkdirSync(repo)
  const git = (...args) => execFileSync('git', ['-C', repo, ...args], { encoding: 'utf8', stdio: ['ignore','pipe','pipe'] }).trim()
  git('init', '-q'); git('config', 'user.name', 'Synthetic test'); git('config', 'user.email', 'test@example.invalid')
  fs.mkdirSync(path.join(repo, 'apps/web'), { recursive: true })
  fs.writeFileSync(path.join(repo, 'apps/web/main.ts'), 'base')
  fs.writeFileSync(path.join(repo, '.gitignore'), '.env*\n.cache/\nnode_modules/\n')
  git('add', '.'); git('commit', '-qm', 'synthetic fixture')
  const sha = git('rev-parse', 'HEAD')
  const run = path.join(root, 'run'); fs.mkdirSync(run)
  return { root, repo, run, sha, git, file: name => path.join(repo, name) }
}

test('snapshot includes current tracked and explicitly allowed new bytes, excludes ignored files', t => {
  const f = fixture(t)
  fs.writeFileSync(f.file('apps/web/main.ts'), 'candidate')
  fs.writeFileSync(f.file('apps/web/new.ts'), 'new candidate')
  fs.writeFileSync(f.file('apps/web/.env.local'), 'SYNTHETIC SECRET MUST NOT COPY')
  fs.mkdirSync(f.file('.cache'))
  fs.writeFileSync(f.file('.cache/private'), 'not source')
  const before = f.git('status', '--porcelain')
  const s = createCandidateSnapshot(f.repo, f.run, ['apps/web/new.ts'], f.sha)
  assert.equal(fs.readFileSync(path.join(s.source, 'apps/web/main.ts'), 'utf8'), 'candidate')
  assert.equal(fs.readFileSync(path.join(s.source, 'apps/web/new.ts'), 'utf8'), 'new candidate')
  assert.equal(fs.existsSync(path.join(s.source, 'apps/web/.env.local')), false)
  assert.equal(fs.existsSync(path.join(s.source, '.cache')), false)
  assert.equal(fs.existsSync(path.join(s.source, '.git')), false)
  assert.match(s.sha256, /^[a-f0-9]{64}$/)
  s.verify()
  assert.equal(f.git('status', '--porcelain'), before)
  assert.equal(f.git('rev-parse', 'HEAD'), f.sha)
})
test('unlisted new source blocks instead of silently omitting it', t => {
  const f = fixture(t)
  fs.writeFileSync(f.file('unexpected.ts'), 'unlisted')
  assert.throws(() => createCandidateSnapshot(f.repo, f.run, [], f.sha), /新增文件必须/)
})
test('ignored files cannot be opted into snapshot', t => {
  const f = fixture(t)
  fs.writeFileSync(f.file('apps/web/.env.local'), 'synthetic')
  assert.throws(() => createCandidateSnapshot(f.repo, f.run, ['apps/web/.env.local'], f.sha), /新增文件必须/)
})
test('source symlink is refused even if explicitly listed', t => {
  const f = fixture(t)
  fs.symlinkSync('/etc/hosts', f.file('linked.ts'))
  assert.throws(() => createCandidateSnapshot(f.repo, f.run, ['linked.ts'], f.sha), /非普通文件/)
})
test('tracked source changes after snapshot invalidate evidence', t => {
  const f = fixture(t)
  const s = createCandidateSnapshot(f.repo, f.run, [], f.sha)
  fs.writeFileSync(f.file('apps/web/main.ts'), 'changed after copy')
  assert.throws(s.verify, /发生变化/)
})
test('snapshot changes after creation invalidate evidence', t => {
  const f = fixture(t)
  const s = createCandidateSnapshot(f.repo, f.run, [], f.sha)
  fs.writeFileSync(path.join(s.source, 'apps/web/main.ts'), 'changed after copy')
  assert.throws(s.verify, /发生变化/)
})
test('snapshot checklist binds SHA256 and never grants Owner approval', t => {
  const f = fixture(t)
  const plan = plans[1]
  const meta = { source_git_sha: f.sha, source_snapshot_sha256: 'a'.repeat(64), mode: 'candidate-snapshot',
    device: 'ipad', environment: 'test', args: ['--candidate-snapshot','--ipad','--headed',plan.file] }
  const attachments = [...plan.steps.map(s => s[1]), 'trace'].map(name => {
    const file = path.join(f.run, name); fs.writeFileSync(file, 'synthetic evidence'); return {name,path:file}
  })
  const report = { config:{metadata:{...meta}}, errors:[], suites:[{specs:[{title:plan.title,tests:[{results:[{status:'passed',steps:plan.steps.map(s=>({title:s[0]})),attachments}]}]}]}] }
  const exit = {exit_code:0,signal:null}
  const checklist = () => buildChecklist(f.run, meta, exit, report)
  assert.deepEqual(checklist().items.map(i=>i.suggested), ['pass','pass','pass','pass','review'])
  assert.equal(checklist().owner_confirmed,false)
  assert.equal(checklist().source_snapshot_sha256,meta.source_snapshot_sha256)
  report.config.metadata.source_snapshot_sha256 = 'b'.repeat(64)
  assert.deepEqual(checklist().items.map(i=>i.suggested), ['blocked','blocked','blocked','blocked','review'])
  report.config.metadata.source_snapshot_sha256 = meta.source_snapshot_sha256
  meta.snapshot_invalid = true
  assert.deepEqual(checklist().items.map(i=>i.suggested), ['blocked','blocked','blocked','blocked','review'])
})

test('launcher executes isolated copied tree, strips ambient env, and preserves original gates', t => {
  const f = fixture(t)
  const acceptance = f.file('apps/web/acceptance')
  fs.mkdirSync(acceptance)
  for (const name of ['run.mjs', 'candidate-snapshot.mjs', 'owner-checklist.mjs']) {
    fs.copyFileSync(new URL('./' + name, import.meta.url), path.join(acceptance, name))
  }
  f.git('add', 'apps/web/acceptance'); f.git('commit', '-qm', 'synthetic launcher fixture')
  const bin = f.file('apps/web/node_modules/.bin')
  fs.mkdirSync(bin, { recursive: true })
  // Test double for the subprocess boundary only: it never claims browser/UI evidence.
  fs.writeFileSync(path.join(bin, 'playwright'), `#!/usr/bin/env node
const fs = require('node:fs'), path = require('node:path'), assert = require('node:assert/strict');
const root = process.env.ACCEPTANCE_ROOT;
assert.equal(process.cwd(), path.join(root, 'source/apps/web'));
assert.equal(process.env.SHUTONG_ENV, 'test');
assert.match(process.env.ACCEPTANCE_SHA, /^[a-f0-9]{64}$/);
assert.equal(process.env.DATABASE_URL, undefined);
assert.equal(process.env.SHUTONG_ADMIN_TOKEN, undefined);
assert.equal(fs.existsSync('.env.local'), false);
assert.equal(fs.readFileSync('main.ts', 'utf8'), 'candidate');
assert.equal(fs.readFileSync('new.ts', 'utf8'), 'new');
assert.equal(process.argv.at(-1), 'cases/k12100-report.spec.ts');
fs.writeFileSync(path.join(root, 'child-verified'), 'synthetic subprocess boundary check');
`, { mode: 0o700 })
  fs.writeFileSync(f.file('apps/web/.env.local'), 'synthetic ignored config')
  const run = (args) => spawnSync(process.execPath, [path.join(acceptance, 'run.mjs'), ...args], {
    cwd: f.file('apps/web'), encoding: 'utf8', env: { ...process.env, PY_CMD: process.execPath,
      DATABASE_URL: 'forbidden-db', SHUTONG_ADMIN_TOKEN: 'synthetic forbidden token' }, timeout: 15000,
  })
  const cleanDotenv = run([])
  assert.equal(cleanDotenv.status, 2, cleanDotenv.stdout + cleanDotenv.stderr)
  assert.match(cleanDotenv.stderr, /检测到 dotenv/)
  fs.writeFileSync(f.file('apps/web/main.ts'), 'candidate')
  fs.writeFileSync(f.file('apps/web/new.ts'), 'new')
  const ordinary = run([])
  assert.equal(ordinary.status, 2, ordinary.stdout + ordinary.stderr)
  assert.match(ordinary.stderr, /checkout 必须干净/)
  const candidate = run(['--candidate-snapshot', '--include=apps/web/new.ts', '--ipad', '--headed', 'cases/k12100-report.spec.ts'])
  const root = candidate.stdout.match(/^ACCEPTANCE_RUN_DIR=(\/tmp\/pageboy-acceptance-[A-Za-z0-9]+)$/m)?.[1]
  if (root) t.after(() => fs.rmSync(root, { recursive: true, force: true }))
  assert.equal(candidate.status, 0, candidate.stdout + candidate.stderr)
  assert.ok(root)
  assert.ok(fs.existsSync(path.join(root, 'child-verified')))
  const meta = JSON.parse(fs.readFileSync(path.join(root, 'run.json')))
  const checklist = JSON.parse(fs.readFileSync(path.join(root, 'owner-checklist.json')))
  assert.equal(checklist.source_snapshot_sha256, meta.source_snapshot_sha256)
  assert.equal(checklist.owner_confirmed, false)
  assert.ok(checklist.items.every(i => i.suggested !== 'pass')) // fake child produced no report
  assert.equal(fs.readFileSync(f.file('apps/web/.env.local'), 'utf8'), 'synthetic ignored config')
})
