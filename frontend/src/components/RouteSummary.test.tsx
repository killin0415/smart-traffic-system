import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it } from 'vitest'
import { useAppStore } from '../store'
import { baseline, camera, route } from '../test/queueFixtures'
import RouteSummary from './RouteSummary'

it('itemizes only the selected ETA, including signals when there is no CCTV coverage', () => {
  const first = route({
    estimatedTimeMin: 5.96,
    timeBreakdown: { drivingSeconds: 197.3, signalCount: 8, signalSeconds: 160, queueSeconds: 0 },
  })
  const alternative = route({
    estimatedTimeMin: 6.5, queueDelayMin: 0.5,
    queueCameras: [camera({ trafficLevel: 'moderate', state: 'queued', penaltyMin: 0.5 })],
    timeBreakdown: { drivingSeconds: 360, signalCount: 0, signalSeconds: 0, queueSeconds: 30 },
  })
  useAppStore.getState().setCurrentRoute({ routes: [first, alternative], queueBaseline: baseline() })
  render(<RouteSummary />)
  const details = within(screen.getByLabelText('車程明細'))
  expect(screen.getByText('5.96 分鐘')).toBeInTheDocument()
  expect(details.getByText('行駛')).toBeInTheDocument()
  expect(details.getByText('3.29 分鐘')).toBeInTheDocument()
  expect(details.getByText('8 個 × 20 秒 = 160 秒')).toBeInTheDocument()
  expect(details.getByText('2.67 分鐘')).toBeInTheDocument()
  expect(details.getByText('CCTV 加時')).toBeInTheDocument()
  expect(details.getByText('沿線無有效判讀')).toBeInTheDocument()
  expect(details.getByText('0.00 分鐘')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '路線 2' }))
  expect(screen.getByText('6.50 分鐘')).toBeInTheDocument()
  expect(details.getByText('0 個')).toBeInTheDocument()
  expect(details.getByText('30 秒')).toBeInTheDocument()
  expect(details.getByText('0.50 分鐘')).toBeInTheDocument()
  expect(screen.queryByText(/8 個|沿線無有效判讀|含路口回堵|1 分鐘|NaN/)).toBeNull()
})

it('distinguishes measured light traffic from missing data and uses the actual per-node cost', () => {
  useAppStore.getState().setCurrentRoute({ routes: [route({
    estimatedTimeMin: 1.5,
    timeBreakdown: { drivingSeconds: 60, signalCount: 2, signalSeconds: 30, queueSeconds: 0 },
    queueCameras: [camera({ state: 'clear', trafficLevel: 'light', penaltyMin: 0 })],
  })] })
  render(<RouteSummary />)
  expect(screen.getByText('2 個 × 15 秒 = 30 秒')).toBeInTheDocument()
  expect(screen.getByText('0 秒')).toBeInTheDocument()
  expect(screen.queryByText('沿線無有效判讀')).toBeNull()
})

it.each([[0.1, 6], [0.5, 30], [1.49, 89], [1.50, 90]])('preserves old responses without inventing a breakdown: %s', (delay, display) => {
  useAppStore.getState().setCurrentRoute({
    routes: [route(), route({ queueDelayMin: delay })], queueBaseline: baseline(),
  })
  render(<RouteSummary />)
  expect(screen.queryByText(/含路口回堵/)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '路線 2' }))
  expect(screen.getByText('含路口回堵 +' + display + ' 秒')).toBeInTheDocument()
  expect(screen.queryByLabelText('車程明細')).toBeNull()
  expect(screen.getByText('8 分鐘')).toBeInTheDocument()
})

it.each([0, undefined])('omits the label when queueDelayMin=%s', (delay) => {
  useAppStore.getState().setCurrentRoute({ routes: [route({ queueDelayMin: delay })] })
  render(<RouteSummary />)
  expect(screen.queryByText(/含路口回堵/)).toBeNull()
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
  expect(screen.getByText('起點無法直接開車到達，已改到最近可到達的道路（約 103 公尺外）。')).toBeInTheDocument()
  expect(screen.getByText('終點無法直接開車到達，已改到最近可到達的道路（約 378 公尺外）。')).toBeInTheDocument()
})

it.each([undefined, []])('shows no moved-endpoint note for endpointAdjustments=%s', (endpointAdjustments) => {
  useAppStore.getState().setCurrentRoute({ routes: [route()], endpointAdjustments })
  render(<RouteSummary />)
  expect(screen.queryByText(/無法直接開車到達/)).toBeNull()
})
