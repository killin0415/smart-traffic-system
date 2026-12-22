import { act, fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { useAppStore } from './store'
import { route } from './test/queueFixtures'

// react-leaflet pulls in Leaflet, which needs layout and canvas APIs that jsdom
// doesn't implement. Stub what we use so these tests stay on the page's shell.
vi.mock('react-leaflet', async () => {
  const { mapStub } = await import('./test/mapStub')
  const map = mapStub()
  const Passthrough = ({ children }: { children?: ReactNode }) => (
    <div data-testid="leaflet-stub">{children}</div>
  )
  return {
    MapContainer: Passthrough,
    Marker: Passthrough,
    Popup: Passthrough,
    TileLayer: () => null,
    Polyline: () => null,
    AttributionControl: () => null,
    ZoomControl: () => null,
    useMap: () => map,
    useMapEvents: () => map,
  }
})
vi.mock('./hooks/useServiceStatus', () => ({ useServiceStatus: () => {} }))

import App from './App'

const state = useAppStore.getState

beforeEach(() => {
  state().setCurrentRoute(null)
  state().setPanelTab('route')
})

it('renders the map with the route form and both tabs', () => {
  render(<App />)
  expect(screen.getByRole('heading', { name: '智慧交通導航' })).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: '起點' })).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: '終點' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '規劃路線' })).toBeEnabled()
  expect(screen.getByRole('button', { name: '路線' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('button', { name: '助理' })).toHaveAttribute('aria-pressed', 'false')
  expect(screen.getAllByTestId('leaflet-stub').length).toBeGreaterThan(0)
})

it('keeps what was typed when switching tabs', () => {
  render(<App />)
  fireEvent.change(screen.getByRole('textbox', { name: '起點' }), { target: { value: '台北車站' } })
  fireEvent.click(screen.getByRole('button', { name: '助理' }))
  expect(state().panelTab).toBe('chat')
  fireEvent.change(screen.getByRole('textbox', { name: '訊息' }), { target: { value: '還沒送出' } })
  fireEvent.click(screen.getByRole('button', { name: '路線' }))
  expect(screen.getByRole('textbox', { name: '起點' })).toHaveValue('台北車站')
  expect(screen.getByRole('textbox', { name: '訊息' })).toHaveValue('還沒送出')
})

it('shows the trip bar for a planned route until its ends are edited', () => {
  render(<App />)
  const tripBar = () => screen.queryByRole('button', { name: /^返回修改起點和終點/ })
  expect(tripBar()).toBeNull()
  act(() => {
    state().setOriginMarker([25.04, 121.51], '臺北車站, 北平西路, 臺北市')
    state().setDestMarker([25.04, 121.54], '捷運忠孝復興站')
    state().setCurrentRoute({ routes: [route()] })
    state().setPanelTab('chat')
  })
  expect(tripBar()).toHaveAccessibleName('返回修改起點和終點，目前從臺北車站到捷運忠孝復興站')
  fireEvent.click(tripBar()!)
  expect(state().panelTab).toBe('route')
  expect(tripBar()).toBeNull()
  act(() => state().setCurrentRoute({ routes: [route()] }))
  expect(tripBar()).toBeInTheDocument()
})
