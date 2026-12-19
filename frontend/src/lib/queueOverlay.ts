import type { QueueCamera, RouteResponse } from '../types/api'
import { routeShape } from './routeShape'

export const queueStatus = {
  clear: { color: '#15803d', label: '通行正常' },
  queued: { color: '#eab308', label: '一個週期未消散' },
  congested: { color: '#dc2626', label: '連續回堵' },
  offline: { color: '#64748b', label: '影像中斷' },
  stale: { color: '#64748b', label: '資料過期' },
} satisfies Record<QueueCamera['state'], { color: string; label: string }>

const trafficStatus = {
  light: { color: '#15803d', label: '車流稀少' },
  moderate: { color: '#d97706', label: '車流普通' },
  heavy: { color: '#dc2626', label: '車流繁重' },
} satisfies Record<NonNullable<QueueCamera['trafficLevel']>, { color: string; label: string }>

export function isActive(camera: QueueCamera) {
  return camera.state !== 'offline' && camera.state !== 'stale'
}

export function cameraStatus(camera: QueueCamera) {
  if (isActive(camera) && camera.trafficLevel) return trafficStatus[camera.trafficLevel]
  return queueStatus[camera.state]
}

export function addsDelay(camera: QueueCamera) {
  if (!isActive(camera)) return false
  return camera.trafficLevel ? camera.penaltyMin > 0 : camera.state === 'congested'
}

export function formatSeconds(seconds: number) {
  return seconds > 0 && seconds < 0.5 ? '不到 1 秒' : `${Math.round(seconds)} 秒`
}

/** Both the map and the panel use the same evidence from the last route query.
 * A comparison below the one-second threshold still explains a bypassed road.
 */
export function queueOverlay(response: RouteResponse | null, index: number) {
  const routes = response?.routes ?? []
  const route = routes[Math.min(Math.max(index, 0), routes.length - 1)] ?? null
  const baseline = route ? response?.queueBaseline : null
  const byId = new Map<string, QueueCamera>()
  for (const camera of [...(route?.queueCameras ?? []), ...(baseline?.queueCameras ?? [])]) {
    if (!byId.has(camera.cameraId)) byId.set(camera.cameraId, camera)
  }
  const cameras = [...byId.values()]
  const delayed = cameras.filter(
    (cam) => addsDelay(cam) && cam.approachCoordinates.length >= 2,
  )
  return {
    route, cameras, delayed,
    baselineShape: routeShape(baseline?.rerouted ? baseline : null),
  }
}

export function sameApproach(a: QueueCamera, b: QueueCamera) {
  const left = a.approachCoordinates
  const right = b.approachCoordinates
  return left.length >= 2 && left.length === right.length &&
    left.every(([lat, lng], i) => lat === right[i][0] && lng === right[i][1])
}
