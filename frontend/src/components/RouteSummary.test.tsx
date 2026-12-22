import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it } from 'vitest'
import { useAppStore } from '../store'
import { baseline, camera, route } from '../test/queueFixtures'
import RouteSummary from './RouteSummary'

const card = (name: RegExp) => screen.getByRole('button', { name })
const row = (name: string) => screen.getByText(name).nextElementSibling

it('itemizes only the selected ETA, including signals when there is no CCTV coverage', () => {
  const first = route({
    estimatedTimeMin: 5.96, roadNames: ['忠孝東路一段'],
    timeBreakdown: { drivingSeconds: 197.3, signalCount: 8, signalSeconds: 160, queueSeconds: 0 },
  })
  const alternative = route({
    estimatedTimeMin: 6.5, queueDelayMin: 0.5, roadNames: ['市民大道一段'],
    queueCameras: [camera({ trafficLevel: 'moderate', state: 'queued', penaltyMin: 0.5 })],
    timeBreakdown: { drivingSeconds: 360, signalCount: 0, signalSeconds: 0, queueSeconds: 30 },
  })
  useAppStore.getState().setCurrentRoute({ routes: [first, alternative], queueBaseline: baseline() })
  render(<RouteSummary />)
  const chosen = card(/^經忠孝東路/)
  expect(chosen).toHaveAccessibleName('經忠孝東路，6 分鐘，3.2 公里')
  expect(chosen).toHaveAttribute('aria-pressed', 'true')
  expect(chosen).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByLabelText('車程明細')).toBeNull()

  fireEvent.click(chosen)
  expect(chosen).toHaveAttribute('aria-expanded', 'true')
  expect(row('行駛')).toHaveTextContent('3 分 17 秒')
  expect(row('等 8 個號誌')).toHaveTextContent('2 分 40 秒')
  expect(row('路口回堵')).toHaveTextContent('無資料')

  const other = card(/^經市民大道/)
  expect(other).toHaveAccessibleName('經市民大道，7 分鐘，3.2 公里，有回堵')
  expect(other).not.toHaveAttribute('aria-expanded')
  fireEvent.click(other)
  expect(useAppStore.getState().selectedRouteIndex).toBe(1)
  expect(screen.queryByLabelText('車程明細')).toBeNull()
  fireEvent.click(other)
  expect(row('行駛')).toHaveTextContent('6 分')
  expect(row('等 0 個號誌')).toHaveTextContent('0 分')
  expect(row('路口回堵')).toHaveTextContent('30 秒')
  fireEvent.click(other)
  expect(screen.queryByLabelText('車程明細')).toBeNull()
})

it('distinguishes measured light traffic from missing data', () => {
  useAppStore.getState().setCurrentRoute({ routes: [route({
    timeBreakdown: { drivingSeconds: 60, signalCount: 2, signalSeconds: 30, queueSeconds: 0 },
    queueCameras: [camera({ state: 'clear', trafficLevel: 'light', penaltyMin: 0 })],
  })] })
  render(<RouteSummary />)
  fireEvent.click(card(/^經測試路/))
  expect(row('路口回堵')).toHaveTextContent('0 分')
  expect(screen.queryByText('無資料')).toBeNull()
})

it('closes the details when a new result arrives', () => {
  const timeBreakdown = { drivingSeconds: 60, signalCount: 0, signalSeconds: 0, queueSeconds: 0 }
  useAppStore.getState().setCurrentRoute({ routes: [route({ timeBreakdown })] })
  render(<RouteSummary />)
  fireEvent.click(card(/^經測試路/))
  expect(screen.getByLabelText('車程明細')).toBeInTheDocument()
  act(() => useAppStore.getState().setCurrentRoute({ routes: [route({ timeBreakdown })] }))
  expect(screen.queryByLabelText('車程明細')).toBeNull()
})

it('flags a queue on old responses without inventing a breakdown', () => {
  useAppStore.getState().setCurrentRoute({
    routes: [route({ roadNames: [] }), route({ roadNames: [], queueDelayMin: 0.1 })], queueBaseline: baseline(),
  })
  render(<RouteSummary />)
  expect(within(card(/^路線 1/)).queryByText('回堵')).toBeNull()
  const old = card(/^路線 2/)
  expect(within(old).getByText('回堵')).toBeInTheDocument()
  fireEvent.click(old)
  fireEvent.click(old)
  expect(old).not.toHaveAttribute('aria-expanded')
  expect(screen.queryByLabelText('車程明細')).toBeNull()
})

it.each([0, undefined])('shows no queue label when queueDelayMin=%s', (delay) => {
  useAppStore.getState().setCurrentRoute({ routes: [route({ queueDelayMin: delay })] })
  render(<RouteSummary />)
  expect(screen.queryByText('回堵')).toBeNull()
})

it('says which end was moved to a road that can be reached, and how far', () => {
  useAppStore.getState().setCurrentRoute({
    routes: [route()],
    endpointAdjustments: [
      { endpoint: 'origin', latitude: 25.04, longitude: 121.5, distanceM: 103 },
      { endpoint: 'destination', latitude: 25.06, longitude: 121.55, distanceM: 378 },
    ],
  })
  render(<RouteSummary />)
  expect(screen.getByText('上車前要走 103 公尺')).toBeInTheDocument()
  expect(screen.getByText('下車後還有 378 公尺')).toBeInTheDocument()
})

it.each([undefined, []])('shows no moved-endpoint note for endpointAdjustments=%s', (endpointAdjustments) => {
  useAppStore.getState().setCurrentRoute({ routes: [route()], endpointAdjustments })
  render(<RouteSummary />)
  expect(screen.queryByText(/公尺/)).toBeNull()
})
