import { useEffect, useRef } from 'react'
import type { RackChange, RootCauseAnalysis } from './api'
import { hasRise, pickedRacks, shownRacks } from './analysisRacks'
import { fmtDeltaKw, fmtKw, fmtShareOfRise } from './format'

/** The rack highlighted in both the table and the map: the one under the mouse,
 * or else the one clicked. */
export interface RackFocus {
  focusedRackId: number | null
  pinnedRackId: number | null
  hover: (rackId: number | null) => void
  togglePin: (rackId: number) => void
}

export function RackTable({
  analysis,
  showAll,
  onShowAll,
  focus,
}: {
  analysis: RootCauseAnalysis
  showAll: boolean
  onShowAll: (showAll: boolean) => void
  focus: RackFocus
}) {
  const showShare = hasRise(analysis)
  const labels = tableLabels(analysis)
  const shown = shownRacks(analysis, showAll)
  const spansPdus = analysis.device_type === 'msb' || analysis.device_type === 'ups'
  const singleSuite = onlySuite(analysis.racks)
  const canToggle = showAll || analysis.racks.length > shown.length
  return (
    <div className="panel">
      <div className="panel-header">
        <h3>{labels.title}</h3>
        <span className="muted">
          {tableCaption(analysis, labels, shown.length, showAll)}
          {canToggle && (
            <button className="link-button" onClick={() => onShowAll(!showAll)}>
              {showAll ? 'Show fewer' : `Show all ${analysis.racks.length}`}
            </button>
          )}
        </span>
      </div>
      <div className="table-scroll">
        <table className="rack-table">
          <thead>
            <tr>
              <th>Rack</th>
              <th>Tenant</th>
              <th>{singleSuite ? `${singleSuite} row` : 'Location'}</th>
              {spansPdus && <th>PDU</th>}
              <th className="num">Baseline → current</th>
              <th className="num">Change</th>
              {showShare && <th className="num">Share</th>}
              <th className="num" title="Current load against the rack PDU's rating">
                Of rating
              </th>
            </tr>
          </thead>
          <tbody>
            {shown.map((rack) => (
              <RackRow
                key={rack.rack_id}
                rack={rack}
                showShare={showShare}
                showSuite={singleSuite === null}
                showPdu={spansPdus}
                focus={focus}
              />
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted chart-legend">
        {showShare && (
          <>
            <span className="legend-swatch marker" /> Above normal range ·{' '}
          </>
        )}
        Hover or select a rack to find it on the floor
      </p>
    </div>
  )
}

interface TableLabels {
  title: string
  sortedBy: string
  pickedReason: string
  nonePicked: string
}

/** The table's wording: after a rise it lists the racks that changed most,
 * otherwise the racks with the most load. */
function tableLabels(analysis: RootCauseAnalysis): TableLabels {
  if (hasRise(analysis)) {
    return {
      title: 'Contributing racks',
      sortedBy: 'change',
      pickedReason: 'above their normal range',
      nonePicked: '; none above their normal range',
    }
  }
  return {
    title: 'Racks by current load',
    sortedBy: 'load',
    pickedReason: `above ${analysis.hot_rack_pct}% of their rating`,
    nonePicked: '',
  }
}

function tableCaption(analysis: RootCauseAnalysis, labels: TableLabels, shownCount: number, showAll: boolean) {
  const total = analysis.racks.length
  if (showAll) return `All ${total} racks, largest ${labels.sortedBy} first`

  const picked = pickedRacks(analysis).length
  if (picked > 0) {
    const truncated = picked > shownCount ? `; largest ${shownCount} shown` : ''
    return `${picked} of ${total} racks ${labels.pickedReason}${truncated}`
  }
  return `Largest ${shownCount} ${labels.sortedBy}s of ${total} racks${labels.nonePicked}`
}

/** The hall name if all racks are in the same hall, otherwise null. */
function onlySuite(racks: RackChange[]): string | null {
  const suites = new Set(racks.map((rack) => rack.suite_name))
  return suites.size === 1 ? [...suites][0] : null
}

function RackRow({
  rack,
  showShare,
  showSuite,
  showPdu,
  focus,
}: {
  rack: RackChange
  showShare: boolean
  showSuite: boolean
  showPdu: boolean
  focus: RackFocus
}) {
  const row = useRef<HTMLTableRowElement>(null)
  const pinned = rack.rack_id === focus.pinnedRackId
  useEffect(() => {
    if (pinned) row.current?.scrollIntoView({ block: 'nearest' })
  }, [pinned])

  const classes = []
  if (rack.abnormal) classes.push('abnormal')
  if (rack.rack_id === focus.focusedRackId) classes.push('focused')
  const rangeNote = `${rack.abnormal ? 'Above' : 'Within'} its normal range (top ${fmtKw(rack.normal_max_kw)} before the change)`
  const location = `${showSuite ? `${rack.suite_name} ` : ''}${rack.row}-${rack.position}`

  return (
    <tr
      ref={row}
      className={classes.join(' ') || undefined}
      onMouseEnter={() => focus.hover(rack.rack_id)}
      onMouseLeave={() => focus.hover(null)}
      onClick={() => focus.togglePin(rack.rack_id)}
      title={rangeNote}
    >
      <td>{rack.rack_name ?? `Rack ${rack.rack_id}`}</td>
      <td>{rack.client_name ?? 'Unassigned'}</td>
      <td>{location}</td>
      {showPdu && <td>{rack.pdu_name ?? '—'}</td>}
      <td className="num">
        {rack.baseline_kw.toFixed(1)} → {fmtKw(rack.current_kw)}
      </td>
      <td className="num">{fmtDeltaKw(rack.change_kw)}</td>
      {showShare && <td className="num muted">{fmtShareOfRise(rack.share_pct, rack.change_kw)}</td>}
      <td
        className={`num${rack.current_pct_of_capacity > 100 ? ' over-rating' : ''}`}
        title={`Rating ${fmtKw(rack.capacity_kw)}`}
      >
        {rack.current_pct_of_capacity.toFixed(0)}%
      </td>
    </tr>
  )
}
