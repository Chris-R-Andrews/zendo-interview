import { describe, expect, it } from 'vitest'
import { fmtDeltaKw, fmtDuration, fmtShareOfRise, fmtUtcTimestamp } from './format'

describe('format', () => {
  it('signs a change in kW', () => {
    expect(fmtDeltaKw(12.34)).toBe('+12.3 kW')
    expect(fmtDeltaKw(-4)).toBe('−4.0 kW')
  })

  it('reads an API timestamp as UTC', () => {
    expect(fmtUtcTimestamp('2026-12-10T19:45:00')).toBe('19:45')
  })

  it('writes durations in minutes, then hours and minutes', () => {
    expect(fmtDuration(45)).toBe('45 min')
    expect(fmtDuration(135)).toBe('2 h 15 min')
  })

  it('shows a share of the rise only for something that rose', () => {
    expect(fmtShareOfRise(42.4, 5)).toBe('42%')
    expect(fmtShareOfRise(-3, -0.2)).toBe('')
    expect(fmtShareOfRise(null, 5)).toBe('')
  })
})
