import { expect, it } from 'vitest'
import { baseline, camera, route } from '../test/queueFixtures'
import { cameraStatus, queueOverlay, queueStatus, sameApproach } from './queueOverlay'

it('uses signal colors and grey for untrusted observations', () => {
  expect(queueStatus.clear.color).toBe('#15803d')
  expect(queueStatus.queued.color).toBe('#eab308')
  expect(queueStatus.congested.color).toBe('#dc2626')
  expect(queueStatus.offline.color).toBe('#64748b')
  expect(queueStatus.stale.color).toBe(queueStatus.offline.color)
})

it('colors by traffic level independently of clearance and only draws the winning delay', () => {
  const light = camera({ cameraId: 'L', state: 'clear', trafficLevel: 'light', penaltyMin: 0 })
  const moderate = camera({ cameraId: 'M', state: 'clear', trafficLevel: 'moderate', penaltyMin: 0 })
  const heavy = camera({ cameraId: 'H', state: 'clear', trafficLevel: 'heavy', penaltyMin: 2 })
  expect(cameraStatus(light)).toEqual({ color: '#15803d', label: '車流稀少' })
  expect(cameraStatus(moderate)).toEqual({ color: '#d97706', label: '車流普通' })
  expect(cameraStatus(heavy)).toEqual({ color: '#dc2626', label: '車流繁重' })
  expect(cameraStatus({ ...heavy, state: 'stale' })).toEqual(queueStatus.stale)
  const overlay = queueOverlay({ routes: [route({ queueCameras: [light, moderate, heavy] })] }, 0)
  expect(overlay.cameras).toEqual([light, moderate, heavy])
  expect(overlay.delayed).toEqual([heavy])
})

it('prefers selected-route evidence by ID and filters delayed paths, not markers', () => {
  const first = camera({ name: 'selected', state: 'clear' })
  const second = camera({ cameraId: 'B' })
  const invalid = camera({ cameraId: 'C', approachCoordinates: [[1, 2]] })
  const result = queueOverlay({
    routes: [route(), route({ queueCameras: [first, invalid] })],
    queueBaseline: baseline({ queueCameras: [camera(), second] }),
  }, 1)
  expect(result.cameras).toEqual([first, invalid, second])
  expect(result.delayed).toEqual([second])
  expect(result.baselineShape).toEqual(baseline().polyline)
})

it('shows the bypassed camera even below the reroute threshold', () => {
  const result = queueOverlay({ routes: [route()], queueBaseline: baseline({ rerouted: false }) }, 0)
  expect(result.baselineShape).toEqual([])
  expect(result.cameras).toEqual([camera()])
  expect(result.delayed).toEqual([camera()])
})

it('keeps both approaches from one camera but deduplicates identical edges across routes', () => {
  const a = camera({ approachEdgeId: 20, trafficLevel: 'moderate', penaltyMin: 0, penaltySeconds: 0.25 })
  const b = camera({ ...a, approachEdgeId: 40, approachCoordinates: [[2, 3], [4, 5]] })
  const result = queueOverlay({
    routes: [route({ queueCameras: [b] })],
    queueBaseline: baseline({ queueCameras: [a] }),
  }, 0)
  expect(result.cameras).toEqual([b])
  expect(result.delayed).toEqual([b, a])
  expect(sameApproach(a, { ...a, approachEdgeId: 21 })).toBe(false)
  const shared = queueOverlay({
    routes: [route({ queueCameras: [a] })], queueBaseline: baseline({ queueCameras: [a] }),
  }, 0)
  expect(shared.delayed).toEqual([a])
})

it('falls back to baseline endpoints for a short polyline and accepts old responses', () => {
  const comparison = baseline({ queueCameras: undefined, polyline: [[1, 2]] })
  const overlay = queueOverlay({ routes: [route()], queueBaseline: comparison }, 0)
  expect(overlay.baselineShape).toEqual(comparison.coordinates)
  expect(overlay.cameras).toEqual([])
  for (const value of [null, { routes: [route()] }, { routes: [] }]) {
    expect(queueOverlay(value, 0)).toMatchObject({ cameras: [], delayed: [], baselineShape: [] })
  }
})

it('compares directed road shapes rather than just nearby camera locations', () => {
  expect(sameApproach(camera(), camera({ cameraId: 'B' }))).toBe(true)
  expect(sameApproach(camera(), camera({ approachCoordinates: [[1, 2], [3, 4]] }))).toBe(false)
  expect(sameApproach(camera({ approachCoordinates: [] }), camera({ approachCoordinates: [] }))).toBe(false)
})
