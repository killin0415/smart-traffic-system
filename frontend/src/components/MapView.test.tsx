import { act, fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import type { LatLngBounds } from 'leaflet'
import { beforeEach, expect, it, vi } from 'vitest'
import { useAppStore } from '../store'
import { baseline, camera, route } from '../test/queueFixtures'
import MapView from './MapView'
import RouteSummary from './RouteSummary'

const map = vi.hoisted(() => ({ fitBounds: vi.fn(), click: vi.fn() }))

type Handlers = { click?: (e: { originalEvent: MouseEvent }) => void }

vi.mock('react-leaflet', () => ({
  MapContainer: ({ children }: { children: ReactNode }) => (
    <div onClick={(e) => {
      if (!e.nativeEvent.cancelBubble) map.click({ latlng: { lat: 0, lng: 0 } })
    }}>{children}</div>
  ),
  TileLayer: () => null,
  Popup: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  useMap: () => map,
  useMapEvents: (events: Handlers) => { map.click = vi.fn(events.click) },
  Marker: ({ children, title, eventHandlers, bubblingMouseEvents, icon }: {
    children?: ReactNode; title?: string; eventHandlers?: Handlers; bubblingMouseEvents?: boolean
    icon: { options: { html: string } }
  }) => (
    <button title={title} data-icon={icon.options.html} data-bubbles={bubblingMouseEvents}
      onClick={(e) => eventHandlers?.click?.({ originalEvent: e.nativeEvent })}>
      {children ?? title}
    </button>
  ),
  Polyline: ({ pathOptions, positions, eventHandlers, bubblingMouseEvents }: {
    pathOptions: { color: string; dashArray?: string; weight: number }
    positions: number[][]; eventHandlers?: Handlers; bubblingMouseEvents?: boolean
  }) => (
    <button data-testid={pathOptions.dashArray ? 'original' : pathOptions.weight === 9 ? 'jam' : 'route'}
      data-color={pathOptions.color}
      data-width={pathOptions.weight} data-points={JSON.stringify(positions)} data-bubbles={bubblingMouseEvents}
      onClick={(e) => eventHandlers?.click?.({ originalEvent: e.nativeEvent })} />
  ),
}))

const state = useAppStore.getState

beforeEach(() => {
  map.fitBounds.mockClear()
  state().setCurrentRoute(null)
  state().setFocusedInput('origin')
})

it.each([true, false])('shows bypassed camera with rerouted=%s but no extra delay', (rerouted) => {
  const comparison = baseline({ rerouted, polyline: [[25.03, 121.57], [25.05, 121.58]] })
  state().setCurrentRoute({ routes: [route()], queueBaseline: comparison }, { anchorMarkers: true })
  render(<><MapView /><RouteSummary /></>)
  expect(!!screen.queryByTestId('original')).toBe(rerouted)
  expect(screen.queryByText(/含路口回堵/)).not.toBeInTheDocument()
  const marker = screen.getByTitle(/復興南路一段北向.*連續回堵/)
  expect(marker.dataset.icon).toContain('#dc2626')
  const segment = screen.getByTestId('jam')
  expect(Number(segment.dataset.width)).toBeGreaterThan(Number(screen.getByTestId('route').dataset.width))
  expect(JSON.parse(segment.dataset.points!)).toEqual(camera().approachCoordinates)
  for (const target of [marker, segment]) {
    expect(target).toHaveAttribute('data-bubbles', 'false')
    fireEvent.click(target)
    expect(state().selectedQueueCameraId).toBe('A')
    expect(state().originMarker).toEqual(route().coordinates[0])
    expect(map.click).not.toHaveBeenCalled()
    act(() => state().setSelectedQueueCameraId(null))
  }
  const bounds = map.fitBounds.mock.calls[0][0] as LatLngBounds
  expect(bounds.contains([camera().latitude, camera().longitude])).toBe(true)
  expect(bounds.contains([25.05, 121.58])).toBe(rerouted)
  expect(bounds.contains(route().coordinates[0])).toBe(true)
})

it('retains the bypassed moderate approach and updates its color when volume rises without a state change', () => {
  const moderate = camera({ state: 'clear', trafficLevel: 'moderate', penaltyMin: 0.5 })
  const queueBaseline = baseline({ rerouted: false, queueCameras: [moderate] })
  state().setCurrentRoute({ routes: [route()], queueBaseline })
  render(<MapView />)
  expect(screen.getByTitle(/車流普通/).dataset.icon).toContain('#d97706')
  expect(screen.getByTestId('jam').dataset.color).toBe('#d97706')
  expect(screen.queryByTestId('original')).toBeNull()
  fireEvent.click(screen.getByTestId('jam'))
  expect(state().selectedQueueCameraId).toBe('A')
  const heavy = camera({ state: 'clear', trafficLevel: 'heavy', penaltyMin: 2 })
  act(() => state().setCurrentRoute({ routes: [route({ queueCameras: [heavy] })] }))
  expect(screen.getByTitle(/車流繁重/).dataset.icon).toContain('#dc2626')
  expect(screen.getByTestId('jam').dataset.color).toBe('#dc2626')
})

it('draws the selected approach only once and preserves legacy layers', () => {
  const first = route({
    polyline: [[25, 121], [25.05, 121.1]], queueCameras: [camera()],
    speedCameras: [{ latitude: 25, longitude: 121, speedLimit: 50 }],
    parkingSuggestions: [{ id: 1, name: '停車場', latitude: 25, longitude: 121, availableCar: 8, distanceM: 40 }],
  })
  state().setCurrentRoute({ routes: [first], queueBaseline: baseline() }, { anchorMarkers: true })
  render(<MapView />)
  expect(screen.getAllByTitle(/復興南路/)).toHaveLength(1)
  expect(screen.getAllByTestId('jam')).toHaveLength(1)
  expect(JSON.parse(screen.getByTestId('route').dataset.points!)).toEqual(first.polyline)
  for (const text of ['起點', '終點', '測速照相', '停車場']) expect(screen.getByText(text)).toBeInTheDocument()
  act(() => state().setCurrentRoute(null))
  expect(screen.queryAllByRole('button')).toHaveLength(0)
})

it('draws a bypassed charge even if the selected approach has another winner for the same camera', () => {
  const a = camera({ state: 'queued', trafficLevel: 'moderate', approachEdgeId: 40, penaltyMin: 0 })
  const b = camera({ cameraId: 'B', name: 'B', trafficLevel: 'heavy', approachEdgeId: 40, penaltyMin: 2 })
  const original = camera({ ...a, approachEdgeId: 20, approachCoordinates: [[1, 2], [3, 4]], penaltyMin: 0.5 })
  state().setCurrentRoute({
    routes: [route({ queueCameras: [a, b] })],
    queueBaseline: baseline({ queueCameras: [original] }),
  })
  render(<MapView />)
  expect(screen.getAllByTitle(/復興南路/)).toHaveLength(1)
  const paths = screen.getAllByTestId('jam')
  expect(paths.map((p) => p.dataset.color)).toEqual(['#dc2626', '#d97706'])
  fireEvent.click(paths[1])
  expect(state().selectedQueueCameraId).toBe('A')
})

it('switches camera state and removes layers on a new pick', () => {
  const clear = camera({ cameraId: 'B', name: '另一個路口', state: 'clear' })
  state().setCurrentRoute({ routes: [route({ queueCameras: [camera()] }), route({ queueCameras: [clear] })] })
  render(<MapView />)
  fireEvent.click(screen.getByTestId('jam'))
  act(() => state().setSelectedRouteIndex(1))
  expect(state().selectedQueueCameraId).toBeNull()
  expect(screen.queryByTestId('jam')).toBeNull()
  expect(screen.getByTitle(/另一個路口/).dataset.icon).toContain('#15803d')
  act(() => state().setOriginMarker([24, 121]))
  expect(screen.queryByTitle(/另一個路口/)).toBeNull()
  expect(screen.queryByTestId('route')).toBeNull()
  expect(screen.getByText('起點')).toBeInTheDocument()
})
