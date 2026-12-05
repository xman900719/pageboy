import type { P2EthicsSteps, P2SessionItem, P2Stage } from './api'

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
