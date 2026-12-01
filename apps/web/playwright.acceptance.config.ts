import { defineConfig } from '@playwright/test'
import path from 'node:path'
import base from './playwright.config'

const root = process.env.ACCEPTANCE_ROOT
const sha = process.env.ACCEPTANCE_SHA
const baseSha = process.env.ACCEPTANCE_BASE_SHA ?? sha
const snapshotSha = sha?.length === 64 ? sha : undefined
if (!root || !/^\/tmp\/pageboy-acceptance-[A-Za-z0-9]+$/.test(root) ||
    !sha || !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(sha) ||
    !baseSha || !/^[a-f0-9]{40}$/.test(baseSha) ||
    (!snapshotSha && sha !== baseSha) ||
    (snapshotSha && path.resolve(process.cwd()) !== path.join(root, 'source/apps/web')) ||
    process.env.E2E_TMP_DIR !== root || process.env.SHUTONG_ENV !== 'test' ||
    process.env.PAGEBOY_HOME !== path.join(root, 'home')) {
  throw new Error('请通过 npm run test:acceptance 启动隔离验收')
}
const servers = Array.isArray(base.webServer) ? base.webServer : []
if (servers.length !== 3) throw new Error('E2E 服务拓扑已改变，需重新核验隔离配置')

// Host RCA: headed WebKit + recording stalls at login; video-off preserves UI,
// trace and step screenshots. Keep ordinary E2E and Chromium recording unchanged.
const video = process.env.E2E_DEVICE === 'ipad' ? 'off' : 'retain-on-failure'

export default defineConfig({
  ...base,
  testDir: './acceptance',
  testMatch: '**/cases/**/*.spec.ts',
  // 不加载现有旅程种子；用例从全新临时库开始，业务操作走 UI。
  globalSetup: undefined,
  workers: 1,
  retries: 0,
  maxFailures: 1,
  outputDir: path.join(root, 'results'),
  reporter: [
    ['list'],
    ['html', { outputFolder: path.join(root, 'html'), open: 'never' }],
    ['json', { outputFile: path.join(root, 'report.json') }],
  ],
  metadata: { source_git_sha: baseSha, ...(snapshotSha ? { source_snapshot_sha256: snapshotSha } : {}),
    environment: 'test', device: process.env.E2E_DEVICE, video_policy: video },
  use: {
    ...base.use,
    trace: 'on',
    screenshot: 'only-on-failure',
    video,
  },
  webServer: servers.map(server => ({
    ...server,
    reuseExistingServer: false,
    env: {
      ...server.env,
      HOME: path.join(root, 'home'),
      XDG_CONFIG_HOME: path.join(root, 'home'),
      SHUTONG_ENV: 'test',
      SHUTONG_DISABLE_LOCAL_K12100_RUNNER: '1',
      SHUTONG_APP_REVISION: sha,
      PAGEBOY_HOME: path.join(root, 'home'),
    },
  })),
})
