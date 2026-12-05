import { describe, expect, it } from 'vitest'
import { mergeP2Drafts, p2ElapsedLabel, p2NextStage, serverP2Draft } from './p2State'
import type { P2SessionItem } from './api'

function item(overrides: Partial<P2SessionItem> = {}): P2SessionItem {
  return {id: 'q1', question_version_id: 'v1', stem: '虚构测试数据', draft: 'server received', budget_seconds: 900, attempt_id: null, ...overrides}
}

describe('P2 persisted draft boundary', () => {
  it('keeps text typed during an in-flight renewal without claiming it is server saved', () => {
    const local = serverP2Draft(item({draft: 'typed after request'}))
    const dirty = new Set(['q1'])
    const merged = mergeP2Drafts([item()], {q1: local}, dirty, false)
    expect(merged.q1?.answer).toBe('typed after request')
    expect(dirty.has('q1')).toBe(true)
  })
  it('restores the server draft when the local entry is clean', () => {
    const merged = mergeP2Drafts([item()], {q1: serverP2Draft(item({draft: 'old local'}))}, new Set(), false)
    expect(merged.q1?.answer).toBe('server received')
  })
  it('shows only the frozen server draft after sealing, including empty unanswered work', () => {
    const local = {q1: serverP2Draft(item({draft: 'offline only'}))}
    expect(mergeP2Drafts([item({draft: ''})], local, new Set(['q1']), true).q1?.answer).toBe('')
  })
  it('recovers all four ethics steps independently from the written answer', () => {
    const draft = serverP2Draft(item({draft: 'final', ethics_steps: {retrieval: 'printed page 2, physical page 7', matching: 'reason', application: 'material', expression: 'normative answer'}}))
    expect(draft.ethics).toEqual({retrieval: 'printed page 2, physical page 7', matching: 'reason', application: 'material', expression: 'normative answer'})
    expect(draft.answer).toBe('final')
  })
  it('exposes only the agreed three-stage progression', () => {
    expect(p2NextStage('correction')).toBe('variation')
    expect(p2NextStage('variation')).toBe('timed')
    expect(p2NextStage('timed')).toBeNull()
    expect(p2NextStage('open_book')).toBeNull()
  })
  it('formats the received server duration without extending or rounding its budget', () => {
    expect(p2ElapsedLabel(1799999)).toBe('29分59秒')
    expect(p2ElapsedLabel(1800000)).toBe('30分00秒')
  })
})
