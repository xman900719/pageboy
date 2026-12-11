












import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import type { FullConfig } from '@playwright/test'


const API = process.env.ST008_API_BASE ?? `http://127.0.0.1:${process.env.E2E_API_PORT ?? '18765'}`
const ADMIN_TOKEN = 'test-admin-secret'
const STUDENT_TOKEN = 'test-student-secret'

async function call<T = any>(path: string, method = 'GET', body?: unknown, token = ADMIN_TOKEN): Promise<T> {
  const res = await fetch(`${API}${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await res.text()
  if (!res.ok) throw new Error(`${method} ${path} -> HTTP ${res.status}: ${text.slice(0, 300)}`)
  return (text ? JSON.parse(text) : null) as T
}

async function waitForApi(): Promise<void> {
  const problems: string[] = []
  for (let i = 0; i < 60; i++) {
    try {
      const res = await fetch(`${API}/health/live`)
      if (res.ok) return
      problems.push(`HTTP ${res.status}: ${(await res.text()).slice(0, 120)}`)
    } catch (error) {
      problems.push(String(error).slice(0, 160))
    }
    await new Promise(resolve => setTimeout(resolve, 500))
  }
  throw new Error(`API 未在 30 秒内就绪。诊断：${JSON.stringify(problems.slice(0, 3))}；末次：${JSON.stringify(problems.slice(-2))}`)
}

function reviewPayload(rightsBasis: string, note: string) {
  return {
    exam_year: 2026,
    source_url: 'https://example.org/synthetic-st008.pdf',
    acquired_at: '2026-10-18',
    rights_status: 'licensed',
    rights_basis: rightsBasis,
    applicable: true,
    applicability_note: note,
    reviewed_by_human: true,
  }
}

async function publishQuestion(sourceId: string, question: Record<string, unknown>): Promise<string> {
  const created = await call<{ id: string }>('/api/admin/questions', 'POST', { source_document_id: sourceId, ...question })
  await call(`/api/admin/questions/${created.id}/review`, 'POST')
  await call(`/api/admin/questions/${created.id}/publish`, 'POST')
  return created.id
}


function ensureSyntheticCurriculumStandards(): void {
  const currentDir = path.dirname(fileURLToPath(import.meta.url))
  const repoRoot = path.resolve(currentDir, '..', '..', '..')
  const tmpRoot = process.env.E2E_TMP_DIR ?? '/tmp/opencode'
  const pdfDir = process.env.SHUTONG_STANDARDS_DIR ?? `${tmpRoot}/st008-e2e-standards`
  const sourcesPath = path.join(repoRoot, 'contracts', 'curriculum_sources.json')
  if (!fs.existsSync(sourcesPath)) return

  const localNameMap: Record<string, string> = {
    chinese: '义务教育语文课程标准（2022年版）.pdf',
    math: '义务教育数学课程标准（2022年版）（以此为准2022年5月9日）.pdf',
    english: '义务教育英语课程标准（2022年版）.pdf',
    physics: '义务教育物理课程标准（2022年版）.pdf',
  }

  const sources = JSON.parse(fs.readFileSync(sourcesPath, 'utf-8')) as Array<{
    subject?: string
    file_sha256?: string
    byte_size?: number
  }>
  fs.mkdirSync(pdfDir, { recursive: true })
  for (const s of sources) {
    const fname = s.subject ? localNameMap[s.subject] : undefined
    if (!fname) continue
    const fpath = path.join(pdfDir, fname)
    if (!fs.existsSync(fpath) || fs.statSync(fpath).size < 1024) {
      fs.writeFileSync(
        fpath,
        `%PAGEBOY_SYNTHETIC_STANDARD:${s.file_sha256}:${s.byte_size}\n`,
        'utf-8',
      )
    }
  }
}

async function seed(): Promise<void> {
  ensureSyntheticCurriculumStandards()
  await waitForApi()


  const sourceA = (await call<{ id: string }>('/api/admin/sources', 'POST', {
    title: '虚构测试数据：ST-008 旅程数学题源',
    subject: 'math',
    rights_status: 'licensed',
    verified: true,
  })).id
  await call(`/api/admin/sources/${sourceA}/review`, 'POST', reviewPayload(
    '虚构测试数据：合成题，人工确认无版权限制',
    '虚构测试数据：适用于 ST-008 旅程验收',
  ))

  const choice = (stem: string, extra: Record<string, unknown> = {}) => ({
    stem,
    kind: 'single_choice',
    options: ['A. 甲', 'B. 乙'],
    correct_answer: 'A',
    max_points: 2,
    ...extra,
  })


  for (let i = 1; i <= 10; i++) {
    await publishQuestion(sourceA, choice(`虚构测试数据：差距题 ${i}。`, { knowledge_ids: ['math.gap'] }))
  }


  for (let i = 1; i <= 12; i++) {
    await publishQuestion(sourceA, choice(`虚构测试数据：实数与无理数诊断题 ${i}。`, { knowledge_ids: ['math_cand.num.real'] }))
  }

  const groupContext = '虚构测试数据：阅读材料文本——两道题共享这一段材料。'
  for (const stem of ['虚构测试数据：对照阅读题 1。', '虚构测试数据：对照阅读题 2。']) {
    await publishQuestion(sourceA, choice(stem, { knowledge_ids: ['math.ok'], group_context: groupContext }))
  }
  for (const stem of ['虚构测试数据：对照题 3。', '虚构测试数据：对照题 4。']) {
    await publishQuestion(sourceA, choice(stem, { knowledge_ids: ['math.ok'] }))
  }

  await publishQuestion(sourceA, {
    stem: '虚构测试数据：解方程 2x=2，求 x。',
    kind: 'short_answer',
    correct_answer: 'x=1',
    knowledge_ids: ['math.short'],
    max_points: 3,
  })

  await publishQuestion(sourceA, {
    stem: '虚构测试数据：论述复练与阶段诊断的区别。',
    kind: 'subjective',
    correct_answer: '虚构测试数据：参考解答——复练面向已见题巩固；阶段诊断用从未见过的题独立验证。',
    knowledge_ids: ['math.subj'],
    max_points: 6,
  })


  const sourceB = (await call<{ id: string }>('/api/admin/sources', 'POST', {
    title: '虚构测试数据：ST-008 旅程听力题源',
    subject: 'math',
    rights_status: 'licensed',
    verified: true,
  })).id
  const mp3 = new Uint8Array(507)
  mp3.set(Buffer.from('ID3'), 0)
  mp3[3] = 0x03
  const uploadRes = await fetch(`${API}/api/admin/sources/${sourceB}/attachments?filename=${encodeURIComponent('虚构测试数据-听力.mp3')}`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${ADMIN_TOKEN}`, 'Content-Type': 'audio/mpeg' },
    body: mp3,
  })
  if (!uploadRes.ok) throw new Error(`upload -> HTTP ${uploadRes.status}: ${(await uploadRes.text()).slice(0, 300)}`)
  const attachmentId = ((await uploadRes.json()) as { id: string }).id

  await call(`/api/admin/attachments/${attachmentId}/parse`, 'POST')
  const confirmed = await call<{ question_version_ids: string[] }>(`/api/admin/attachments/${attachmentId}/confirm`, 'POST', {
    confirmed_by_human: true,
    questions: [{
      source_document_id: sourceB,
      stem: '虚构测试数据：听力题——听录音选出提到的词。',
      kind: 'single_choice',
      options: ['A. 甲', 'B. 乙'],
      correct_answer: 'A',
      knowledge_ids: ['math.listen'],
      max_points: 2,
      media_attachment_id: attachmentId,
    }],
  })

  await call(`/api/admin/sources/${sourceB}/review`, 'POST', reviewPayload(
    '虚构测试数据：合成音频，人工确认无版权限制',
    '虚构测试数据：适用于 ST-008 听力旅程验收',
  ))
  const listeningVersion = confirmed.question_version_ids[0]
  await call(`/api/admin/questions/${listeningVersion}/review`, 'POST')
  await call(`/api/admin/questions/${listeningVersion}/publish`, 'POST')


  await call('/api/goals', 'POST', { subject: 'math', target_points: 90, max_points: 100, minutes_per_day: 15 }, STUDENT_TOKEN)
}

export default async function globalSetup(_config: FullConfig): Promise<void> {
  await seed()
}
