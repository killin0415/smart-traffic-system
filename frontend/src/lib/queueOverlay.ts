import type { QueueCamera, RouteResponse } from '../types/api'
import { routeShape } from './routeShape'

/** Each tone has its own marker shape, so color is never the only cue. */
export type Tone = 'ok' | 'warn' | 'bad' | 'unknown'

interface Status {
  color: string
  label: string
  tone: Tone
}

export const queueStatus = {
  clear: { color: '#1b7248', label: '通行正常', tone: 'ok' },
  queued: { color: '#ffc22e', label: '一個週期未消散', tone: 'warn' },
  congested: { color: '#d0342b', label: '連續回堵', tone: 'bad' },
  offline: { color: '#64748b', label: '影像中斷', tone: 'unknown' },
  stale: { color: '#64748b', label: '資料過期', tone: 'unknown' },
} satisfies Record<QueueCamera['state'], Status>

const trafficStatus = {
  light: { color: '#1b7248', label: '車流稀少', tone: 'ok' },
  moderate: { color: '#ffc22e', label: '車流普通', tone: 'warn' },
  heavy: { color: '#d0342b', label: '車流繁重', tone: 'bad' },
} satisfies Record<NonNullable<QueueCamera['trafficLevel']>, Status>

export function isActive(camera: QueueCamera) {
  return camera.state !== 'offline' && camera.state !== 'stale'
}

export function cameraStatus(camera: QueueCamera): Status {
  if (isActive(camera) && camera.trafficLevel) return trafficStatus[camera.trafficLevel]
  return queueStatus[camera.state]
}

/** An uncleared queue says more than the traffic volume; a cleared one does not. */
export function cameraHeadline(camera: QueueCamera) {
  return camera.state === 'clear' ? cameraStatus(camera).label : queueStatus[camera.state].label
}

export function cameraSeconds(camera: QueueCamera) {
  return camera.penaltySeconds ?? camera.penaltyMin * 60
}

function addsDelay(camera: QueueCamera) {
  if (!isActive(camera)) return false
  return camera.trafficLevel ? cameraSeconds(camera) > 0 : camera.state === 'congested'
}

/** Both the map and the panel use the same evidence from the last route query.
 * A comparison below the one-second threshold still explains a bypassed road.
 */
export function queueOverlay(response: RouteResponse | null, index: number) {
  const routes = response?.routes ?? []
  const route = routes[Math.min(Math.max(index, 0), routes.length - 1)] ?? null
  const baseline = route ? response?.queueBaseline : null
  const byId = new Map<string, QueueCamera>()
  const delayed: QueueCamera[] = []
  for (const camera of [...(route?.queueCameras ?? []), ...(baseline?.queueCameras ?? [])]) {
    // One marker per camera, but it can win on a different inbound edge of
    // the baseline even when it loses on the selected route.
    const prior = byId.get(camera.cameraId)
    if (prior && sameApproach(prior, camera)) continue
    if (!prior) byId.set(camera.cameraId, camera)
    if (addsDelay(camera) && camera.approachCoordinates.length >= 2 &&
      !delayed.some((c) => sameApproach(c, camera))) {
      delayed.push(camera)
    }
  }
  const cameras = [...byId.values()]
  const original = baseline?.rerouted ? baseline : null
  // The avoided route is often one of the listed alternatives: mark that line
  // as the original instead of drawing the same road twice.
  const originalIndex = original
    ? routes.findIndex((r) => r.edges.length === original.edges.length &&
        r.edges.every((edge, i) => edge === original.edges[i]))
    : -1
  return {
    route, cameras, delayed, originalIndex,
    baselineShape: routeShape(originalIndex < 0 ? original : null),
  }
}

export function sameApproach(a: QueueCamera, b: QueueCamera) {
  if (a.approachEdgeId != null && b.approachEdgeId != null) {
    return a.approachEdgeId === b.approachEdgeId
  }
  const left = a.approachCoordinates
  const right = b.approachCoordinates
  return left.length >= 2 && left.length === right.length &&
    left.every(([lat, lng], i) => lat === right[i][0] && lng === right[i][1])
}
