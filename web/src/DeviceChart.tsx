import { useState } from 'react'
import {
  Area,
  ComposedChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { api } from './api'
import { fmtKw, fmtPct } from './format'
import { useFetch } from './useFetch'

const REFRESH_MS = 30_000 // readings land once a minute
// The power path flags PDUs, UPSs and the MSB above this share of capacity; racks aren't flagged.
const SOFT_LIMIT = 0.8

// Window → bucket width, keeping every window around 300 points or fewer.
const WINDOWS = [
  { label: '1h', hours: 1, bucketMinutes: 1 },
  { label: '6h', hours: 6, bucketMinutes: 2 },
  { label: '24h', hours: 24, bucketMinutes: 5 },
]

/** The API's timestamps are naive UTC. */
const parseUtc = (timestamp: string) => new Date(`${timestamp}Z`).getTime()

const timeOfDay = new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit' })

interface Point {
  time: number
  load: number
  peak: number
}

export function DeviceChart({ deviceId }: { deviceId: number }) {
  const [window, setWindow] = useState(WINDOWS[2])
  const series = useFetch(
    `series:${deviceId}:${window.hours}`,
    () => api.series(deviceId, window.hours, window.bucketMinutes),
    { refreshMs: REFRESH_MS },
  )

  return (
    <>
      <div className="panel-header">
        <h3>Load</h3>
        <nav className="tabs" aria-label="Time window">
          {WINDOWS.map((option) => (
            <button
              key={option.label}
              aria-pressed={option.label === window.label}
              onClick={() => setWindow(option)}
            >
              {option.label}
            </button>
          ))}
        </nav>
      </div>
      {series.status === 'loading' && <p className="muted chart-placeholder">Loading…</p>}
      {series.status === 'error' && <p className="error">{series.error.message}</p>}
      {series.status === 'ok' && series.data.points.length === 0 && (
        <p className="muted chart-placeholder">No readings in this window.</p>
      )}
      {series.status === 'ok' && series.data.points.length > 0 && (
        <LoadChart
          capacity={series.data.capacity_limit_kw}
          softLimit={series.data.device_type !== 'rack_pdu'}
          points={series.data.points.map((p) => ({
            time: parseUtc(p.timestamp),
            load: p.load_kw,
            peak: p.peak_kw,
          }))}
        />
      )}
    </>
  )
}

/** Round ticks from zero that clear `max`: steps of 1, 2, 2.5 or 5 × 10ⁿ. */
function niceTicks(max: number, count = 4): number[] {
  const raw = max / count
  const magnitude = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].find((m) => m * magnitude >= raw)! * magnitude
  return Array.from({ length: Math.ceil(max / step) + 1 }, (_, i) => i * step)
}

function LoadChart({ points, capacity, softLimit }: { points: Point[]; capacity: number; softLimit: boolean }) {
  const ticks = niceTicks(Math.max(capacity, ...points.map((p) => p.peak)) * 1.05)
  return (
    <div className="chart">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={points} margin={{ top: 16, right: 16, bottom: 0, left: 8 }}>
          <CartesianGrid vertical={false} stroke="var(--border)" />
          <XAxis
            dataKey="time"
            type="number"
            scale="time"
            domain={['dataMin', 'dataMax']}
            tickFormatter={(time: number) => timeOfDay.format(time)}
            stroke="var(--text-muted)"
            tick={{ fill: 'var(--text-muted)', fontSize: 12 }}
            tickLine={false}
            minTickGap={48}
          />
          <YAxis
            domain={[0, ticks[ticks.length - 1]]}
            ticks={ticks}
            tickFormatter={(kw: number) => kw.toLocaleString(undefined, { maximumFractionDigits: 0 })}
            stroke="var(--text-muted)"
            tick={{ fill: 'var(--text-muted)', fontSize: 12 }}
            tickLine={false}
            axisLine={false}
            width={56}
            unit=" kW"
          />
          {softLimit && (
            <ReferenceLine
              y={capacity * SOFT_LIMIT}
              stroke="var(--status-warning)"
              strokeWidth={1}
              strokeDasharray="6 4"
              label={{
                value: `80% · ${fmtKw(capacity * SOFT_LIMIT)}`,
                position: 'insideTopRight',
                fill: 'var(--text-secondary)',
                fontSize: 12,
              }}
            />
          )}
          <ReferenceLine
            y={capacity}
            stroke="var(--status-critical)"
            strokeWidth={1}
            label={{
              value: `Capacity ${fmtKw(capacity)}`,
              position: 'insideTopRight',
              fill: 'var(--text-secondary)',
              fontSize: 12,
            }}
          />
          <Tooltip
            content={({ active, payload }) => (
              <ChartTooltip
                point={active ? (payload?.[0]?.payload as Point | undefined) : undefined}
                capacity={capacity}
              />
            )}
            cursor={{ stroke: 'var(--text-muted)', strokeWidth: 1 }}
          />
          <Area
            dataKey="load"
            type="monotone"
            stroke="var(--series-1)"
            strokeWidth={2}
            fill="var(--series-1)"
            fillOpacity={0.1}
            isAnimationActive={false}
            dot={false}
            activeDot={{ r: 4, stroke: 'var(--surface-1)', strokeWidth: 2 }}
          />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  )
}

function ChartTooltip({ point, capacity }: { point: Point | undefined; capacity: number }) {
  if (!point) return null
  return (
    <div className="tooltip chart-tooltip">
      <div className="muted">{timeOfDay.format(point.time)}</div>
      <div>
        <span className="line-key" />
        <strong>{fmtKw(point.load)}</strong> mean · {fmtPct((point.load / capacity) * 100)} of capacity
      </div>
      <div className="muted">Peak {fmtKw(point.peak)}</div>
    </div>
  )
}
