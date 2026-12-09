const kw = new Intl.NumberFormat(undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 })

export const fmtKw = (value: number | null) => (value === null ? '—' : `${kw.format(value)} kW`)
export const fmtPct = (pct: number | null) => (pct === null ? '—' : `${pct.toFixed(0)}%`)
