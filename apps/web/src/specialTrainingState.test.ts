import { describe, expect, it } from 'vitest'
import { getMathRailStep, isP2SessionResumable, mergeP2Drafts, p2ElapsedLabel, p2NextStage, p2RemainingLabel, serverP2Draft } from './specialTrainingState'
import type { P2Session, P2SessionItem } from './api'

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
    expect(p2RemainingLabel(65000, 1800)).toBe('28:55')
  })
  it('treats sealed sessions awaiting self-check as resumable without treating completed or correction sessions as pending', () => {
    const base = {
      id: 's1', specialty: 'math_function', stage: 'timed', status: 'sealed',
      goal_id: null, source_item_id: null, predecessor_id: null, revision: 1,
      used_ms: 1800000, budget_ms: 1800000, items: [item({rubric: [{id: 'r1', requirement: 'req', max_points: '5', omission: '', equivalent: ''}], scores: null})],
      result: { complete: false, passed: null, earned: '0', max_points: '5', missing_steps: ['r1'], message: '' },
    } as unknown as P2Session
    expect(isP2SessionResumable(base)).toBe(true)
    expect(isP2SessionResumable({ ...base, result: { complete: true, passed: true, earned: '5', max_points: '5', missing_steps: [], message: '' } })).toBe(false)
    expect(isP2SessionResumable({ ...base, stage: 'correction' })).toBe(false)
    expect(isP2SessionResumable({ ...base, status: 'paused' })).toBe(true)
  })
  it('tracks math rail step accurately without marking unexecuted stages as done', () => {
    const base = {
      id: 's2', specialty: 'math_function', stage: 'correction', status: 'active',
      goal_id: null, source_item_id: null, predecessor_id: null, revision: 1,
      used_ms: 0, budget_ms: 1800000, items: [],
      result: null,
    } as unknown as P2Session
    expect(getMathRailStep('correction', null)).toBe(0)
    expect(getMathRailStep('variation', null)).toBe(1)
    expect(getMathRailStep('timed', null)).toBe(2)
    expect(getMathRailStep('correction', base)).toBe(0)
    expect(getMathRailStep('correction', { ...base, stage: 'correction', status: 'sealed' })).toBe(1)
    expect(getMathRailStep('variation', { ...base, stage: 'variation', status: 'active' })).toBe(1)
    expect(getMathRailStep('variation', { ...base, stage: 'variation', status: 'sealed' })).toBe(2)
    expect(getMathRailStep('timed', { ...base, stage: 'timed', status: 'active' })).toBe(2)
    expect(getMathRailStep('timed', {
      ...base, stage: 'timed', status: 'sealed',
      result: { complete: false, passed: null, earned: '0', max_points: '5', missing_steps: ['r1'], message: '' },
    })).toBe(2)
    expect(getMathRailStep('timed', {
      ...base, stage: 'timed', status: 'sealed',
      result: { complete: true, passed: true, earned: '5', max_points: '5', missing_steps: [], message: '' },
    })).toBe(3)
  })
})
