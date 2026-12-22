import { expect, it } from 'vitest'
import { baseline, camera, route } from '../test/queueFixtures'
import { cameraHeadline, cameraStatus, queueOverlay, queueStatus, sameApproach } from './queueOverlay'

it('uses signal colors and grey for untrusted observations', () => {
  expect(queueStatus.clear.color).toBe('#1b7248')
  expect(queueStatus.queued.color).toBe('#ffc22e')
  expect(queueStatus.congested.color).toBe('#d0342b')
  expect(queueStatus.offline.color).toBe('#64748b')
  expect(queueStatus.stale.color).toBe(queueStatus.offline.color)
})

it('colors by traffic level independently of clearance and only draws the winning delay', () => {
  const light = camera({ cameraId: 'L', state: 'clear', trafficLevel: 'light', penaltyMin: 0 })
  const moderate = camera({ cameraId: 'M', state: 'clear', trafficLevel: 'moderate', penaltyMin: 0 })
  const heavy = camera({ cameraId: 'H', state: 'clear', trafficLevel: 'heavy', penaltyMin: 2 })
  expect(cameraStatus(light)).toEqual({ color: '#1b7248', label: '車流稀少', tone: 'ok' })
  expect(cameraStatus(moderate)).toEqual({ color: '#ffc22e', label: '車流普通', tone: 'warn' })
  expect(cameraStatus(heavy)).toEqual({ color: '#d0342b', label: '車流繁重', tone: 'bad' })
  expect(cameraStatus({ ...heavy, state: 'stale' })).toEqual(queueStatus.stale)
  const overlay = queueOverlay({ routes: [route({ queueCameras: [light, moderate, heavy] })] }, 0)
  expect(overlay.cameras).toEqual([light, moderate, heavy])
  expect(overlay.delayed).toEqual([heavy])
})

it('headlines an uncleared queue over the traffic volume, but not a cleared one', () => {
  expect(cameraHeadline(camera({ trafficLevel: 'heavy' }))).toBe('連續回堵')
  expect(cameraHeadline(camera({ state: 'queued', trafficLevel: 'heavy' }))).toBe('一個週期未消散')
  expect(cameraHeadline(camera({ state: 'clear', trafficLevel: 'heavy' }))).toBe('車流繁重')
  expect(cameraHeadline(camera({ state: 'clear' }))).toBe('通行正常')
})

it('points at the listed alternative that is the original route instead of repeating it', () => {
  const routes = [route(), route({ edges: [11, 12] })]
  const listed = queueOverlay({ routes, queueBaseline: baseline() }, 0)
  expect(listed).toMatchObject({ originalIndex: 1, baselineShape: [] })
  const unlisted = queueOverlay({ routes: [route()], queueBaseline: baseline() }, 0)
  expect(unlisted).toMatchObject({ originalIndex: -1, baselineShape: baseline().polyline })
  const kept = queueOverlay({ routes, queueBaseline: baseline({ rerouted: false }) }, 0)
  expect(kept).toMatchObject({ originalIndex: -1, baselineShape: [] })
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
