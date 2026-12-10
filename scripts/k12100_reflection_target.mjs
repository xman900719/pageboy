function identity(raw) {
  return String(raw ?? '').normalize('NFKC').replace(/\s+/gu, '').toLowerCase()
}

function fullDate(raw) {
  const found = String(raw ?? '').match(/(?:^|[^\d])(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})(?!\d)/)
  if (!found) return ''
  const value = `${found[1]}-${found[2].padStart(2, '0')}-${found[3].padStart(2, '0')}`
  const time = Date.parse(value + 'T00:00:00Z')
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === value ? value : ''
}

function sourceId(value) {
  if (value == null || value === '') return ''
  if (typeof value === 'number' && !Number.isSafeInteger(value)) throw new Error('REFLECTION_UNSAFE_ID')
  if (typeof value !== 'string' && typeof value !== 'number') throw new Error('REFLECTION_INVALID_ID')
  return String(value).trim()
}

// Match a unique structured exam AND a unique independently identified DOM card.
// Never assign a source date or ID from the requested identity.
export function selectExactReflectionCard(rows, cardTexts, args) {
  const name = identity(args.examKeyword)
  const day = args.examDate
  if (!name || fullDate(day) !== day || args.maxExams !== 1 || args.fetchCardImages) {
    throw new Error('REFLECTION_TARGET_REQUIRED')
  }
  if (!Array.isArray(rows) || !Array.isArray(cardTexts)) throw new Error('REFLECTION_IDENTITY_UNAVAILABLE')
  const entries = rows.map(row => row?.examData && typeof row.examData === 'object' ? row.examData : row).filter(Boolean)
  const requestedId = sourceId(args.externalExamId)
  const matches = []
  for (const ex of entries) {
    const sourceName = identity(ex.examName)
    if (!sourceName) continue
    if (!requestedId && sourceName !== name) continue
    const ids = new Set([ex._id, ex.examId, ex.id].map(sourceId).filter(Boolean))
    if (ids.size > 1) throw new Error('REFLECTION_CONFLICTING_IDS')
    const externalId = [...ids][0] || ''
    if (requestedId && externalId !== requestedId) continue
    const dates = new Set([fullDate(ex.examDate), fullDate(ex.examTime)].filter(Boolean))
    if (dates.size > 1) throw new Error('REFLECTION_CONFLICTING_DATES')
    if (dates.size === 1 && !dates.has(day)) continue
    const cards = cardTexts.map((text, index) => {
      const lines = String(text ?? '').split('\n').map(line => line.trim()).filter(Boolean)
      const dates = new Set(lines.map(fullDate).filter(Boolean))
      return { index, nameMatch: lines.some(line => identity(line) === sourceName), dates }
    }).filter(card => card.nameMatch && (card.dates.size === 0 || (card.dates.size === 1 && card.dates.has(day))))
    if (cards.length !== 1) throw new Error('REFLECTION_CARD_NOT_UNIQUE')
    if (cards[0].dates.size === 0 && entries.filter(row => identity(row.examName) === sourceName).length !== 1) {
      throw new Error('REFLECTION_CARD_DATE_REQUIRED')
    }
    if (dates.size === 0 && !cards[0].dates.has(day)) continue
    matches.push({ index: cards[0].index, examName: String(ex.examName).trim(),
      examDate: dates.size ? [...dates][0] : [...cards[0].dates][0], externalId })
  }
  if (matches.length !== 1) throw new Error('REFLECTION_EXAM_NOT_UNIQUE')
  return matches[0]
}

export function assertSafeReflectionQuestionIds(questions, pages) {
  for (const row of [...questions, ...pages.flatMap(page => page?.questionVOS || [])]) {
    sourceId(row?.id)
    sourceId(row?.questionId)
  }
}
