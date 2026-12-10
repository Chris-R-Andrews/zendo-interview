import type { GroupChange } from './api'
import { fmtDeltaKw, fmtKw, fmtPct, fmtShareOfRise } from './format'

const MAX_GROUPS = 5

/** A breakdown by tenant or downstream group: each group's change from
 * baseline after a rise, or its share of the current load without one. The
 * largest few groups are listed, plus any with racks above their normal range;
 * the rest are summed into one row. */
export function Breakdown({ title, groups, rose }: { title: string; groups: GroupChange[]; rose: boolean }) {
  const listed = groups.filter((group, rank) => rank < MAX_GROUPS || group.abnormal_rack_count > 0)
  const rest = groups.filter((group) => !listed.includes(group))
  const barSize = (group: GroupChange) => (rose ? Math.abs(group.change_kw) : group.current_kw)
  const largestBar = Math.max(...groups.map(barSize), 0.001)
  return (
    <div className="panel">
      <div className="panel-header">
        <h3>{title}</h3>
        <span className="muted">{rose ? 'Change from baseline' : 'Share of current load'}</span>
      </div>
      <table className="contribution">
        <tbody>
          {listed.map((group) => (
            <GroupRow key={group.key} group={group} rose={rose} barWidthPct={(barSize(group) / largestBar) * 100} />
          ))}
          {rest.length > 0 && <RestRow groups={rest} rose={rose} />}
        </tbody>
      </table>
    </div>
  )
}

function GroupRow({ group, rose, barWidthPct }: { group: GroupChange; rose: boolean; barWidthPct: number }) {
  const barClasses = ['bar']
  if (rose && group.change_kw < 0) barClasses.push('negative')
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
      <td className="num">{rose ? fmtDeltaKw(group.change_kw) : fmtKw(group.current_kw)}</td>
      <td className="num muted">{rose ? fmtShareOfRise(group.share_pct, group.change_kw) : fmtPct(group.load_share_pct)}</td>
    </tr>
  )
}

function RestRow({ groups, rose }: { groups: GroupChange[]; rose: boolean }) {
  let totalKw = 0
  let totalLoadSharePct = 0
  for (const group of groups) {
    totalKw += rose ? group.change_kw : group.current_kw
    totalLoadSharePct += group.load_share_pct
  }
  return (
    <tr className="rest">
      <th scope="row" className="muted">
        {groups.length} more
      </th>
      <td />
      <td className="num muted">{rose ? fmtDeltaKw(totalKw) : fmtKw(totalKw)}</td>
      <td className="num muted">{rose ? '' : fmtPct(totalLoadSharePct)}</td>
    </tr>
  )
}
