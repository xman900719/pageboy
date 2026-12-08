import { describe, expect, it } from 'vitest'
import type { GrowthStatus } from './api'
import { areExamAndGoalComparable, formatSubjectOverviewSummary } from './homeSummary'

function makeGrowth(
  exam: { earned_points: number | null; max_points: number | null } | null,
  goal: { target_points: number; max_points: number } | null,
): GrowthStatus {
  return {
    subject: 'physics',
    current_goal: goal
      ? { id: 'g1', version: 1, target_points: goal.target_points, max_points: goal.max_points, minutes_per_day: 20 }
      : null,
    school_exams: exam
      ? [{ exam_id: 'e1', title: '阶段考试', exam_date: '2026-11-12', earned_points: exam.earned_points, max_points: exam.max_points, confirmed_by_user: true, missing_reason: null }]
      : [],
    opportunities: [],
    progress_records: [],
    strengths: [],
    weaknesses: [],
    developing: [],
    untested_highlights: [],
    domain_radar: [],
    knowledge_status: 'ready',
    disclaimer: '',
    planning_threshold: 0.85,
  } as unknown as GrowthStatus
}

describe('home 5-subject score & goal summary without max_points', () => {
  it('shows earned and target scores without max_points when max_points match', () => {
    const g = makeGrowth({ earned_points: 69, max_points: 100 }, { target_points: 85, max_points: 100 })
    expect(formatSubjectOverviewSummary(g)).toBe('69 → 85')
    expect(areExamAndGoalComparable(g.school_exams?.[0], g.current_goal)).toBe(true)
  })

  it('refuses direct arrow comparison when max_points differ', () => {
    const g = makeGrowth({ earned_points: 55, max_points: 70 }, { target_points: 85, max_points: 100 })
    const summary = formatSubjectOverviewSummary(g)
    expect(summary).toBe('55 ｜ 85（口径不同）')
    expect(summary).not.toContain('→')
    expect(areExamAndGoalComparable(g.school_exams?.[0], g.current_goal)).toBe(false)
  })

  it('handles unconfirmed exam or missing goal honestly', () => {
    expect(formatSubjectOverviewSummary(null)).toBe('加载中')
    expect(formatSubjectOverviewSummary(makeGrowth(null, { target_points: 80, max_points: 100 }))).toBe('待核对 · 80')
    expect(formatSubjectOverviewSummary(makeGrowth({ earned_points: 69, max_points: 100 }, null))).toBe('69 · 未设目标')
  })
})
