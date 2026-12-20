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

it('shows the original camera and chosen ETA even while inspecting a different alternative', () => {
  open({ routes: [route(), route({ estimatedTimeMin: 16 })], queueBaseline: baseline() })
  act(() => {
    state().setSelectedRouteIndex(1)
    state().setSelectedQueueCameraId('A')
  })
  expect(screen.getByText('復興南路一段北向')).toBeInTheDocument()
  expect(screen.getByText('連續回堵')).toBeInTheDocument()
  expect(screen.getByText('原路線（含回堵）11 分鐘 → 建議路線 8 分鐘')).toBeInTheDocument()
  expect(screen.getByText('車程差僅供比較路線，不代表實際可節省的時間')).toBeInTheDocument()
  const rows = screen.getAllByRole('row')
  expect(rows).toHaveLength(3)
  expect(within(rows[1]).getByText('09:00:00')).toBeInTheDocument()
  expect(within(rows[1]).getByText('8')).toBeInTheDocument()
  expect(within(rows[1]).getByText('3')).toBeInTheDocument()
  expect(within(rows[2]).getByText('09:01:30')).toBeInTheDocument()
  expect(screen.getAllByText('未消散')).toHaveLength(2)
  expect(screen.getByRole('img')).toHaveAttribute(
    'src', '/cctv/cameras/A/snapshot.jpg?observedAt=2026-06-01T01%3A02%3A00.000001%2B00%3A00',
  )
})

it('shows no reroute claim below the threshold but still resolves the baseline camera', () => {
  open({ routes: [route()], queueBaseline: baseline({ rerouted: false }) })
  expect(screen.getByText('未達改道門檻（原路線含回堵 11 分鐘）')).toBeInTheDocument()
  expect(screen.queryByText(/→ 建議路線/)).toBeNull()
  expect(screen.getByText(/車程差僅供比較/)).toBeInTheDocument()
})

it('keeps a cleared moderate queue on the original route with its actual sub-minute charge', () => {
  const cam = camera({
    state: 'clear', trafficLevel: 'moderate', penaltyMin: 0.5, consecutiveUncleared: 0,
    cycles: [{ ...camera().cycles[1], crossedDuringGreen: 6, remainingAtGreenEnd: 0, uncleared: false }],
  })
  const chosen = route({
    estimatedTimeMin: 6.07,
    timeBreakdown: { drivingSeconds: 264.2, signalCount: 5, signalSeconds: 100, queueSeconds: 0 },
  })
  open({ routes: [chosen], queueBaseline: baseline({
    estimatedTimeMin: 6.46, estimatedTimeMinWithoutQueue: 5.96, queueCameras: [cam],
  }) })
  expect(screen.getByText('車流普通')).toBeInTheDocument()
  expect(screen.queryByText('通行正常')).toBeNull()
  expect(screen.getByText('原路線此鏡頭加時 30 秒')).toBeInTheDocument()
  expect(screen.getByText('原路線（含 CCTV）6.46 分鐘 → 建議路線 6.07 分鐘')).toBeInTheDocument()
  expect(within(screen.getByRole('table')).getByText('已消散')).toBeInTheDocument()
})

it('explains a zero contribution from a competing camera', () => {
  const first = camera({ state: 'queued', trafficLevel: 'moderate', penaltyMin: 0 })
  const winner = camera({ cameraId: 'B', trafficLevel: 'heavy', penaltyMin: 2 })
  open({ routes: [route({ queueCameras: [first, winner] })] })
  expect(screen.getByText('車流普通')).toBeInTheDocument()
  expect(screen.getByText('同路段採用其他鏡頭，未重複加時')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /查看同路口/ }))
  expect(screen.getByText('車流繁重')).toBeInTheDocument()
  expect(screen.getByText('此鏡頭加時 120 秒')).toBeInTheDocument()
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
  expect(screen.getByText('所選路線：同路段採用其他鏡頭，未重複加時')).toBeInTheDocument()
  expect(screen.getByText('原路線此鏡頭加時 24 秒')).toBeInTheDocument()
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
  expect(screen.getByText(label + '，不計此鏡頭加時，仍計行駛時間與號誌停等')).toBeInTheDocument()
  expect(screen.queryByRole('img')).toBeNull()
  expect(screen.queryByRole('table')).toBeNull()
})

it('does not imply another camera on the same approach has stopped contributing', () => {
  const inactive = camera({ state: 'stale', cycles: [], snapshotUrl: null, penaltyMin: 0 })
  const active = camera({
    cameraId: 'B', name: '第二支鏡頭', snapshotUrl: '/cctv/cameras/B/snapshot.jpg',
    state: 'clear', trafficLevel: 'moderate', penaltyMin: 0.5,
  })
  open({ routes: [route({ queueCameras: [inactive, active] })] })
  expect(screen.getByText(/僅排除此攝影機/)).toBeInTheDocument()
  expect(screen.queryByText(/僅以 VD/)).toBeNull()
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
  expect(screen.getByText('已消散')).toBeInTheDocument()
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
  expect(screen.getByText('此鏡頭加時 60 秒')).toBeInTheDocument()
  expect(screen.getAllByRole('img')).toHaveLength(1)
})

it('distinguishes a repeated charge on the same approach in the comparison', () => {
  const a = camera({ approachEdgeId: 2, trafficLevel: 'moderate', penaltySeconds: 30 })
  open({
    routes: [route({ queueCameras: [a] })],
    queueBaseline: baseline({ queueCameras: [camera({ ...a, penaltySeconds: 60 })] }),
  })
  expect(screen.getByText('所選路線此鏡頭加時 30 秒')).toBeInTheDocument()
  expect(screen.getByText('原路線此鏡頭加時 60 秒')).toBeInTheDocument()
})

it('matches repeated approaches one for one even with the same number of observations', () => {
  const a = camera({ approachEdgeId: 2, trafficLevel: 'moderate', penaltySeconds: 30 })
  const b = camera({ ...a, approachEdgeId: 5, penaltySeconds: 0 })
  open({
    routes: [route({ queueCameras: [a, a] })],
    queueBaseline: baseline({ queueCameras: [a, b] }),
  })
  expect(screen.getByText('所選路線此鏡頭加時 60 秒')).toBeInTheDocument()
  expect(screen.getByText('原路線此鏡頭加時 30 秒')).toBeInTheDocument()
})
