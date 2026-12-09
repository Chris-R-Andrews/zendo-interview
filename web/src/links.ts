/** Links between screens, as URL hashes. */

/** Root cause analysis of a device, optionally at a past time (naive UTC) and lookback. */
export const analysisHref = (deviceId: number, at?: string | null, lookback?: number | null) =>
  `#/analysis?${query(deviceId, at, lookback)}`

/** The floor plan with a device's root cause analysis drawn on it. */
export const floorAnalysisHref = (deviceId: number, at?: string | null, lookback?: number | null) =>
  `#/floor?analysis=${query(deviceId, at, lookback).slice('device='.length)}`

function query(deviceId: number, at?: string | null, lookback?: number | null) {
  const params = new URLSearchParams({ device: String(deviceId) })
  if (at) params.set('at', at)
  if (lookback) params.set('lookback', String(lookback))
  return params.toString()
}
