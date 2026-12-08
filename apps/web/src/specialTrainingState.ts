import type { P2EthicsSteps, P2Session, P2SessionItem, P2Stage } from './api'

/** 数学限时独立检验累计有效作答预算唯一真值常量（30 分钟 = 1800 秒） */
export const P2_TIMED_BUDGET_SECONDS = 1800
export const P2_TIMED_BUDGET_MINUTES = P2_TIMED_BUDGET_SECONDS / 60

export interface P2Draft {
  answer: string
  errorReason: string
  ethics: P2EthicsSteps
}
export function serverP2Draft(item: P2SessionItem): P2Draft {
  return { answer: item.draft ?? '', errorReason: item.error_reason ?? '',
    ethics: {retrieval: '', matching: '', application: '', expression: '', ...item.ethics_steps} }
}

/** A renewal must not overwrite text typed while its request was in flight. */
export function mergeP2Drafts(items: P2SessionItem[], local: Record<string, P2Draft>, dirty: Set<string>, sealed: boolean): Record<string, P2Draft> {
  return Object.fromEntries(items.map(item => [item.id,
    !sealed && dirty.has(item.id) && local[item.id] ? local[item.id]! : serverP2Draft(item)]))
}
export function p2NextStage(stage: P2Stage): P2Stage | null {
  return stage === 'correction' ? 'variation' : stage === 'variation' ? 'timed' : null
}
export function p2ElapsedLabel(milliseconds: number): string {
  const seconds = Math.floor(Math.max(0, milliseconds) / 1000)
  return `${Math.floor(seconds / 60)}分${String(seconds % 60).padStart(2, '0')}秒`
}
export function p2RemainingLabel(milliseconds: number, budgetSeconds = P2_TIMED_BUDGET_SECONDS): string {
  const usedSec = Math.floor(Math.max(0, milliseconds) / 1000)
  const rem = Math.max(0, budgetSeconds - usedSec)
  return `${String(Math.floor(rem / 60)).padStart(2, '0')}:${String(rem % 60).padStart(2, '0')}`
}
/** 覆盖进行中、暂停中、以及「已封卷但尚未完成自检」的有效会话，避免遗漏必要学习步骤。 */
export function isP2SessionResumable(session: P2Session): boolean {
  if (session.status === 'active' || session.status === 'paused') return true
  if (session.status === 'sealed' && session.stage !== 'correction') {
    if (session.result) return !session.result.complete
    return session.items.some(it => Boolean(it.rubric?.length) && !it.scores)
  }
  return false
}

/** 数学三阶段流程进度步序（0: 原题纠错, 1: 同类变式, 2: 限时检验, 3: 完成本轮）。
 *  不得将尚未执行的阶段提前标记为已完成。 */
export function getMathRailStep(stage: P2Stage, session: P2Session | null): number {
  if (!session) {
    return stage === 'correction' ? 0 : stage === 'variation' ? 1 : 2
  }
  if (session.stage === 'correction') {
    return session.status === 'sealed' ? 1 : 0
  }
  if (session.stage === 'variation') {
    return session.status === 'sealed' ? 2 : 1
  }
  if (session.stage === 'timed') {
    return session.status === 'sealed' && Boolean(session.result?.complete) ? 3 : 2
  }
  return 2
}
