import { describe, expect, it } from 'vitest'
import { ApiError, describeError, describeErrorDetail } from './api'
import {
  formatBeijingDate,
  formatBeijingDateTime,
  shortTime,
  todayBeijingDate,
  todayBeijingMonth,
  VIEWS,
} from './copy'
import {
  formatStudentKnowledgeLabel,
  getK12ScoreStatusLabel,
  getParserModeLabel,
  getReleaseStatusLabel,
  getReportMatchStateLabel,
  getReportStatusLabel,
  getSchoolErrorCategoryLabel,
  getSubjectLabel,
  getSyncJobStateLabel,
  isMathFunctionKnowledgeCode,
  isMathFunctionTopic,
} from './config/knowledge'
import { P2_TIMED_BUDGET_MINUTES, P2_TIMED_BUDGET_SECONDS, p2RemainingLabel } from './specialTrainingState'
import { formatComparisonStatus, formatTrainingStatus } from './effectObservationState'

describe('PLAN-UI-02 localization, timezone, and hardcoding governance', () => {
  it('returns safe Chinese fallbacks for unknown status/enum codes instead of raw English', () => {
    expect(getSubjectLabel('unknown_subj')).toBe('未知学科')
    expect(getReportMatchStateLabel('MYSTERY_STATE')).toBe('状态未知')
    expect(getReportStatusLabel('weird_status')).toBe('状态未知')
    expect(getSyncJobStateLabel('phantom_state')).toBe('状态未知')
    expect(getK12ScoreStatusLabel('unmapped_score_state')).toBe('状态未知')
    expect(getReleaseStatusLabel('beta_unknown')).toBe('未知状态')
    expect(getSchoolErrorCategoryLabel('unknown_cat')).toBe('未归类错因')
    expect(getParserModeLabel('experimental_engine')).toBe('常规解析')
    expect(formatTrainingStatus('unknown_status' as never)).toBe('训练状态未知')
    expect(formatComparisonStatus('unknown_cmp' as never)).toBe('可比状态未知')
  })

  it('separates friendly Chinese API errors from technical diagnostic codes', () => {
    const err500 = new ApiError(500, 'INTERNAL_RAW_TRACE')
    expect(describeError(err500)).toBe('服务暂时不可用，请稍后重试。')
    expect(describeError(err500)).not.toContain('INTERNAL_RAW_TRACE')
    expect(describeError(err500, { includeDiagnostic: true })).toContain('INTERNAL_RAW_TRACE')

    const detail400 = describeErrorDetail(new ApiError(400, 'UNKNOWN_ENUM_CODE'))
    expect(detail400.message).toBe('当前操作未能完成，请核对信息或稍后重试。')
    expect(detail400.diagnostic).toContain('UNKNOWN_ENUM_CODE')

    expect(describeError(new Error('TypeError: raw english error'))).toBe('操作未能完成，请稍后重试。')
  })

  it('formats dates and times in Beijing timezone across midnight and month-end UTC boundaries', () => {
    // 2026-11-30 16:30 UTC === 2026-12-01 00:30 Asia/Shanghai
    const crossMonthUtc = '2026-11-30T16:30:00Z'
    expect(formatBeijingDateTime(crossMonthUtc)).toBe('2026-12-01 00:30')
    expect(formatBeijingDate(crossMonthUtc)).toBe('2026-12-01')
    expect(shortTime(crossMonthUtc)).toBe('12-01 00:30')
    expect(todayBeijingDate(new Date(crossMonthUtc))).toBe('2026-12-01')
    expect(todayBeijingMonth(new Date(crossMonthUtc))).toBe('2026-12')
  })

  it('identifies formal and candidate math function knowledge points without brittle regexes', () => {
    expect(isMathFunctionKnowledgeCode('math.func.quadratic')).toBe(true)
    expect(isMathFunctionKnowledgeCode('math_cand.func.linear')).toBe(true)
    expect(isMathFunctionKnowledgeCode('math.geo.circle')).toBe(false)
    expect(isMathFunctionTopic('二次函数的图象、性质与极值应用')).toBe(true)
    expect(isMathFunctionTopic('全等三角形的判定')).toBe(false)
  })

  it('uses unified single-source training budget constants and unified school-exam terminology', () => {
    expect(P2_TIMED_BUDGET_SECONDS).toBe(1800)
    expect(P2_TIMED_BUDGET_MINUTES).toBe(30)
    expect(p2RemainingLabel(0)).toBe('30:00')
    expect(VIEWS.map(v => v.hint).join(' ')).toContain('学校考试')
    expect(VIEWS.map(v => v.hint).join(' ')).not.toMatch(/真实考试|真实校考/)
  })

  it('localizes ethics.general and hides unknown internal knowledge codes honestly on student views', () => {
    expect(formatStudentKnowledgeLabel('ethics.general')).toBe('道法综合主题')
    expect(formatStudentKnowledgeLabel('ethics.law_citizenship')).toBe('法治与公民权利义务')
    expect(formatStudentKnowledgeLabel('ethics.national_values')).toBe('家国情怀与核心价值观')
    expect(formatStudentKnowledgeLabel('ethics.unmapped_demo')).toBe('待确认知识点')
    expect(formatStudentKnowledgeLabel('math.unknown.node')).toBe('待确认知识点')
    expect(formatStudentKnowledgeLabel('')).toBe('待确认知识点')
    expect(formatStudentKnowledgeLabel('二次函数综合')).toBe('二次函数综合')
  })
})
