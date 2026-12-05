// Runtime-generated synthetic data; only called by Playwright's isolated temporary API.
import { expect, type APIRequestContext } from '@playwright/test'
import { syntheticPaper } from '../acceptance/fixtures/synthetic-pdf'

export const studentHeaders = { Authorization: 'Bearer test-student-secret' }
export const adminHeaders = { Authorization: 'Bearer test-admin-secret' }

export async function p2Post(request: APIRequestContext, url: string, data?: unknown, admin = false) {
  const response = await request.post(url, { headers: admin ? adminHeaders : studentHeaders, data })
  expect(response.ok(), `${url}: ${await response.text()}`).toBeTruthy()
  return response.json()
}

export async function p2Get(request: APIRequestContext, url: string, admin = false) {
  const response = await request.get(url, { headers: admin ? adminHeaders : studentHeaders })
  expect(response.ok(), `${url}: ${await response.text()}`).toBeTruthy()
  return response.json()
}

export async function createP2Fixtures(request: APIRequestContext) {
  const marker = `虚构测试数据：P2-${Date.now()}`
  const goal = await p2Post(request, '/api/goals', {
    subject: 'math', target_points: 85, max_points: 100, minutes_per_day: 30,
  })
  const exam = await p2Post(request, '/api/school-exams', {
    subject: 'math', title: `${marker}校考`, exam_date: '2026-11-10',
    earned_points: 60, max_points: 100, confirmed_by_user: true,
  }, true)
  const { items } = await p2Post(request, `/api/school-exams/${exam.id}/items`, {
    items: [{ question_label: `${marker}函数失分题`, knowledge_id: 'math.func.linear',
      earned_points: 2, max_points: 10, scoring_origin: 'manual_entry' }],
  }, true)
  expect(items[0].confirmed_by_user).toBe(true)
  const confirmedStem = await request.patch(`/api/school-exams/${exam.id}/items/${items[0].id}/stem`, {
    headers: adminHeaders, data: { stem_text: `${marker}原校考函数题：说明一次函数的变化规律。`,
      student_answer_text: '虚构测试数据：原作答遗漏理由。', confirm: true },
  })
  expect(confirmedStem.ok(), await confirmedStem.text()).toBeTruthy()
  const index = await p2Get(request, '/api/student/textbook-index')
  const entries = index.entries.filter((entry: { book_id: string; kind?: string }) =>
    entry.book_id === 'ethics-pep-approved2024-g9-upper' && entry.kind === 'lesson').slice(0, 3)
  expect(entries).toHaveLength(3)

  async function source(subject: string) {
    const created = await p2Post(request, '/api/admin/p2/sources', {
      title: `${marker}-${subject}`, subject, rights_status: 'licensed', verified: true,
    }, true)
    let attachment: { id: string; sha256: string } | undefined
    if (subject === 'math') {
      const uploaded = await request.post(`/api/admin/sources/${created.id}/attachments?filename=synthetic-p2.pdf`, {
        headers: { ...adminHeaders, 'Content-Type': 'application/pdf' }, data: syntheticPaper(),
      })
      expect(uploaded.ok(), await uploaded.text()).toBeTruthy()
      attachment = await uploaded.json()
    }
    await p2Post(request, `/api/admin/sources/${created.id}/review`, {
      exam_year: 2026, source_url: 'https://example.org/synthetic-p2', acquired_at: '2026-12-04',
      rights_status: 'licensed', rights_basis: '虚构测试数据：测试代码原创，无第三方原卷',
      applicable: true, applicability_note: '虚构测试数据：仅验证 P2 机制，不验证真实题目内容',
      reviewed_by_human: true,
    }, true)
    return { id: created.id as string, attachment }
  }
  const mathSource = await source('math')
  const ethicsSource = await source('ethics')
  const math: Array<{ id: string; label: string; pool: string; requirements: string[] }> = []
  const ethics: Array<{ id: string; label: string; entry: typeof entries[number] }> = []
  async function question(source: { id: string; attachment?: { id: string; sha256: string } }, specialty: string, pool: string, label: string, n: number, entry?: typeof entries[number]) {
    const requirements = [`${label}：列出依据`, `${label}：规范推理与结论`]
    const q = await p2Post(request, '/api/admin/p2/questions', {
      source_document_id: source.id, stem: `${label}。请写出推理。`,
      reference_answer: `${label}参考答案（虚构测试数据）：使用定义并说明理由。`, max_points: 10,
      ...(source.attachment ? { attachment_id: source.attachment.id,
        attachment_confirmation: { method: 'ai', reviewer: 'synthetic-test-fixture',
          model: 'synthetic-model-identifier', sha256: source.attachment.sha256 } } : {}),
      content: { specialty, pool, budget_seconds: 900,
      rubric: {
        version: 'synthetic-v1', basis: 'project_training', parts: [{ id: 'all', max_points: '10' }],
        steps: requirements.map((requirement, i) => ({ id: `s${i + 1}`, part_id: 'all', requirement,
          max_points: '5', equivalent: '接受合理等价表达', omission: '缺少理由或结论' })),
      },
      source_locator: { label, synthetic: true, question_number: n,
        ...(entry ? { index_entry_id: entry.id, book_id: entry.book_id, printed_page: entry.page,
          pdf_page: entry.pdf_page, chapter: entry.chapter, origin: 'project_original_scenario',
          textbook_sha256: '39a7fc37373cd5ecd6dd6dfcadc407deeaa4ffd63e40ddffdf1a8efab498d9e1' } : {}) },
      ...(entry ? { index_entry_id: entry.id } : {}) },
    }, true)
    await p2Post(request, `/api/admin/p2/questions/${q.id}/review`, {
      method: 'ai', reviewer: 'synthetic-test-fixture', model: 'synthetic-model-identifier',
      conclusion: 'approved', issues: [], resolution: '虚构测试记录，无真实内容审核含义',
      derivation: '虚构测试推导：仅验证审核元数据与发布门禁', scoring_basis: '虚构测试项目训练规则',
    }, true)
    await p2Post(request, `/api/admin/p2/questions/${q.id}/publish`, undefined, true)
    return { id: q.id as string, label, pool, requirements }
  }
  for (let i = 0; i < 4; i++) {
    math.push(await question(mathSource, 'math_function', i < 2 ? 'training' : 'reserved', `${marker}数学${i + 1}`, i + 1))
  }
  for (const [i, entry] of entries.entries()) {
    const q = await question(ethicsSource, 'ethics_open_book', 'training', `${marker}道法${i + 1}`, i + 1, entry)
    ethics.push({ id: q.id, label: q.label, entry })
  }
  return { marker, goalId: goal.id as string, examId: exam.id as string, sourceItemId: items[0].id as string,
    math, ethics, textbookIndex: index }
}
