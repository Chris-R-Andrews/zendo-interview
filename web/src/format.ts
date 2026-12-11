const kw = new Intl.NumberFormat(undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 })

export const fmtKw = (value: number | null) => (value === null ? '—' : `${kw.format(value)} kW`)
export const fmtPct = (pct: number | null) => (pct === null ? '—' : `${pct.toFixed(0)}%`)
/** A change in kW with its sign, e.g. +12.3 kW or −4.0 kW. */
export const fmtDeltaKw = (value: number) => `${value < 0 ? '−' : '+'}${kw.format(Math.abs(value))} kW`

/** API timestamps are UTC but have no time zone, so add one before parsing. */
export const parseUtc = (timestamp: string) => new Date(`${timestamp}Z`)

const utcTime = new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit', timeZone: 'UTC', hourCycle: 'h23' })
/** A date's UTC time of day, e.g. 14:32. */
export const fmtUtcTime = (date: Date | number) => utcTime.format(date)

/** An API timestamp's time of day, e.g. 14:32. */
export const fmtUtcTimestamp = (timestamp: string) => fmtUtcTime(parseUtc(timestamp))

export function fmtDuration(minutes: number) {
  if (minutes < 60) return `${minutes} min`
  const hours = Math.floor(minutes / 60)
  return `${hours} h ${minutes % 60} min`
}

/** A percentage of the rise, or a dash if this item did not go up. */
export function fmtShareOfRise(sharePct: number | null, changeKw: number) {
  if (sharePct === null || changeKw <= 0) return ''
  return `${sharePct.toFixed(0)}%`
}

const DEVICE_TYPE_LABELS: Record<string, string> = { msb: 'Main switchboard', ups: 'UPS', pdu: 'PDU', rack_pdu: 'Rack PDU' }

export const deviceTypeLabel = (deviceType: string) => DEVICE_TYPE_LABELS[deviceType] ?? deviceType
