import { describe, expect, it } from 'vitest'
import type { RackChange, RootCauseAnalysis } from './api'
import { pickedRacks, shownRacks } from './analysisRacks'

function rack(rackId: number, flags: { abnormal?: boolean; hot?: boolean } = {}): RackChange {
  return { rack_id: rackId, abnormal: flags.abnormal ?? false, hot: flags.hot ?? false } as RackChange
}

function analysis(racks: RackChange[], rose: boolean): RootCauseAnalysis {
  const steps = rose ? [{ onset: '2026-12-10T19:45:00', change_kw: 10, by_tenant: [], by_downstream: [] }] : []
  return { racks, steps } as unknown as RootCauseAnalysis
}

describe('pickedRacks', () => {
  it('picks racks above their normal range after a rise', () => {
    const racks = [rack(1, { abnormal: true }), rack(2, { hot: true }), rack(3)]
    expect(pickedRacks(analysis(racks, true)).map((r) => r.rack_id)).toEqual([1])
  })

  it('picks hot racks when nothing rose', () => {
    const racks = [rack(1, { abnormal: true }), rack(2, { hot: true }), rack(3)]
    expect(pickedRacks(analysis(racks, false)).map((r) => r.rack_id)).toEqual([2])
  })
})

describe('shownRacks', () => {
  const manyRacks = Array.from({ length: 15 }, (_, index) => rack(index + 1, { abnormal: index < 12 }))

  it('shows the first ten picked racks', () => {
    const shown = shownRacks(analysis(manyRacks, true), false)
    expect(shown.map((r) => r.rack_id)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
  })

  it('shows the first ten of all racks when none is picked', () => {
    const racks = Array.from({ length: 15 }, (_, index) => rack(index + 1))
    expect(shownRacks(analysis(racks, true), false)).toHaveLength(10)
  })

  it('shows every rack when asked', () => {
    expect(shownRacks(analysis(manyRacks, true), true)).toHaveLength(15)
  })
})
