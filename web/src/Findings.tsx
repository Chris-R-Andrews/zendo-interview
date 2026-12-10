import type { Finding } from './api'

/** The key results, worked out by the API, shown in a row of boxes. */
export function Findings({ findings }: { findings: Finding[] }) {
  return (
    <dl className="findings">
      {findings.map((finding) => (
        <div key={finding.label} className={finding.alert ? 'alert' : undefined}>
          <dt>{finding.label}</dt>
          <dd>{finding.value}</dd>
          <dd className="muted">{finding.detail}</dd>
        </div>
      ))}
    </dl>
  )
}
