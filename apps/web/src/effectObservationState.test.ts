import { describe, expect, it } from 'vitest'
import { dishonestLearningClaims } from './honestLanguage'
import {
  CHANGE_LABELS,
  COMPARISON_STATUS_LABELS,
  REFLECTION_STATUS_LABELS,
  TIMING_RELATION_LABELS,
  TRAINING_STATUS_LABELS,
  formatChangeLabel,
  formatComparisonStatus,
  formatReflectionStatus,
  formatTimingRelation,
  formatTrainingStatus,
} from './effectObservationState'

describe('p3State honest labels', () => {
  it('covers all 9 training statuses, 4 comparison statuses, and 5 timing relations without dishonest claims', () => {
    expect(Object.keys(TRAINING_STATUS_LABELS)).toHaveLength(9)
    expect(Object.keys(COMPARISON_STATUS_LABELS)).toHaveLength(4)
    expect(Object.keys(TIMING_RELATION_LABELS)).toHaveLength(5)

    const allTexts = [
      ...Object.values(TRAINING_STATUS_LABELS),
      ...Object.values(COMPARISON_STATUS_LABELS),
      ...Object.values(TIMING_RELATION_LABELS),
      ...Object.values(REFLECTION_STATUS_LABELS),
      ...Object.values(CHANGE_LABELS),
      formatTrainingStatus('passed'),
      formatComparisonStatus('verified_comparable'),
      formatTimingRelation('in_window'),
      formatReflectionStatus('completed'),
      formatChangeLabel('improved'),
      formatChangeLabel(null),
    ]
    for (const text of allTexts) {
      expect(dishonestLearningClaims(text)).toEqual([])
    }
  })
})
