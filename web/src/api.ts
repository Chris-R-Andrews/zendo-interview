// Types mirror api/schemas.py.

export interface Suite {
  id: number
  datacenter_id: number
  name: string
  sla_capacity_kw: number | null
}

export interface RackSummary {
  rack_id: number
  name: string | null
  row: string | null
  position: number | null
  client_id: number | null
  client_name: string | null
  device_id: number | null
  capacity_limit_kw: number | null
  latest_load_kw: number | null
  utilization_pct: number | null
  rated_amps: number | null
  voltage: number | null
  phases: number | null
  avg_load_kw_24h: number | null
  avg_utilization_pct_24h: number | null
}

export interface FloorSpace {
  space_id: number
  row: string
  position: number
  x: number | null
  y: number | null
  rotation: number | null
  size: string
  device_id: number
  rack_id: number | null
  rack_name: string | null
  client_name: string | null
}

export interface Busway {
  device_id: number
  row: string
  space_ids: number[]
}

export interface FloorDevice {
  device_id: number
  parent_id: number | null
  name: string
  device_type: string
  capacity_limit_kw: number
  x: number
  y: number
  rotation: number | null
}

/** A suite's floor, in its own frame: (origin_x, origin_y) places it in the building. */
export interface SuiteFloor {
  suite_id: number
  name: string
  origin_x: number
  origin_y: number
  perimeter: [number, number][] | null
  spaces: FloorSpace[]
  busways: Busway[]
  devices: FloorDevice[]
}

export interface DatacenterFloor {
  datacenter_id: number
  perimeter: [number, number][] | null
  suites: SuiteFloor[]
}

export interface PowerNode {
  device_id: number
  parent_id: number | null
  name: string
  device_type: 'msb' | 'ups' | 'pdu'
  suite_id: number | null
  capacity_limit_kw: number
  load_kw: number | null
  utilization_pct: number | null
  over_limit: boolean
}

export interface DeviceLive {
  device_id: number
  capacity_limit_kw: number
  load_kw: number | null
  utilization_pct: number | null
  as_of: string | null
  reporting_devices: number
}

export interface SeriesPoint {
  timestamp: string
  load_kw: number
  peak_kw: number
}

export interface DeviceSeries {
  device_id: number
  name: string
  device_type: string
  capacity_limit_kw: number
  bucket_minutes: number
  points: SeriesPoint[]
}

async function get<T>(path: string): Promise<T> {
  const response = await fetch(path)
  if (!response.ok) throw new Error(`${response.status} ${response.statusText}: ${path}`)
  return response.json()
}

export const api = {
  suites: (datacenterId: number) => get<Suite[]>(`/api/datacenters/${datacenterId}/suites`),
  floor: (datacenterId: number) => get<DatacenterFloor>(`/api/datacenters/${datacenterId}/floor`),
  rack: (rackId: number) => get<RackSummary>(`/api/racks/${rackId}`),
  series: (deviceId: number, hours: number, bucketMinutes: number) =>
    get<DeviceSeries>(`/api/devices/${deviceId}/series?hours=${hours}&bucket_minutes=${bucketMinutes}`),
  live: (deviceId: number) => get<DeviceLive>(`/api/devices/${deviceId}/live`),
  powerTree: (datacenterId: number) =>
    get<PowerNode[]>(`/api/datacenters/${datacenterId}/power-tree`),
}
