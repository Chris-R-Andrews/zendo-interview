import type { RackChange, RootCauseAnalysis } from './api'

export const HOT_RACK_PCT = 80
const DEFAULT_RACK_ROWS = 10

export const hasRise = (analysis: RootCauseAnalysis) => analysis.steps.length > 0

/** The racks an analysis picks out: those above their normal range after a rise,
 * or, without one, those above HOT_RACK_PCT of their own rating. */
export function pickedRacks(analysis: RootCauseAnalysis): RackChange[] {
  if (hasRise(analysis)) {
    return analysis.racks.filter((rack) => rack.abnormal)
  }
  return analysis.racks.filter((rack) => rack.current_pct_of_capacity > HOT_RACK_PCT)
}

/** The racks the table lists: every rack with `showAll`; otherwise the largest
 * few picked out, or the largest few of all racks when none is. */
export function shownRacks(analysis: RootCauseAnalysis, showAll: boolean): RackChange[] {
  if (showAll) return analysis.racks
  const picked = pickedRacks(analysis)
  const candidates = picked.length > 0 ? picked : analysis.racks
  return candidates.slice(0, DEFAULT_RACK_ROWS)
}
