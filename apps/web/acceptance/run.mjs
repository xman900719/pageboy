// Isolated launcher; no production URL, credentials or data paths accepted.
import { execFileSync, spawnSync } from 'node:child_process'
import { cpSync, existsSync, mkdtempSync, mkdirSync, realpathSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:net'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { writeChecklist } from './owner-checklist.mjs'
import { createCandidateSnapshot } from './candidate-snapshot.mjs'

const web = fileURLToPath(new URL('../', import.meta.url))
const repo = path.resolve(web, '../..')
const args = process.argv.slice(2)
const flags = new Set(['--ui', '--headed', '--ipad', '--negative-probe', '--candidate-snapshot'])
const candidate = args.includes('--candidate-snapshot')
const included = args.filter(a => a.startsWith('--include=')).map(a => a.slice('--include='.length))
const selected = args.filter(a => a.startsWith('cases/'))
function git(...args) { return execFileSync('git', ['-C', repo, ...args], { encoding: 'utf8' }).trim() }
async function checkPort(port) {
  const server = createServer()
  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(port, '127.0.0.1', resolve)
  })
  await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()))
}
function selectedPort(name, fallback) {
  const raw = process.env[name] ?? fallback
  if (!/^[0-9]{1,5}$/.test(raw) || Number(raw) < 1024 || Number(raw) > 65535) throw new Error('无效测试端口：' + name)
  return String(Number(raw))
}
async function main() {
  if (args.some(arg => !flags.has(arg) && !(candidate && arg.startsWith('--include=')) && !/^cases\/[a-zA-Z0-9_-]+\.spec\.ts$/.test(arg))) {
    throw new Error('仅接受 --ui / --headed / --ipad / --negative-probe / cases/<name>.spec.ts / --candidate-snapshot [--include=路径]')
  }
  if (selected.length > 1) throw new Error('每次仿人工验收仅运行一个用例，保证使用全新临时数据库')
  if (args.includes('--negative-probe') && (args.includes('--ui') || args.some(a => a.startsWith('cases/')))) {
    throw new Error('反例探针必须单独运行')
  }
  if (candidate && (args.includes('--ui') || args.includes('--negative-probe'))) throw new Error('候选快照仅用于正式非 UI 模式（可使用 --headed）')
  if (!candidate && git('status', '--porcelain', '--untracked-files=all')) throw new Error('受测 checkout 必须干净')
  // 普通模式仍拒绝 dotenv；候选模式只执行经过校验、未复制 dotenv 的快照。
  for (const name of candidate ? [] : ['.env', '.env.local', '.env.development', '.env.development.local']) {
    if (existsSync(path.join(web, name))) throw new Error('检测到 dotenv：请使用独立干净 worktree')
  }
  const sha = git('rev-parse', 'HEAD')
  const python = path.resolve(web, process.env.PY_CMD || '../../.venv/bin/python')
  // 既有 E2E webServer 使用 shell 命令；不允许路径进入 shell 语法。
  if (!/^\/[A-Za-z0-9_./-]+$/.test(python) || !existsSync(python)) throw new Error('PY_CMD 必须为存在的安全绝对路径')
  const ports = { web: selectedPort('E2E_WEB_PORT', '5173'), api: selectedPort('E2E_API_PORT', '18765'), mock: selectedPort('E2E_MOCK_AI_PORT', '18766') }
  if (new Set(Object.values(ports)).size !== 3) throw new Error('测试端口必须互不相同')
  for (const port of Object.values(ports)) await checkPort(Number(port))
  const root = realpathSync(mkdtempSync('/tmp/pageboy-acceptance-'))
  mkdirSync(path.join(root, 'home'), { mode: 0o700 })
  process.umask(0o077)
  const snapshot = candidate ? createCandidateSnapshot(repo, root, included, sha) : null
  const testWeb = snapshot ? path.join(snapshot.source, 'apps/web') : web
  if (snapshot) {
    // Reuse the already npm-ci-installed dependencies; no source symlink to the workspace.
    cpSync(path.join(web, 'node_modules'), path.join(testWeb, 'node_modules'),
      { recursive: true, verbatimSymlinks: true, errorOnExist: true, force: false,
        filter: src => !['.vite', '.vite-temp'].includes(path.basename(src)) })
    snapshot.verify()
  }
  const revision = snapshot?.sha256 ?? sha
  const env = {}
  // 不继承 DATABASE_URL、PAGEBOY_HOME、SHUTONG_*、代理、外部凭据或 Node 注入参数。
  for (const key of ['PATH', 'HOME', 'LANG', 'LC_ALL', 'DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS', 'PLAYWRIGHT_BROWSERS_PATH']) {
    if (process.env[key]) env[key] = process.env[key]
  }
  Object.assign(env, {
    PY_CMD: python, E2E_TMP_DIR: root, PAGEBOY_HOME: path.join(root, 'home'),
    SHUTONG_ENV: 'test', SHUTONG_APP_REVISION: revision, ACCEPTANCE_ROOT: root,
    ACCEPTANCE_SHA: revision, ACCEPTANCE_BASE_SHA: sha, E2E_WEB_PORT: ports.web, E2E_API_PORT: ports.api, E2E_MOCK_AI_PORT: ports.mock,
    E2E_DEVICE: args.includes('--ipad') ? 'ipad' : 'desktop',
    ACCEPTANCE_NEGATIVE: args.includes('--negative-probe') ? '1' : '0',
    PYTHONDONTWRITEBYTECODE: '1', CI: process.env.CI ? '1' : '',
  })
  const meta = {
    ports, source_git_sha: sha, device: env.E2E_DEVICE, environment: 'test',
    ...(snapshot ? { source_snapshot_sha256: snapshot.sha256 } : {}),
    mode: snapshot ? 'candidate-snapshot' : 'source-dev-server', negative_probe: env.ACCEPTANCE_NEGATIVE === '1', args,
    started_at: new Date().toISOString(),
  }
  writeFileSync(path.join(root, 'run.json'), JSON.stringify(meta, null, 2) + '\n')
  console.log('ACCEPTANCE_RUN_DIR=' + root)
  const pw = path.join(testWeb, 'node_modules/.bin/playwright')
  const cli = ['test', '--config=playwright.acceptance.config.ts',
    ...args.filter(arg => arg === '--ui' || arg === '--headed'),
    ...(selected.length ? selected : ['cases/school-exam.spec.ts'])]
  const result = spawnSync(pw, cli, { cwd: testWeb, env, stdio: 'inherit' })
  let exit = result.status ?? 1
  if (snapshot) {
    try { snapshot.verify() } catch (error) {
      meta.snapshot_invalid = true
      exit = 2
      console.error('ACCEPTANCE_BLOCKED: ' + error.message)
      writeFileSync(path.join(root, 'run.json'), JSON.stringify(meta, null, 2) + '\n')
    }
  }
  const outcome = { exit_code: exit, signal: result.signal, finished_at: new Date().toISOString() }
  writeFileSync(path.join(root, 'exit.json'), JSON.stringify(outcome) + '\n')
  if (!meta.negative_probe && !args.includes('--ui')) {
    writeChecklist(root, meta, outcome)
    console.log('OWNER_CHECKLIST=' + path.join(root, 'owner-checklist.md'))
  }
  if (result.error) console.error(result.error.message)
  console.log('ACCEPTANCE_EXIT=' + exit + ' EVIDENCE=' + root)
  process.exitCode = exit
}
main().catch(error => { console.error('ACCEPTANCE_BLOCKED: ' + error.message); process.exitCode = 2 })
