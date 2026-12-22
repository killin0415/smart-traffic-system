import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { useAppStore } from '../store'
import { baseline, camera, route } from '../test/queueFixtures'
import type { QueueCamera, RouteResponse } from '../types/api'
import QueueDetailPanel from './QueueDetailPanel'

const state = useAppStore.getState

function open(result: RouteResponse, id = 'A') {
  state().setCurrentRoute(result)
  state().setSelectedQueueCameraId(id)
  return render(<QueueDetailPanel />)
}

function openCamera(cam: QueueCamera) {
  return open({ routes: [route({ queueCameras: [cam] })] })
}

afterEach(() => {
  act(() => state().setCurrentRoute(null))
})

const panel = () => screen.getByRole('complementary', { name: '路口回堵詳情' })

it.each([true, false])('shows the original camera while inspecting another alternative, rerouted=%s', (rerouted) => {
  open({ routes: [route(), route({ estimatedTimeMin: 16 })], queueBaseline: baseline({ rerouted }) })
  act(() => {
    state().setSelectedRouteIndex(1)
    state().setSelectedQueueCameraId('A')
  })
  expect(screen.getByText('復興南路一段北向')).toBeInTheDocument()
  expect(screen.getByText('連續回堵')).toBeInTheDocument()
  expect(panel()).toHaveTextContent('+1 分 30 秒')
  const rows = screen.getAllByRole('row')
  expect(rows).toHaveLength(3)
  expect(within(rows[1]).getByText('09:00:00')).toBeInTheDocument()
  expect(within(rows[1]).getByText('8 輛')).toBeInTheDocument()
  expect(within(rows[1]).getByText('3 輛')).toHaveClass('text-bad')
  expect(within(rows[2]).getByText('09:01:30')).toBeInTheDocument()
  expect(screen.getByRole('img')).toHaveAttribute(
    'src', '/cctv/cameras/A/snapshot.jpg?observedAt=2026-06-01T01%3A02%3A00.000001%2B00%3A00',
  )
})

it('keeps a cleared moderate queue on the original route with its actual sub-minute charge', () => {
  const cam = camera({
    state: 'clear', trafficLevel: 'moderate', penaltyMin: 0.5, consecutiveUncleared: 0,
    cycles: [{ ...camera().cycles[1], crossedDuringGreen: 6, remainingAtGreenEnd: 0, uncleared: false }],
  })
  open({ routes: [route()], queueBaseline: baseline({ queueCameras: [cam] }) })
  expect(screen.getByText('車流普通')).toBeInTheDocument()
  expect(screen.queryByText('通行正常')).toBeNull()
  expect(panel()).toHaveTextContent('+30 秒')
  expect(screen.getByText('0 輛')).not.toHaveClass('text-bad')
})

it('explains a zero contribution from a competing camera', () => {
  const first = camera({ state: 'queued', trafficLevel: 'moderate', penaltyMin: 0 })
  const winner = camera({ cameraId: 'B', trafficLevel: 'heavy', penaltyMin: 2 })
  open({ routes: [route({ queueCameras: [first, winner] })] })
  expect(screen.getByText('一個週期未消散')).toBeInTheDocument()
  expect(screen.getByText('同路段已由其他鏡頭計入')).toBeInTheDocument()
  expect(panel()).not.toHaveTextContent('+')
  fireEvent.click(screen.getByRole('button', { name: /查看同路口/ }))
  expect(screen.getByText('連續回堵')).toBeInTheDocument()
  expect(panel()).toHaveTextContent('+2 分')
  expect(screen.queryByText('同路段已由其他鏡頭計入')).toBeNull()
})

it('keeps distinct charges on the selected and original approaches of one camera', () => {
  const selected = camera({
    state: 'clear', trafficLevel: 'moderate', approachEdgeId: 40, penaltyMin: 0, penaltySeconds: 0,
  })
  const winner = camera({ cameraId: 'B', trafficLevel: 'heavy', approachEdgeId: 40, penaltySeconds: 120 })
  const original = camera({
    ...selected, approachEdgeId: 20, approachCoordinates: [[1, 2], [3, 4]], penaltyMin: 0.39, penaltySeconds: 23.5,
  })
  open({
    routes: [route({ queueCameras: [selected, winner] })],
    queueBaseline: baseline({ queueCameras: [original] }),
  })
  expect(screen.getByText('所選路線：已由其他鏡頭計入')).toBeInTheDocument()
  expect(screen.getByText('原路線：加 24 秒')).toBeInTheDocument()
})

it('does not replace a 404 still with a live image or erase the original cycles', () => {
  openCamera(camera())
  const image = screen.getByRole('img')
  fireEvent.error(image)
  expect(screen.queryByRole('img')).toBeNull()
  expect(screen.getByText('該次判讀畫面已無法取得，請重新查詢路線')).toBeInTheDocument()
  expect(screen.getAllByRole('row')).toHaveLength(3)
  act(() => {
    state().setCurrentRoute({ routes: [route({ queueCameras: [camera({ observedAt: '2026-06-01T01:03:00Z' })] })] })
    state().setSelectedQueueCameraId('A')
  })
  expect(screen.getByRole('img')).toHaveAttribute('src', '/cctv/cameras/A/snapshot.jpg?observedAt=2026-06-01T01%3A03%3A00Z')
})

it.each(['offline', 'stale'] as const)('discards inactive %s evidence and never fetches an image', (status) => {
  openCamera(camera({ state: status, cycles: [], snapshotUrl: null, penaltyMin: 0 }))
  const label = status === 'offline' ? '影像中斷' : '資料過期'
  expect(screen.getByRole('status')).toHaveTextContent(label)
  expect(screen.getByRole('heading', { name: '復興南路一段北向' })).toBeInTheDocument()
  expect(panel()).not.toHaveTextContent('+')
  expect(screen.queryByRole('img')).toBeNull()
  expect(screen.queryByRole('table')).toBeNull()
})

it('opens a working camera on the same approach from one that has no data', () => {
  const inactive = camera({ state: 'stale', cycles: [], snapshotUrl: null, penaltyMin: 0 })
  const active = camera({
    cameraId: 'B', name: '第二支鏡頭', snapshotUrl: '/cctv/cameras/B/snapshot.jpg',
    state: 'clear', trafficLevel: 'moderate', penaltyMin: 0.5,
  })
  open({ routes: [route({ queueCameras: [inactive, active] })] })
  expect(screen.getByRole('status')).toHaveTextContent('資料過期')
  fireEvent.click(screen.getByRole('button', { name: /第二支鏡頭/ }))
  expect(state().selectedQueueCameraId).toBe('B')
  expect(screen.getByRole('img').getAttribute('src')).toContain('/cameras/B/')
})

it.each([null, 'https://untrusted.example/img', '/cctv/cameras/B/snapshot.jpg'])('avoids an absent or invalid snapshot %s', (url) => {
  openCamera(camera({ snapshotUrl: url, state: 'queued', cycles: camera().cycles.slice(-1) }))
  expect(screen.getByText('一個週期未消散')).toBeInTheDocument()
  expect(screen.getByText('暫無判讀畫面')).toBeInTheDocument()
  expect(screen.queryByRole('img')).toBeNull()
  expect(screen.getAllByRole('row')).toHaveLength(2)
})

it('handles clear and closes by button or Escape', () => {
  openCamera(camera({ state: 'clear', cycles: [{ ...camera().cycles[0], uncleared: false }] }))
  expect(screen.getByText('通行正常')).toBeInTheDocument()
  expect(screen.getByText('3 輛')).not.toHaveClass('text-bad')
  fireEvent.click(screen.getByRole('button', { name: '關閉回堵詳情' }))
  expect(state().selectedQueueCameraId).toBeNull()
  expect(screen.queryByRole('img')).toBeNull()
  act(() => state().setSelectedQueueCameraId('A'))
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(state().selectedQueueCameraId).toBeNull()
})

it('renders nothing after the selected camera disappears', () => {
  const { container } = openCamera(camera())
  act(() => state().setOriginText('新的起點'))
  expect(container).toBeEmptyDOMElement()
  act(() => state().setSelectedQueueCameraId('missing'))
  expect(container).toBeEmptyDOMElement()
})

it('sums one camera across different approaches on the selected route', () => {
  const a = camera({ approachEdgeId: 2, trafficLevel: 'moderate', penaltySeconds: 30 })
  const b = camera({ ...a, approachEdgeId: 5 })
  open({ routes: [route({ queueCameras: [a, b] })] })
  expect(panel()).toHaveTextContent('+1 分')
  expect(screen.getAllByRole('img')).toHaveLength(1)
})

it('distinguishes a repeated charge on the same approach in the comparison', () => {
  const a = camera({ approachEdgeId: 2, trafficLevel: 'moderate', penaltySeconds: 30 })
  open({
    routes: [route({ queueCameras: [a] })],
    queueBaseline: baseline({ queueCameras: [camera({ ...a, penaltySeconds: 60 })] }),
  })
  expect(screen.getByText('所選路線：加 30 秒')).toBeInTheDocument()
  expect(screen.getByText('原路線：加 1 分')).toBeInTheDocument()
})

it('matches repeated approaches one for one even with the same number of observations', () => {
  const a = camera({ approachEdgeId: 2, trafficLevel: 'moderate', penaltySeconds: 30 })
  const b = camera({ ...a, approachEdgeId: 5, penaltySeconds: 0 })
  open({
    routes: [route({ queueCameras: [a, a] })],
    queueBaseline: baseline({ queueCameras: [a, b] }),
  })
  expect(screen.getByText('所選路線：加 1 分')).toBeInTheDocument()
  expect(screen.getByText('原路線：加 30 秒')).toBeInTheDocument()
})
