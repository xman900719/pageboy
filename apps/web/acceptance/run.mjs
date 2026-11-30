// Isolated launcher; no production URL, credentials or data paths accepted.
import { execFileSync, spawnSync } from 'node:child_process'
import { existsSync, mkdtempSync, mkdirSync, realpathSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:net'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { writeChecklist } from './owner-checklist.mjs'

const web = fileURLToPath(new URL('../', import.meta.url))
const repo = path.resolve(web, '../..')
const args = process.argv.slice(2)
const flags = new Set(['--ui', '--headed', '--ipad', '--negative-probe'])
function git(...args) { return execFileSync('git', ['-C', repo, ...args], { encoding: 'utf8' }).trim() }
async function checkPort(port) {
  const server = createServer()
  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(port, '127.0.0.1', resolve)
  })
  await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()))
}
async function main() {
  if (args.some(arg => !flags.has(arg) && !/^cases\/[a-zA-Z0-9_-]+\.spec\.ts$/.test(arg))) {
    throw new Error('仅接受 --ui / --headed / --ipad / --negative-probe / cases/<name>.spec.ts')
  }
  if (args.includes('--negative-probe') && (args.includes('--ui') || args.some(a => a.startsWith('cases/')))) {
    throw new Error('反例探针必须单独运行')
  }
  if (git('status', '--porcelain', '--untracked-files=all')) throw new Error('受测 checkout 必须干净')
  // Vite 会读取被 Git 忽略的 dotenv；拒绝，不修改/读取其中的凭据。
  for (const name of ['.env', '.env.local', '.env.development', '.env.development.local']) {
    if (existsSync(path.join(web, name))) throw new Error('检测到 dotenv：请使用独立干净 worktree')
  }
  const sha = git('rev-parse', 'HEAD')
  const python = path.resolve(web, process.env.PY_CMD || '../../.venv/bin/python')
  // 既有 E2E webServer 使用 shell 命令；不允许路径进入 shell 语法。
  if (!/^\/[A-Za-z0-9_./-]+$/.test(python) || !existsSync(python)) throw new Error('PY_CMD 必须为存在的安全绝对路径')
  for (const port of [5173, 18765, 18766]) await checkPort(port)
  const root = realpathSync(mkdtempSync('/tmp/pageboy-acceptance-'))
  mkdirSync(path.join(root, 'home'), { mode: 0o700 })
  process.umask(0o077)
  const env = {}
  // 不继承 DATABASE_URL、PAGEBOY_HOME、SHUTONG_*、代理、外部凭据或 Node 注入参数。
  for (const key of ['PATH', 'HOME', 'LANG', 'LC_ALL', 'DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS', 'PLAYWRIGHT_BROWSERS_PATH']) {
    if (process.env[key]) env[key] = process.env[key]
  }
  Object.assign(env, {
    PY_CMD: python, E2E_TMP_DIR: root, PAGEBOY_HOME: path.join(root, 'home'),
    SHUTONG_ENV: 'test', SHUTONG_APP_REVISION: sha, ACCEPTANCE_ROOT: root,
    ACCEPTANCE_SHA: sha, E2E_WEB_PORT: '5173',
    E2E_DEVICE: args.includes('--ipad') ? 'ipad' : 'desktop',
    ACCEPTANCE_NEGATIVE: args.includes('--negative-probe') ? '1' : '0',
    PYTHONDONTWRITEBYTECODE: '1', CI: process.env.CI ? '1' : '',
  })
  const meta = {
    source_git_sha: sha, device: env.E2E_DEVICE, environment: 'test',
    mode: 'source-dev-server', negative_probe: env.ACCEPTANCE_NEGATIVE === '1', args,
    started_at: new Date().toISOString(),
  }
  writeFileSync(path.join(root, 'run.json'), JSON.stringify(meta, null, 2) + '\n')
  console.log('ACCEPTANCE_RUN_DIR=' + root)
  const pw = path.join(web, 'node_modules/.bin/playwright')
  const cli = ['test', '--config=playwright.acceptance.config.ts',
    ...args.filter(arg => arg === '--ui' || arg === '--headed'),
    ...args.filter(arg => arg.startsWith('cases/'))]
  const result = spawnSync(pw, cli, { cwd: web, env, stdio: 'inherit' })
  const exit = result.status ?? 1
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
