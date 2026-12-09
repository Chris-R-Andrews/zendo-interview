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
