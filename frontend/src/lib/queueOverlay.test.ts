import { expect, it } from 'vitest'
import { baseline, camera, route } from '../test/queueFixtures'
import { queueOverlay, queueStatus, sameApproach } from './queueOverlay'

it('uses signal colors and grey for untrusted observations', () => {
  expect(queueStatus.clear.color).toBe('#15803d')
  expect(queueStatus.queued.color).toBe('#eab308')
  expect(queueStatus.congested.color).toBe('#dc2626')
  expect(queueStatus.offline.color).toBe('#64748b')
  expect(queueStatus.stale.color).toBe(queueStatus.offline.color)
})

it('prefers selected-route evidence by ID and filters red paths, not markers', () => {
  const first = camera({ name: 'selected', state: 'clear' })
  const second = camera({ cameraId: 'B' })
  const invalid = camera({ cameraId: 'C', approachCoordinates: [[1, 2]] })
  const result = queueOverlay({
    routes: [route(), route({ queueCameras: [first, invalid] })],
    queueBaseline: baseline({ queueCameras: [camera(), second] }),
  }, 1)
  expect(result.cameras).toEqual([first, invalid, second])
  expect(result.congested).toEqual([second])
  expect(result.baselineShape).toEqual(baseline().polyline)
})

it('shows the bypassed camera even below the reroute threshold', () => {
  const result = queueOverlay({ routes: [route()], queueBaseline: baseline({ rerouted: false }) }, 0)
  expect(result.baselineShape).toEqual([])
  expect(result.cameras).toEqual([camera()])
  expect(result.congested).toEqual([camera()])
})

it('falls back to baseline endpoints for a short polyline and accepts old responses', () => {
  const comparison = baseline({ queueCameras: undefined, polyline: [[1, 2]] })
  const overlay = queueOverlay({ routes: [route()], queueBaseline: comparison }, 0)
  expect(overlay.baselineShape).toEqual(comparison.coordinates)
  expect(overlay.cameras).toEqual([])
  for (const value of [null, { routes: [route()] }, { routes: [] }]) {
    expect(queueOverlay(value, 0)).toMatchObject({ cameras: [], congested: [], baselineShape: [] })
  }
})

it('compares directed road shapes rather than just nearby camera locations', () => {
  expect(sameApproach(camera(), camera({ cameraId: 'B' }))).toBe(true)
  expect(sameApproach(camera(), camera({ approachCoordinates: [[1, 2], [3, 4]] }))).toBe(false)
  expect(sameApproach(camera({ approachCoordinates: [] }), camera({ approachCoordinates: [] }))).toBe(false)
})
