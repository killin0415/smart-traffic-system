import { act, fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import type { LatLngBounds } from 'leaflet'
import { beforeEach, expect, it, vi } from 'vitest'
import { useAppStore } from '../store'
import { baseline, camera, route } from '../test/queueFixtures'
import MapView from './MapView'
import RouteSummary from './RouteSummary'

const map = await vi.hoisted(async () => {
  const { mapStub } = await import('../test/mapStub')
  return { ...mapStub(), click: vi.fn() }
})

type Handlers = { click?: (e: { originalEvent: MouseEvent }) => void }

vi.mock('react-leaflet', () => ({
  MapContainer: ({ children }: { children: ReactNode }) => (
    <div onClick={(e) => {
      if (!e.nativeEvent.cancelBubble) map.click({ latlng: { lat: 25, lng: 121 } })
    }} data-testid="map">{children}</div>
  ),
  TileLayer: () => null,
  AttributionControl: () => null,
  ZoomControl: () => null,
  Popup: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  useMap: () => map,
  useMapEvents: (events: Handlers) => { map.click = vi.fn(events.click) },
  Marker: ({ children, title, eventHandlers, bubblingMouseEvents, icon }: {
    children?: ReactNode; title?: string; eventHandlers?: Handlers; bubblingMouseEvents?: boolean
    icon: { options: { html: string } }
  }) => (
    <button title={title} data-icon={icon.options.html} data-bubbles={bubblingMouseEvents}
      onClick={(e) => eventHandlers?.click?.({ originalEvent: e.nativeEvent })}>
      <span dangerouslySetInnerHTML={{ __html: icon.options.html }} />
      {children}
    </button>
  ),
  Polyline: ({ pathOptions, positions, eventHandlers, bubblingMouseEvents }: {
    pathOptions: { color: string; dashArray?: string; weight: number }
    positions: number[][]; eventHandlers?: Handlers; bubblingMouseEvents?: boolean
  }) => ['var(--map)', '#ffffff'].includes(pathOptions.color) ? null : ( // the halo under each line
    <button data-testid={pathOptions.dashArray ? 'original' : ({ 9: 'jam', 7: 'route' }[pathOptions.weight] ?? 'alternative')}
      data-color={pathOptions.color}
      data-width={pathOptions.weight} data-points={JSON.stringify(positions)} data-bubbles={bubblingMouseEvents}
      onClick={(e) => eventHandlers?.click?.({ originalEvent: e.nativeEvent })} />
  ),
}))

const state = useAppStore.getState

beforeEach(() => {
  map.fitBounds.mockClear()
  map.panBy.mockClear()
  state().setCurrentRoute(null)
  state().setFocusedInput('origin')
})

it.each([true, false])('shows bypassed camera with rerouted=%s but no extra delay', (rerouted) => {
  const comparison = baseline({ rerouted, polyline: [[25.03, 121.57], [25.05, 121.58]] })
  state().setCurrentRoute({ routes: [route()], queueBaseline: comparison }, { anchorMarkers: true })
  render(<><MapView /><RouteSummary /></>)
  expect(!!screen.queryByTestId('original')).toBe(rerouted)
  expect(screen.queryByText('回堵')).not.toBeInTheDocument()
  const marker = screen.getByTitle(/復興南路一段北向.*連續回堵/)
  expect(marker.dataset.icon).toContain('#d0342b')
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
  const [bounds, options] = map.fitBounds.mock.calls[0] as [LatLngBounds, { animate: boolean }]
  // An animated fit would undo the slide of a camera opened in the meantime.
  expect(options.animate).toBe(false)
  expect(bounds.contains([camera().latitude, camera().longitude])).toBe(true)
  expect(bounds.contains([25.05, 121.58])).toBe(rerouted)
  expect(bounds.contains(route().coordinates[0])).toBe(true)
})

it('retains the bypassed moderate approach and updates its color when volume rises without a state change', () => {
  const moderate = camera({ state: 'clear', trafficLevel: 'moderate', penaltyMin: 0.5 })
  const queueBaseline = baseline({ rerouted: false, queueCameras: [moderate] })
  state().setCurrentRoute({ routes: [route()], queueBaseline })
  render(<MapView />)
  expect(screen.getByTitle(/車流普通/).dataset.icon).toContain('#ffc22e')
  expect(screen.getByTestId('jam').dataset.color).toBe('#ffc22e')
  expect(screen.queryByTestId('original')).toBeNull()
  fireEvent.click(screen.getByTestId('jam'))
  expect(state().selectedQueueCameraId).toBe('A')
  const heavy = camera({ state: 'clear', trafficLevel: 'heavy', penaltyMin: 2 })
  act(() => state().setCurrentRoute({ routes: [route({ queueCameras: [heavy] })] }))
  expect(screen.getByTitle(/車流繁重/).dataset.icon).toContain('#d0342b')
  expect(screen.getByTestId('jam').dataset.color).toBe('#d0342b')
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
  for (const label of ['起點', '終點']) expect(screen.getByLabelText(label)).toBeInTheDocument()
  expect(screen.getByTitle('測速照相，速限 50')).toHaveTextContent('50')
  expect(screen.getByTitle('停車場，剩 8 位')).toHaveTextContent('P8')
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
  expect(paths.map((p) => p.dataset.color)).toEqual(['#d0342b', '#ffc22e'])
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
  expect(screen.getByTitle(/另一個路口/).dataset.icon).toContain('#1b7248')
  act(() => state().setOriginMarker([24, 121]))
  expect(screen.queryByTitle(/另一個路口/)).toBeNull()
  expect(screen.queryByTestId('route')).toBeNull()
  expect(screen.getByLabelText('起點')).toBeInTheDocument()
})

it('draws every alternative, dashes the avoided one and selects a route by its time tag', () => {
  const routes = [
    route({ roadNames: ['忠孝東路一段'] }),
    route({ roadNames: ['市民大道一段'], edges: [11, 12], estimatedTimeMin: 10.6 }),
    route({ roadNames: ['長安東路一段'], edges: [13], estimatedTimeMin: 12 }),
  ]
  state().setCurrentRoute({ routes, queueBaseline: baseline() })
  render(<MapView />)
  expect(screen.getAllByTestId('route')).toHaveLength(1)
  expect(screen.getAllByTestId('original')).toHaveLength(1) // the listed route, not a second copy
  expect(screen.getAllByTestId('alternative')).toHaveLength(1)
  expect(screen.queryByTitle(/^原路線/)).toBeNull()
  const tag = screen.getByTitle('選擇經市民大道，11 分鐘')
  expect(tag).toHaveTextContent('11 分')
  fireEvent.click(tag)
  expect(state().selectedRouteIndex).toBe(1)
  expect(screen.queryByTestId('original')).toBeNull()
  expect(screen.getAllByTestId('alternative')).toHaveLength(2)
  expect(map.fitBounds).toHaveBeenCalledTimes(1)
})

it('fills the empty end by map click, and ignores clicks once a route is shown', () => {
  state().setFocusedInput('origin')
  render(<MapView />)
  fireEvent.click(screen.getByTestId('map'))
  expect(state().originMarker).toEqual([25, 121])
  fireEvent.click(screen.getByTestId('map'))
  expect(state().destMarker).toEqual([25, 121])
  const shown = { routes: [route()] }
  act(() => {
    state().setOriginMarker([25.03, 121.5])
    state().setCurrentRoute(shown)
  })
  fireEvent.click(screen.getByTestId('map'))
  expect(state().currentRoute).toBe(shown)
  expect(state().originMarker).toEqual([25.03, 121.5])
})

it('slides the map clear of the camera details and back, keeping the start in view', () => {
  const start = route().coordinates[0]
  map.latLngToContainerPoint.mockImplementation(((point: [number, number]) =>
    ({ x: point[0] === start[0] ? 602 : 957, y: 400 })) as () => { x: number; y: number })
  state().setCurrentRoute({ routes: [route()], queueBaseline: baseline() }, { anchorMarkers: true })
  render(<MapView />)
  expect(map.panBy).not.toHaveBeenCalled()
  act(() => state().setSelectedQueueCameraId('A'))
  // Half the panel would be 182; 158 leaves the start 32px right of the route panel.
  expect(map.panBy).toHaveBeenLastCalledWith([158, 0], { animate: true })
  act(() => state().setSelectedQueueCameraId(null))
  expect(map.panBy).toHaveBeenLastCalledWith([-158, 0], { animate: true })
})

it('marks the destination when the parking data is missing', () => {
  state().setCurrentRoute({ routes: [route({ parkingStatus: 'unavailable' })] }, { anchorMarkers: true })
  render(<MapView />)
  expect(screen.getByTitle('附近停車場，車位未知')).toHaveTextContent('P–')
})
