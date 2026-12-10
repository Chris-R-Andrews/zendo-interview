/** Links between screens, as URL hashes. */

/** Root cause analysis of a device, optionally at a past time (naive UTC) and lookback. */
export function analysisHref(deviceId: number, at?: string | null, lookback?: number | null) {
  return `#/analysis?${query('device', deviceId, at, lookback)}`
}

/** The floor plan with a device's root cause analysis drawn on it. */
export function floorAnalysisHref(deviceId: number, at?: string | null, lookback?: number | null) {
  return `#/floor?${query('analysis', deviceId, at, lookback)}`
}

function query(deviceParam: string, deviceId: number, at?: string | null, lookback?: number | null) {
  const params = new URLSearchParams({ [deviceParam]: String(deviceId) })
  if (at) params.set('at', at)
  if (lookback) params.set('lookback', String(lookback))
  return params.toString()
}
