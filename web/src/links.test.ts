import { describe, expect, it } from 'vitest'
import { analysisHref, floorAnalysisHref } from './links'

describe('links', () => {
  it('links to an analysis, with a past time and lookback when given', () => {
    expect(analysisHref(7)).toBe('#/analysis?device=7')
    expect(analysisHref(7, '2026-12-10T19:45', 12)).toBe('#/analysis?device=7&at=2026-12-10T19%3A45&lookback=12')
  })

  it('links to the floor plan with an analysis drawn on it', () => {
    expect(floorAnalysisHref(7, null, 12)).toBe('#/floor?analysis=7&lookback=12')
  })
})
