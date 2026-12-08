import type { P3ComparisonStatus, P3TimingRelation, P3TrainingStatus } from './api'

export const TRAINING_STATUS_LABELS: Record<P3TrainingStatus, string> = {
  not_started: '尚未开始针对性训练',
  in_progress: '训练进行中',
  self_check_pending: '已封卷，待完成逐采分点自检',
  needs_remediation: '自检未达 85% 门槛，建议新开训练链',
  passed: '已达 85% 训练自检门槛（仅训练过程记录）',
  completed: '开卷四环节训练已保存完成',
  assessment_unavailable: '自检数据不可用（采分细则或作答快照异常）',
  data_integrity_issue: '已封卷但环节记录缺失（只读异常）',
  not_applicable: '非专项训练学科（按校考复盘与客观复测观察）',
}

export const COMPARISON_STATUS_LABELS: Record<P3ComparisonStatus, string> = {
  awaiting_comparison_review: '待人工九维可比性审核',
  verified_comparable: '人工核实可比（学校考试事实）',
  reviewed_incomparable: '人工判定不可比／证据不足',
  source_unavailable: '原校考或后续校考源事实已不可核验（只读历史）',
}

export const TIMING_RELATION_LABELS: Record<P3TimingRelation, string> = {
  in_window: '完整发生在两次校考之间',
  in_progress_during_window: '两次校考之间启动，尚未封卷完成',
  not_confirmed_in_window: '无法确认完整发生在两次校考之间',
  after_later_exam: '训练发生在后续校考之后',
  no_training: '暂无对应训练链',
}

export const REFLECTION_STATUS_LABELS: Record<'pending' | 'needs_revision' | 'completed', string> = {
  pending: '待完成校考复盘',
  needs_revision: '复盘待补充完善',
  completed: '已完成校考复盘',
}

export const CHANGE_LABELS: Record<'improved' | 'unchanged' | 'declined', string> = {
  improved: '得分高于前次',
  unchanged: '得分与前次持平',
  declined: '得分低于前次',
}

export function formatTrainingStatus(status: P3TrainingStatus): string {
  return TRAINING_STATUS_LABELS[status] ?? '训练状态未知'
}

export function formatComparisonStatus(status: P3ComparisonStatus): string {
  return COMPARISON_STATUS_LABELS[status] ?? '可比状态未知'
}

export function formatTimingRelation(rel: P3TimingRelation): string {
  return TIMING_RELATION_LABELS[rel] ?? '时序关系未知'
}

export function formatReflectionStatus(status: 'pending' | 'needs_revision' | 'completed'): string {
  return REFLECTION_STATUS_LABELS[status] ?? '复盘状态未知'
}

export function formatChangeLabel(change: 'improved' | 'unchanged' | 'declined' | null | undefined): string {
  return change ? (CHANGE_LABELS[change] ?? '暂无可比结论') : '暂无可比结论'
}
