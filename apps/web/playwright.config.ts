import { defineConfig, devices } from '@playwright/test'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * ST-008 F1 用户旅程验收：uvicorn API（临时 SQLite）+ Vite dev 双服务（统一 5173）。
 * 顺序执行（workers=1）保证 J1 的「全新数据库」断言成立——旅程按文件内声明次序串行运行。
 *
 * 可移植性（CI 首跑 2026-10-23 修复）：PY_CMD 默认本地 venv（仓库根），CI（verify.yml
 * web-e2e）设 PY_CMD=python 用 Runner 的系统 Python；E2E_TMP_DIR 默认 /tmp/opencode
 * （本机约定目录），引导命令 mkdir -p 自建，Runner 上同样可用。
 */
const pyCmd = process.env.PY_CMD ?? '../../.venv/bin/python'
const apiRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../services/api')
const tmpRoot = process.env.E2E_TMP_DIR ?? '/tmp/opencode'
const webPort = process.env.E2E_WEB_PORT ?? '5173'
const apiPort = process.env.E2E_API_PORT ?? '18765'
const mockPort = process.env.E2E_MOCK_AI_PORT ?? '18766'
const dbFile = `${tmpRoot}/st008-e2e.sqlite3`
const attachmentsDir = `${tmpRoot}/st008-e2e-attachments`
const schoolExamsDir = `${tmpRoot}/st008-e2e-school-exams`
const standardsDir = process.env.SHUTONG_STANDARDS_DIR ?? `${tmpRoot}/st008-e2e-standards`
/**
 * ST-010 iPad 仿真通道：`npm run test:e2e:ipad`（E2E_DEVICE=ipad）时整套测试改在
 * WebKit（Safari 同源引擎）+ iPad (gen 7) 描述符（810×1080、触摸、isMobile）下运行。
 * iPad 是一次独立的 playwright 调用 → webServer 命令重建全新种子库，
 * J1 的「全新库」断言与 chromium 通道互不影响；默认通道行为完全不变。
 * 描述符的 defaultBrowserType=webkit，browserName 显式写出以免隐式依赖。
 */
const ipad = process.env.E2E_DEVICE === 'ipad'

const e2eUse = {
  baseURL: `http://127.0.0.1:${webPort}`,
  serviceWorkers: 'block' as const,
  ...(ipad ? { ...devices['iPad (gen 7)'], browserName: 'webkit' as const } : {}),
}

export default defineConfig({
  testDir: './e2e',
  ...(!process.env.ACCEPTANCE_ROOT ? {
    projects: [
      {
        name: 'core-journeys',
        use: e2eUse,
        testIgnore: [
          '**/effect-observation.spec.ts',
          '**/home-layout-and-localization.spec.ts',
        ],
      },
      {
        name: 'observation-and-workflows',
        dependencies: ['core-journeys'],
        use: e2eUse,
        testMatch: [
          '**/effect-observation.spec.ts',
          '**/home-layout-and-localization.spec.ts',
        ],
      },
    ],
  } : {}),
  timeout: 90_000,
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: `http://127.0.0.1:${webPort}`,
    serviceWorkers: 'block',
    ...(ipad ? { ...devices['iPad (gen 7)'], browserName: 'webkit' as const } : {}),
  },
  globalSetup: './e2e/global-setup.ts',
  // 1.64 的字段名是 webServer（单数），数组值即多服务。
  webServer: [
    {
      // webServers 先于 globalSetup 启动，因此数据库清理必须内联在 API 启动命令里：
      // 残留旧库会让种子写入撞 UNIQUE 约束。shutong 应用不自动建表（与后端测试的
      // conftest 一致），须先按当前模型 create_all 建好全新库再起服务。
      // 端口 18765：宿主机 8000 被无关常驻服务（aegis）占用，D1 已把 vite 代理目标
      // 改为可经 API_PROXY_TARGET 覆盖，E2E 因此统一走 18765。
      command:
        `bash -c 'mkdir -p "${tmpRoot}" && rm -f "${dbFile}" && rm -rf "${attachmentsDir}" "${schoolExamsDir}" && ${pyCmd} -c "import shutong.models; from shutong.database import Base, engine; Base.metadata.create_all(engine)" && ${pyCmd} -m uvicorn shutong.main:app --host 127.0.0.1 --port ${apiPort}'`,
      url: `http://127.0.0.1:${apiPort}/health/live`,
      reuseExistingServer: false,
      timeout: 60_000,
      stdout: 'ignore',
      env: {
        SHUTONG_ADMIN_TOKEN: 'test-admin-secret',
        SHUTONG_STUDENT_TOKEN: 'test-student-secret',
        SHUTONG_AI_BASE_URL: `http://127.0.0.1:${mockPort}`,
        SHUTONG_AI_API_KEY: 'e2e-mock-key',
        SHUTONG_AI_MODEL: 'deepseek-chat-mock',
        // CI 环境无私有课标原件目录，允许 E2E 后端识别测试合成课标标记文件（<1024 字节）。
        SHUTONG_ALLOW_SYNTHETIC_STANDARDS: '1',
        DATABASE_URL: `sqlite+pysqlite:////${dbFile}`,
        SHUTONG_PRIVATE_DIR: attachmentsDir,
        SHUTONG_SCHOOL_EXAMS_DIR: schoolExamsDir,
        SHUTONG_STANDARDS_DIR: standardsDir,
        // 必须用绝对路径指向当前 checkout，避免从已安装的旧 shutong 包导入。
        PYTHONPATH: apiRoot,
      },
    },
    {
      command: `${pyCmd} ../../scripts/e2e_mock_ai.py`,
      url: `http://127.0.0.1:${mockPort}/health`,
      reuseExistingServer: false,
      timeout: 30_000,
      stdout: 'ignore',
      env: { E2E_MOCK_AI_PORT: mockPort },
    },
    {
      command: `npm run dev -- --mode test --host 127.0.0.1 --port ${webPort} --strictPort`,
      url: `http://127.0.0.1:${webPort}`,
      reuseExistingServer: false,
      timeout: 60_000,
      // Vite dev 代理跟随 E2E API 端口（vite.config.ts 的 API_PROXY_TARGET 钩子）。
      // 显式关闭开发自动登录：E2E 使用自己的临时 API 与显式令牌门。
      env: {
        API_PROXY_TARGET: `http://127.0.0.1:${apiPort}`,
        VITE_DISABLE_DEV_AUTH: '1',
        VITE_DEV_ADMIN_TOKEN: '',
        VITE_DEV_STUDENT_TOKEN: '',
      },
    },
  ],
})
