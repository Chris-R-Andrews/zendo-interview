import {
  Area,
  CartesianGrid,
  ComposedChart,
  ReferenceArea,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { api, type RootCauseAnalysis, type SeriesPoint } from './api'
import { fmtKw, fmtPct, fmtUtcTime, parseUtc } from './format'
import { useFetch } from './useFetch'

const HOURS = 24 // fetched: the readings kept; the chart shows the analysis window
const BUCKET_MINUTES = 2
const REFRESH_MS = 60_000
const SOFT_LIMIT = 0.8
const HOUR_MS = 3_600_000
const FOLLOW_ON_FRACTION = 0.1 // of the lookback, shown after a past analysis time

interface Point {
  time: number
  load: number
  peak: number
}

interface Props {
  analysis: RootCauseAnalysis
  /** Re-run the analysis at a clicked time. */
  onSelectTime: (time: Date) => void
}

/** The device's load over the analysis window, with the analysis drawn on it: the
 * baseline and current periods shaded, each load step marked, and the analysis
 * time. Clicking the chart analyses that moment instead. */
export function AnalysisChart({ analysis, onSelectTime }: Props) {
  const series = useFetch(
    `rca-series:${analysis.device_id}`,
    () => api.series(analysis.device_id, HOURS, BUCKET_MINUTES),
    { refreshMs: REFRESH_MS },
  )
  if (series.status === 'loading') return <p className="muted chart-placeholder">Loading…</p>
  if (series.status === 'error') return <p className="error">{series.error.message}</p>

  const points = pointsInWindow(series.data.points, chartWindow(analysis))
  if (points.length === 0) return <p className="muted chart-placeholder">No readings in this window.</p>

  const analysedAt = toMs(analysis.analysed_at)
  const capacity = analysis.capacity_limit_kw
  const top = Math.max(capacity, ...points.map((point) => point.peak)) * 1.08
  const selectClickedTime = (state: { activeTooltipIndex?: number | string | null } | null) => {
    const clicked = points[Number(state?.activeTooltipIndex)]
    if (clicked) onSelectTime(new Date(clicked.time))
  }

  return (
    <div className="chart analysis-chart">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart
          data={points}
          margin={{ top: 20, right: 16, bottom: 0, left: 8 }}
          onClick={selectClickedTime}
          style={{ cursor: 'crosshair' }}
        >
          <CartesianGrid vertical={false} stroke="var(--border)" />
          <XAxis
            dataKey="time"
            type="number"
            scale="time"
            domain={['dataMin', 'dataMax']}
            tickFormatter={(time: number) => fmtUtcTime(time)}
            stroke="var(--text-muted)"
            tick={{ fill: 'var(--text-muted)', fontSize: 12 }}
            tickLine={false}
            minTickGap={48}
          />
          <YAxis
            domain={[0, top]}
            tickFormatter={(kw: number) => kw.toLocaleString(undefined, { maximumFractionDigits: 0 })}
            stroke="var(--text-muted)"
            tick={{ fill: 'var(--text-muted)', fontSize: 12 }}
            tickLine={false}
            axisLine={false}
            width={64}
            unit=" kW"
          />
          <ReferenceArea
            x1={toMs(analysis.baseline_start)}
            x2={toMs(analysis.baseline_end)}
            fill="var(--text-muted)"
            fillOpacity={0.12}
          />
          <ReferenceArea
            x1={toMs(analysis.current_start)}
            x2={analysedAt}
            fill="var(--accent)"
            fillOpacity={0.18}
          />
          <ReferenceLine
            y={capacity * SOFT_LIMIT}
            stroke="var(--status-warning)"
            strokeDasharray="6 4"
            label={{ value: `80% · ${fmtKw(capacity * SOFT_LIMIT)}`, position: 'insideBottomLeft', fill: 'var(--text-secondary)', fontSize: 11 }}
          />
          <ReferenceLine
            y={capacity}
            stroke="var(--status-critical)"
            label={{ value: `Capacity ${fmtKw(capacity)}`, position: 'insideTopLeft', fill: 'var(--text-secondary)', fontSize: 11 }}
          />
          {analysis.steps.map((step, index) => (
            <ReferenceLine
              key={step.onset}
              x={toMs(step.onset)}
              stroke="var(--status-critical)"
              strokeDasharray="3 3"
              label={{
                value: stepLabel(step.onset, index, analysis.steps.length),
                position: 'insideTopRight',
                fill: 'var(--status-critical)',
                fontSize: 11,
              }}
            />
          ))}
          <ReferenceLine x={analysedAt} stroke="var(--accent)" strokeWidth={1.5} />
          <Tooltip
            content={({ active, payload }) => {
              const point = active ? (payload?.[0]?.payload as Point | undefined) : undefined
              return point ? <PointTooltip point={point} capacity={capacity} /> : null
            }}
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
          />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  )
}

const toMs = (timestamp: string) => parseUtc(timestamp).getTime()

/** The lookback before the analysis time, and for a past time a little of what
 * followed, so the incident fills the chart. */
function chartWindow(analysis: RootCauseAnalysis) {
  const analysedAt = toMs(analysis.analysed_at)
  const lookbackMs = analysis.lookback_hours * HOUR_MS
  const followOnMs = FOLLOW_ON_FRACTION * lookbackMs
  return {
    from: Math.min(analysedAt - lookbackMs, toMs(analysis.baseline_start) - followOnMs),
    to: analysedAt + followOnMs,
  }
}

function pointsInWindow(series: SeriesPoint[], window: { from: number; to: number }): Point[] {
  const points: Point[] = []
  for (const seriesPoint of series) {
    const time = toMs(seriesPoint.timestamp)
    if (time >= window.from && time <= window.to) {
      points.push({ time, load: seriesPoint.load_kw, peak: seriesPoint.peak_kw })
    }
  }
  return points
}

function stepLabel(onset: string, index: number, stepCount: number) {
  const time = fmtUtcTime(toMs(onset))
  return stepCount > 1 ? `Step ${index + 1} · ${time}` : `Change point · ${time}`
}

function PointTooltip({ point, capacity }: { point: Point; capacity: number }) {
  return (
    <div className="tooltip chart-tooltip">
      <div className="muted">{fmtUtcTime(point.time)} UTC · click to analyse this time</div>
      <div>
        <span className="line-key" />
        <strong>{fmtKw(point.load)}</strong> mean · {fmtPct((point.load / capacity) * 100)} of capacity
      </div>
    </div>
  )
}
