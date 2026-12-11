import type { GrowthExam, GrowthStatus } from './api'


export function areExamAndGoalComparable(
  exam: Pick<GrowthExam, 'earned_points' | 'max_points'> | null | undefined,
  goal: GrowthStatus['current_goal'] | null | undefined,
): boolean {
  if (!exam || exam.earned_points === null || exam.max_points === null || !goal) {
    return false
  }
  return Math.abs(exam.max_points - goal.max_points) <= 0.01
}


export function formatSubjectOverviewSummary(growth: GrowthStatus | null | undefined): string {
  if (!growth) return '加载中'
  const exam = (growth.school_exams ?? []).find(e => e.earned_points !== null && e.max_points !== null) ?? null
  const goal = growth.current_goal ?? null
  const scoreTxt = exam ? `${exam.earned_points}` : '待核对'
  const goalTxt = goal ? `${goal.target_points}` : '未设目标'

  if (!exam || !goal) {
    return `${scoreTxt} · ${goalTxt}`
  }
  if (!areExamAndGoalComparable(exam, goal)) {
    return `${scoreTxt} ｜ ${goalTxt}（口径不同）`
  }
  return `${scoreTxt} → ${goalTxt}`
}
