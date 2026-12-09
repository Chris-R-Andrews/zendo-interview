import type { FloorDevice } from './api'
import { fmtKw } from './format'

const TYPE_LABELS: Record<string, string> = { msb: 'Main switchboard', ups: 'UPS', pdu: 'PDU' }

export function DeviceDetails({ device }: { device: Pick<FloorDevice, 'device_type' | 'capacity_limit_kw'> }) {
  return (
    <dl>
      <dt>Type</dt>
      <dd>{TYPE_LABELS[device.device_type] ?? device.device_type}</dd>
      <dt>Capacity</dt>
      <dd>{fmtKw(device.capacity_limit_kw)}</dd>
    </dl>
  )
}
