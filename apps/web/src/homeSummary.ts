import type { GrowthExam, GrowthStatus } from './api'

/** F01/R01：比较最近学校考试与目标时，仅在满分一致（差值 ≤ 0.01）时允许直接对比 */
export function areExamAndGoalComparable(
  exam: Pick<GrowthExam, 'earned_points' | 'max_points'> | null | undefined,
  goal: GrowthStatus['current_goal'] | null | undefined,
): boolean {
  if (!exam || exam.earned_points === null || exam.max_points === null || !goal) {
    return false
  }
  return Math.abs(exam.max_points - goal.max_points) <= 0.01
}

/** R01：五科概览必须同时展示实际成绩/对应满分与目标/对应满分；不同满分禁止以箭头暗示直接比较 */
export function formatSubjectOverviewSummary(growth: GrowthStatus | null | undefined): string {
  if (!growth) return '加载中'
  const exam = (growth.school_exams ?? []).find(e => e.earned_points !== null && e.max_points !== null) ?? null
  const goal = growth.current_goal ?? null
  const scoreTxt = exam ? `${exam.earned_points}/${exam.max_points}` : '待核对'
  const goalTxt = goal ? `${goal.target_points}/${goal.max_points}` : '未设目标'

  if (!exam || !goal) {
    return `${scoreTxt} · ${goalTxt}`
  }
  if (!areExamAndGoalComparable(exam, goal)) {
    return `${scoreTxt} ｜ ${goalTxt}（满分不同）`
  }
  return `${scoreTxt} → ${goalTxt}`
}
