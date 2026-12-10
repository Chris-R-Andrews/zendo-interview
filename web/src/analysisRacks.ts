import type { RackChange, RootCauseAnalysis } from './api'

export const HOT_RACK_PCT = 80
const DEFAULT_RACK_ROWS = 10

export const hasRise = (analysis: RootCauseAnalysis) => analysis.steps.length > 0

/** The racks to highlight. After a rise, racks above their normal range.
 * Without a rise, racks above 80% of their own rating. */
export function pickedRacks(analysis: RootCauseAnalysis): RackChange[] {
  if (hasRise(analysis)) {
    return analysis.racks.filter((rack) => rack.abnormal)
  }
  return analysis.racks.filter((rack) => rack.current_pct_of_capacity > HOT_RACK_PCT)
}

/** The racks to list in the table: all racks if `showAll`, otherwise the ten
 * largest highlighted racks, or the ten largest racks if none are highlighted. */
export function shownRacks(analysis: RootCauseAnalysis, showAll: boolean): RackChange[] {
  if (showAll) return analysis.racks
  const picked = pickedRacks(analysis)
  const candidates = picked.length > 0 ? picked : analysis.racks
  return candidates.slice(0, DEFAULT_RACK_ROWS)
}
