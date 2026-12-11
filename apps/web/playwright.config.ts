import { defineConfig, devices } from '@playwright/test'
import path from 'node:path'
import { fileURLToPath } from 'node:url'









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

  webServer: [
    {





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

        SHUTONG_ALLOW_SYNTHETIC_STANDARDS: '1',
        DATABASE_URL: `sqlite+pysqlite:////${dbFile}`,
        SHUTONG_PRIVATE_DIR: attachmentsDir,
        SHUTONG_SCHOOL_EXAMS_DIR: schoolExamsDir,
        SHUTONG_STANDARDS_DIR: standardsDir,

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


      env: {
        API_PROXY_TARGET: `http://127.0.0.1:${apiPort}`,
        VITE_DISABLE_DEV_AUTH: '1',
        VITE_DEV_ADMIN_TOKEN: '',
        VITE_DEV_STUDENT_TOKEN: '',
      },
    },
  ],
})
