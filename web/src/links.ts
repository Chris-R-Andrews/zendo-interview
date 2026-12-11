/** Links between screens, as URL hashes. */

/** A link to a device's root cause analysis, optionally at a past time and with a lookback. */
export function analysisHref(deviceId: number, at?: string | null, lookback?: number | null) {
  return `#/analysis?${query('device', deviceId, at, lookback)}`
}

/** A link to the floor plan with a device's analysis highlighted. */
export function floorAnalysisHref(deviceId: number, at?: string | null, lookback?: number | null) {
  return `#/floor?${query('analysis', deviceId, at, lookback)}`
}

function query(deviceParam: string, deviceId: number, at?: string | null, lookback?: number | null) {
  const params = new URLSearchParams({ [deviceParam]: String(deviceId) })
  if (at) params.set('at', at)
  if (lookback) params.set('lookback', String(lookback))
  return params.toString()
}
