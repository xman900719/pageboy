





import knowledgeLabels from './knowledge-labels.json' with { type: 'json' }
import localeLabels from './locale-labels.json' with { type: 'json' }


export type KnowledgeMap = Record<string, string>

const LABELS: KnowledgeMap = knowledgeLabels as unknown as KnowledgeMap

export const LOCALE_PREFS = localeLabels.uiPreferences

/**
 * 获取知识点的本地化中文标签
 * @param id 知识点代号（支持经典 81 节点、2022 课标 135 候选节点及测试节点）
 * @returns 配置文件中配置的中文名称；若配置文件未定义则回退返回原始代号
 */
export function getKnowledgeLabel(id: string): string {
  if (!id) return ''
  return LABELS[id] ?? id
}




export function formatKnowledgeTitle(id: string): string {
  if (!id) return ''
  return LABELS[id] ?? id
}







export function formatStudentKnowledgeLabel(
  nameOrCode: string | null | undefined,
  fallback = '待确认知识点',
): string {
  const raw = (nameOrCode ?? '').trim()
  if (!raw) return fallback
  const mapped = LABELS[raw]
  if (mapped) return mapped
  if (/[\u4e00-\u9fa5]/.test(raw)) return raw
  if (/^[a-z0-9_]+(?:[.:_-][a-z0-9_]+)+$/i.test(raw)) return fallback
  return raw
}




export function getMediaTypeLabel(mediaType: string): string {
  if (!mediaType) return '未知文件类型'
  const map = localeLabels.mediaTypeLabels as Record<string, string>
  return map[mediaType] ?? '通用附件文件'
}




export function getModelVersionLabel(version: string): string {
  if (!version) return '默认规则模型'
  const map = localeLabels.modelVersionLabels as Record<string, string>
  return map[version] ?? '规则诊断模型'
}




export function getOperatorLabel(operatorId: string | null | undefined): string {
  if (!operatorId) return '未署名操作人'
  const map = localeLabels.operatorLabels as Record<string, string>
  return map[operatorId] ?? operatorId
}




export function getReleaseStatusLabel(status: string): string {
  const map = localeLabels.releaseStatusLabels as Record<string, string>
  return map[status] ?? '未知状态'
}




export function getDomainLabel(domainCode: string | null | undefined): string {
  if (!domainCode) return ''
  const map = localeLabels.domainLabels as Record<string, string>
  return map[domainCode] ?? getKnowledgeLabel(domainCode)
}




export function formatReleaseChineseName(releaseVersion: string): string {
  if (!releaseVersion) return ''
  const match = releaseVersion.match(/^(math|chinese|english|physics|chemistry|ethics)-v(\d+)(?:\.(.+))?$/)
  if (!match) return releaseVersion
  const subjMap = localeLabels.subjectLabels as Record<string, string>
  const subjName = subjMap[match[1]] ?? match[1]
  const verSuffix = match[3] ? ` 第 ${match[3]} 版` : ''
  return `${subjName} ${match[2]} 课标正式版${verSuffix}`
}




export function formatClauseTitle(
  clauseId: string,
  clauseObj?: {
    domain_title?: string | null
    theme_title?: string | null
    sub_theme?: string | null
    clause_number?: string | null
  }
): string {
  if (clauseObj) {
    const parts = [
      clauseObj.domain_title,
      clauseObj.theme_title,
      clauseObj.sub_theme,
    ].filter((x): x is string => Boolean(x && x.trim()))
    const num = clauseObj.clause_number ? `（${clauseObj.clause_number}）` : ''
    if (parts.length > 0) {
      return `${parts.join(' · ')}${num}`
    }
  }
  if (!clauseId) return ''
  const segs = clauseId.split(':')
  if (segs.length >= 6 && segs[0] === 'cs') {
    const subjMap = localeLabels.subjectLabels as Record<string, string>
    const domMap = localeLabels.domainLabels as Record<string, string>
    const modMap = localeLabels.clauseModuleLabels as Record<string, string>
    const subjName = subjMap[segs[1]] ?? segs[1]
    const domName = domMap[segs[4]] ?? segs[4]
    const modName = modMap[segs[5]] ?? segs[5]
    const tail = segs[segs.length - 1] ? `（条目 ${segs[segs.length - 1].toUpperCase()}）` : ''
    return `${subjName}课标 · ${domName} · ${modName}${tail}`
  }
  return clauseId
}


export const SCHOOL_ERROR_CATEGORY_KEYS = [
  'concept',
  'calculation',
  'reading',
  'method',
  'norm',
  'other',
] as const

export const SCHOOL_ERROR_CATEGORY_OPTIONS = SCHOOL_ERROR_CATEGORY_KEYS.map(key => ({
  value: key,
  label: (localeLabels.schoolErrorCategoryLabels as Record<string, string>)[key] ?? key,
}))


export function getSchoolErrorCategoryLabel(category: string | null | undefined): string {
  if (!category) return (localeLabels.schoolErrorCategoryLabels as Record<string, string>).uncategorized ?? '未归类错因'
  const map = localeLabels.schoolErrorCategoryLabels as Record<string, string>
  return map[category] ?? '未归类错因'
}


export function getSubjectLabel(subject: string | null | undefined): string {
  if (!subject) return '未知学科'
  const map = localeLabels.subjectLabels as Record<string, string>
  return map[subject] ?? '未知学科'
}


export function getSyncJobStateLabel(state: string | null | undefined): string {
  if (!state) return '状态未知'
  const map = localeLabels.syncJobStateLabels as Record<string, string>
  return map[state] ?? '状态未知'
}


export function getParserModeLabel(mode: string | null | undefined): string {
  if (!mode) return '标准解析'
  const map = localeLabels.parserModeLabels as Record<string, string>
  if (map[mode]) return map[mode]
  const baseMode = mode.split(':', 1)[0]
  if (map[baseMode]) return map[baseMode]
  if (mode.startsWith('deepseek_vision')) return map.deepseek_vision ?? '多模态智能识图'
  if (mode.startsWith('deepseek_')) return map.deepseek_text ?? '智能语义解析'
  if (mode.startsWith('external_')) return map.external_local_rules ?? '本地规则匹配'
  return '常规解析'
}


export function getK12ScoreStatusLabel(status: string | null | undefined): string {
  if (!status) return '状态未知'
  const map = localeLabels.k12ScoreStatusLabels as Record<string, string>
  return map[status] ?? '状态未知'
}


export function getStemModeLabel(mode: string | null | undefined): string {
  if (!mode) return '常规提取'
  const map = localeLabels.stemModeLabels as Record<string, string>
  return map[mode] ?? '常规提取'
}


export function getReportStatusLabel(status: string | null | undefined): string {
  if (!status) return '待处理'
  const map = localeLabels.reportStatusLabels as Record<string, string>
  return map[status] ?? '状态未知'
}


export function getReportMatchStateLabel(state: string | null | undefined): string {
  if (!state) return '待处理'
  const map = localeLabels.reportMatchStateLabels as Record<string, string>
  return map[state] ?? '状态未知'
}


export function getReportLinkMatchLabel(match: string | null | undefined): string {
  if (!match) return '待关联'
  const map = localeLabels.reportLinkMatchLabels as Record<string, string>
  return map[match] ?? '状态未知'
}


export function getReportScopeStatusLabel(scope: string | null | undefined): string {
  if (!scope) return '待核对'
  const map = localeLabels.reportScopeStatusLabels as Record<string, string>
  return map[scope] ?? '状态未知'
}


export function getKnowledgeNodeLevelLabel(level: number | null | undefined): string {
  const key = String(level ?? 3)
  const map = localeLabels.knowledgeNodeLevelLabels as Record<string, string>
  return map[key] ?? '知识节点'
}


export function getLegacyMappingActionLabel(action: string | null | undefined): string {
  if (!action) return '待核定'
  const map = localeLabels.legacyMappingActionLabels as Record<string, string>
  return map[action] ?? '待核定'
}

export interface KnowledgeOption {
  code: string
  label: string
  isCandidate: boolean
}

/**
 * 获取指定科目的可选知识点中文列表（从配置字典实时提取）
 * @param subject 学科英文标识
 * @param includeCandidate 是否包含 *_cand. 候选体系节点，默认不包含以保持与正式题库一致
 */
export function getSubjectKnowledgeOptions(
  subject: string | null | undefined,
  includeCandidate = false
): KnowledgeOption[] {
  if (!subject) return []
  const formalPrefix = `${subject}.`
  const candPrefix = `${subject}_cand.`
  const out: KnowledgeOption[] = []
  for (const [code, label] of Object.entries(LABELS)) {
    if (code === '$comment') continue
    if (code.startsWith(formalPrefix)) {
      out.push({ code, label, isCandidate: false })
    } else if (includeCandidate && code.startsWith(candPrefix)) {
      out.push({ code, label, isCandidate: true })
    }
  }
  return out
}





export function resolveKnowledgeCodeInput(input: string, subject?: string | null): string {
  const trimmed = input.trim()
  if (!trimmed) return ''
  if (LABELS[trimmed]) return trimmed

  const entries = Object.entries(LABELS).filter(([k]) => k !== '$comment')

  if (subject) {
    const formalPrefix = `${subject}.`
    const candPrefix = `${subject}_cand.`
    const formalMatch = entries.find(([k, v]) => k.startsWith(formalPrefix) && v === trimmed)
    if (formalMatch) return formalMatch[0]
    const candMatch = entries.find(([k, v]) => k.startsWith(candPrefix) && v === trimmed)
    if (candMatch) return candMatch[0]
  }
  const anyFormal = entries.find(([k, v]) => !k.includes('_cand.') && v === trimmed)
  if (anyFormal) return anyFormal[0]
  const anyMatch = entries.find(([, v]) => v === trimmed)
  return anyMatch ? anyMatch[0] : trimmed
}


const MATH_FUNCTION_CODE_PREFIXES = ['math.func.', 'math_cand.func.', 'math_cand.num_alg.func']


export function isMathFunctionKnowledgeCode(code: string | null | undefined): boolean {
  if (!code) return false
  return MATH_FUNCTION_CODE_PREFIXES.some(prefix => code === prefix || code.startsWith(prefix))
}


const MATH_FUNCTION_TOPIC_LABELS = new Set<string>(
  Object.entries(LABELS)
    .filter(([code]) => isMathFunctionKnowledgeCode(code))
    .map(([, label]) => label.trim())
    .filter(Boolean),
)


export function isMathFunctionTopic(topic: string | null | undefined): boolean {
  const clean = (topic ?? '').trim()
  if (!clean) return false
  if (isMathFunctionKnowledgeCode(clean)) return true
  if (MATH_FUNCTION_TOPIC_LABELS.has(clean)) return true
  for (const label of MATH_FUNCTION_TOPIC_LABELS) {
    if (clean.includes(label) || label.includes(clean)) return true
  }
  return false
}
