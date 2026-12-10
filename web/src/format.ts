const kw = new Intl.NumberFormat(undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 })

export const fmtKw = (value: number | null) => (value === null ? '—' : `${kw.format(value)} kW`)
export const fmtPct = (pct: number | null) => (pct === null ? '—' : `${pct.toFixed(0)}%`)
/** A change in kW, always signed: +12.3 kW, −4.0 kW. */
export const fmtDeltaKw = (value: number) => `${value < 0 ? '−' : '+'}${kw.format(Math.abs(value))} kW`

/** The API's timestamps are naive UTC. */
export const parseUtc = (timestamp: string) => new Date(`${timestamp}Z`)

const utcTime = new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit', timeZone: 'UTC', hourCycle: 'h23' })
/** A time of day in UTC, as root cause analysis reports times: 14:32. */
export const fmtUtcTime = (date: Date | number) => utcTime.format(date)

/** An API timestamp (naive UTC) as a time of day: 14:32. */
export const fmtUtcTimestamp = (timestamp: string) => fmtUtcTime(parseUtc(timestamp))

export function fmtDuration(minutes: number) {
  if (minutes < 60) return `${minutes} min`
  const hours = Math.floor(minutes / 60)
  return `${hours} h ${minutes % 60} min`
}

/** A share of a rise, shown only for something that rose. */
export function fmtShareOfRise(sharePct: number | null, changeKw: number) {
  if (sharePct === null || changeKw <= 0) return ''
  return `${sharePct.toFixed(0)}%`
}

const DEVICE_TYPE_LABELS: Record<string, string> = { msb: 'Main switchboard', ups: 'UPS', pdu: 'PDU', rack_pdu: 'Rack PDU' }

export const deviceTypeLabel = (deviceType: string) => DEVICE_TYPE_LABELS[deviceType] ?? deviceType
