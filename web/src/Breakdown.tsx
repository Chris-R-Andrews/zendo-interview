import type { GroupChange } from './api'
import { fmtDeltaKw, fmtKw, fmtPct, fmtShareOfRise } from './format'

const MAX_GROUPS = 5

/** How a breakdown measures each group: by its change after a rise, or by
 * its share of the current load when nothing rose. */
interface Measure {
  title: string
  caption: string
  barKw: (group: GroupChange) => number
  value: (group: GroupChange) => string
  share: (group: GroupChange) => string
  restValue: (totalChangeKw: number, totalLoadKw: number) => string
  restShare: (totalLoadSharePct: number) => string
}

const CHANGE_SINCE_BASELINE: Measure = {
  title: 'Contribution',
  caption: 'Change from baseline',
  barKw: (group) => Math.abs(group.change_kw),
  value: (group) => fmtDeltaKw(group.change_kw),
  share: (group) => fmtShareOfRise(group.share_pct, group.change_kw),
  restValue: (totalChangeKw) => fmtDeltaKw(totalChangeKw),
  restShare: () => '',
}

const SHARE_OF_LOAD: Measure = {
  title: 'Load',
  caption: 'Share of current load',
  barKw: (group) => group.current_kw,
  value: (group) => fmtKw(group.current_kw),
  share: (group) => fmtPct(group.load_share_pct),
  restValue: (_totalChangeKw, totalLoadKw) => fmtKw(totalLoadKw),
  restShare: (totalLoadSharePct) => fmtPct(totalLoadSharePct),
}

/** A table of load by group, e.g. "Contribution by tenant". Shows the five
 * largest groups and any group with a flagged rack; the rest are added up in
 * one row. */
export function Breakdown({ groupedBy, groups, rose }: { groupedBy: string; groups: GroupChange[]; rose: boolean }) {
  const measure = rose ? CHANGE_SINCE_BASELINE : SHARE_OF_LOAD
  const listed = groups.filter((group, rank) => rank < MAX_GROUPS || group.abnormal_rack_count > 0)
  const rest = groups.filter((group) => !listed.includes(group))
  const largestBarKw = Math.max(...groups.map(measure.barKw), 0.001)
  return (
    <div className="panel">
      <div className="panel-header">
        <h3>
          {measure.title} by {groupedBy}
        </h3>
        <span className="muted">{measure.caption}</span>
      </div>
      <table className="contribution">
        <tbody>
          {listed.map((group) => (
            <GroupRow
              key={group.key}
              group={group}
              measure={measure}
              barWidthPct={(measure.barKw(group) / largestBarKw) * 100}
            />
          ))}
          {rest.length > 0 && <RestRow groups={rest} measure={measure} />}
        </tbody>
      </table>
    </div>
  )
}

function GroupRow({ group, measure, barWidthPct }: { group: GroupChange; measure: Measure; barWidthPct: number }) {
  const barClasses = ['bar']
  if (measure === CHANGE_SINCE_BASELINE && group.change_kw < 0) barClasses.push('negative')
  if (group.abnormal_rack_count > 0) barClasses.push('abnormal')
  return (
    <tr>
      <th scope="row">
        {group.key}
        <div className="muted">
          {group.rack_count} {group.rack_count === 1 ? 'rack' : 'racks'}
          {group.abnormal_rack_count > 0 && (
            <span className="abnormal-count"> · {group.abnormal_rack_count} above normal range</span>
          )}
        </div>
      </th>
      <td className="bar-cell">
        <div className={barClasses.join(' ')} style={{ width: `${barWidthPct}%` }} />
      </td>
      <td className="num">{measure.value(group)}</td>
      <td className="num muted">{measure.share(group)}</td>
    </tr>
  )
}

function RestRow({ groups, measure }: { groups: GroupChange[]; measure: Measure }) {
  let totalChangeKw = 0
  let totalLoadKw = 0
  let totalLoadSharePct = 0
  for (const group of groups) {
    totalChangeKw += group.change_kw
    totalLoadKw += group.current_kw
    totalLoadSharePct += group.load_share_pct
  }
  return (
    <tr className="rest">
      <th scope="row" className="muted">
        {groups.length} more
      </th>
      <td />
      <td className="num muted">{measure.restValue(totalChangeKw, totalLoadKw)}</td>
      <td className="num muted">{measure.restShare(totalLoadSharePct)}</td>
    </tr>
  )
}
