import { beforeEach, expect, it } from 'vitest'
import { useAppStore, type AppState } from './index'
import { route } from '../test/queueFixtures'

const result = { routes: [route(), route()] }
const state = useAppStore.getState

beforeEach(() => {
  state().setCurrentRoute(result, { anchorMarkers: true })
  state().setSelectedQueueCameraId('A')
})

const changes: [string, (s: AppState) => void][] = [
  ['clear', (s) => s.setCurrentRoute(null)],
  ['new route', (s) => s.setCurrentRoute(result)],
  ['start request', (s) => s.beginRouteRequest()],
  ['chat', (s) => s.setCurrentRoute(result, { anchorMarkers: true })],
  ['switch alternative', (s) => s.setSelectedRouteIndex(1)],
  ['origin', (s) => s.setOriginMarker([25, 121])],
  ['destination', (s) => s.setDestMarker([25, 122])],
  ['origin edit', (s) => s.setOriginText('北門')],
  ['destination edit', (s) => s.setDestText('東門')],
]

it.each(changes)('clears the camera in the same update: %s', (_, change) => {
  const selections: (string | null)[] = []
  const unsubscribe = useAppStore.subscribe((s) => selections.push(s.selectedQueueCameraId))
  change(state())
  unsubscribe()
  expect(selections).toEqual([null])
  expect(state().selectedQueueCameraId).toBeNull()
})

it.each(['origin', 'dest'])('keeps the selection for identical %s text', (which) => {
  if (which === 'origin') state().setOriginText(state().originText)
  else state().setDestText(state().destText)
  expect(state().currentRoute).toBe(result)
  expect(state().selectedQueueCameraId).toBe('A')
})

it('keeps the newly pinned point when invalidating the route', () => {
  state().setDestMarker([25, 122])
  expect(state().currentRoute).toBeNull()
  expect(state().destMarker).toEqual([25, 122])
  expect(state().originMarker).toEqual(result.routes[0].coordinates[0])
})

it('anchors chat markers at the clipped street positions, not the full edge nodes', () => {
  const item = route({ polyline: [[25.033, 121.531], [25.04, 121.532], [25.047, 121.534]] })
  state().setCurrentRoute({ routes: [item] }, { anchorMarkers: true })
  expect(state().originMarker).toEqual([25.033, 121.531])
  expect(state().destMarker).toEqual([25.047, 121.534])
  state().setCurrentRoute(result)
  expect(state().destMarker).toEqual([25.047, 121.534])
})
