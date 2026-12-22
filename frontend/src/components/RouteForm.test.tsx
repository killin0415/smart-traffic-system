import { it, vi, expect, beforeEach, afterEach, describe } from 'vitest'
import { render, screen, fireEvent, act } from '@testing-library/react'
import type { ChatMessageResponse, RouteItem, RouteResponse } from '../types/api'
import { camera } from '../test/queueFixtures'
import RouteForm from './RouteForm'
import ChatPanel from './ChatPanel'
import { useAppStore } from '../store'
import { postRoute } from '../api/route'
import { postChatMessage } from '../api/chat'
import { geocode } from '../api/geocode'
import { routeShape } from '../lib/routeShape'

vi.mock('../api/route', () => ({ postRoute: vi.fn() }))
vi.mock('../api/geocode', () => ({ geocode: vi.fn(async () => []) }))
vi.mock('../api/chat', () => ({
  postChatMessage: vi.fn(async () => ({ reply: 'response', suggested_actions: [] })),
}))

const route = (coords: [number, number][]): RouteItem => ({
  path: [1, 2],
  edges: [3],
  roadNames: [],
  speedCameras: [],
  parkingSuggestions: [],
  distanceKm: 1,
  estimatedTimeMin: 2,
  coordinates: coords,
})

function seed() {
  useAppStore.setState({
    currentRoute: null,
    originMarker: [25.05, 121.51],
    destMarker: [25.04, 121.53],
    originText: '25.05000, 121.51000',
    destText: '25.04000, 121.53000',
    loading: false,
    messages: [],
    errorToast: null,
    serviceReady: null,
    panelTab: 'route',
  })
}

const originInput = () => screen.getByRole<HTMLInputElement>('textbox', { name: '起點' })
const destInput = () => screen.getByRole<HTMLInputElement>('textbox', { name: '終點' })
const submit = () => fireEvent.click(screen.getByRole('button', { name: '規劃路線' }))

beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  seed()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('route form field binding (#09)', () => {
  it('manual edit invalidates old coordinates until a matching result is chosen', async () => {
    render(<RouteForm />)
    fireEvent.change(originInput(), { target: { value: 'Changed origin' } })
    expect(useAppStore.getState().originMarker).toBeNull()
    await act(async () => submit())
    expect(postRoute).not.toHaveBeenCalled()
    expect(originInput()).toHaveFocus()
  })

  it('a second map pick updates the text', () => {
    render(<RouteForm />)
    act(() => useAppStore.getState().setOriginMarker([25.08, 121.55]))
    expect(originInput().value).toBe('25.08000, 121.55000')
  })

  it('choosing a search result sets text and marker together', async () => {
    vi.mocked(geocode).mockResolvedValueOnce([
      { latitude: 25.0478, longitude: 121.517, displayName: '臺北車站' },
    ])
    render(<RouteForm />)
    fireEvent.change(originInput(), { target: { value: '台北車站' } })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '搜尋起點' }))
    })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '臺北車站' }))
    })
    expect(useAppStore.getState().originMarker).toEqual([25.0478, 121.517])
    expect(originInput().value).toBe('臺北車站')
  })

  it('route response does not replace subsequent map edits', async () => {
    let resolve!: (value: RouteResponse) => void
    vi.mocked(postRoute).mockImplementationOnce(
      () => new Promise<RouteResponse>((r) => { resolve = r }),
    )
    render(<RouteForm />)
    fireEvent.click(screen.getByRole('button', { name: '規劃路線' }))
    act(() => useAppStore.getState().setOriginMarker([25.08, 121.55]))
    await act(async () => {
      resolve({ routes: [route([[25.05, 121.51], [25.04, 121.53]])] })
    })
    expect(useAppStore.getState().originMarker).toEqual([25.08, 121.55])
    // stale response is dropped entirely
    expect(useAppStore.getState().currentRoute).toBeNull()
  })

  it('form-driven route keeps the user-picked markers (no snap override)', async () => {
    vi.mocked(postRoute).mockResolvedValueOnce({
      routes: [route([[25.0501, 121.5102], [25.0399, 121.5301]])],
    })
    render(<RouteForm />)
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '規劃路線' }))
    })
    const s = useAppStore.getState()
    expect(s.currentRoute).not.toBeNull()
    expect(s.originMarker).toEqual([25.05, 121.51])
    expect(s.destMarker).toEqual([25.04, 121.53])
  })

  it('does not resurrect a superseded query after switching alternatives', async () => {
    const current = { routes: [route([]), route([])] }
    useAppStore.getState().setCurrentRoute(current)
    vi.mocked(postRoute).mockResolvedValueOnce({ routes: [route([])] })
    render(<RouteForm />)
    expect(screen.queryByRole('button', { name: '規劃路線' })).toBeNull()
    await act(async () => {
      fireEvent.keyDown(originInput(), { key: 'Enter' }) // plans the same trip again
      useAppStore.getState().setSelectedRouteIndex(1)
    })
    expect(postRoute).toHaveBeenCalledTimes(1)
    expect(useAppStore.getState().currentRoute).toBe(current)
    expect(useAppStore.getState().selectedRouteIndex).toBe(1)
  })

  it.each([
    ['no path found between origin and destination', '終點', destInput],
    ['destination is outside the covered area', '終點', destInput],
    ['origin is outside the covered area', '起點', originInput],
    ['could not snap origin to the road network', '起點', originInput],
  ])('offers to change the end that cannot be driven to: %s', async (error, end, input) => {
    vi.mocked(postRoute).mockResolvedValueOnce({ routes: [], error })
    render(<RouteForm />)
    await act(async () => submit())
    expect(screen.getByRole('alert')).toHaveTextContent('這兩點之間開不過去')
    expect(useAppStore.getState().errorToast).toBeNull()
    expect(screen.queryByRole('button', { name: '規劃路線' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: `換個${end}` }))
    expect(input()).toHaveFocus()
    expect(input().value).toBe('')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByRole('button', { name: '規劃路線' })).toBeInTheDocument()
  })

  it('does not blame the ends when the service itself failed', async () => {
    vi.mocked(postRoute).mockResolvedValueOnce({ routes: [], error: 'routing failed: timed out' })
    render(<RouteForm />)
    await act(async () => submit())
    expect(screen.queryByRole('alert')).toBeNull()
    expect(useAppStore.getState().errorToast).toBe('routing failed: timed out')
  })

  it('says when it is starting or planning and accepts no request meanwhile', async () => {
    useAppStore.setState({ serviceReady: false })
    render(<RouteForm />)
    expect(screen.getByRole('button', { name: '啟動中' })).toBeDisabled()
    fireEvent.keyDown(originInput(), { key: 'Enter' })
    expect(postRoute).not.toHaveBeenCalled()
    act(() => useAppStore.setState({ serviceReady: true }))
    vi.mocked(postRoute).mockImplementationOnce(() => new Promise(() => {}))
    await act(async () => submit())
    expect(screen.getByRole('button', { name: '規劃中' })).toBeDisabled()
  })
})

describe('address search (#18)', () => {
  it('marks a field whose address was not found until it is edited', async () => {
    useAppStore.setState({ originMarker: null, originText: '' })
    render(<RouteForm />)
    fireEvent.change(originInput(), { target: { value: '忠孝復興路口' } })
    await act(async () => {
      fireEvent.keyDown(originInput(), { key: 'Enter' })
    })
    expect(originInput()).toBeInvalid()
    expect(originInput()).toHaveAccessibleDescription('找不到這個地址')
    fireEvent.change(originInput(), { target: { value: '忠孝復興' } })
    expect(originInput()).toBeValid()
    expect(screen.queryByText('找不到這個地址')).toBeNull()
  })

  it('does not send map-filled coordinates or typed text to search on its own', async () => {
    render(<RouteForm />)
    fireEvent.change(originInput(), { target: { value: '台北車站' } })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(geocode).not.toHaveBeenCalled()
  })

  it('can search the same address again after clearing', async () => {
    useAppStore.setState({ originMarker: null, destMarker: null, originText: '', destText: '' })
    render(<RouteForm />)
    for (const q of ['台北車站', '', '台北車站']) {
      fireEvent.change(originInput(), { target: { value: q } })
      await act(async () => {
        fireEvent.keyDown(originInput(), { key: 'Enter' })
      })
    }
    expect(geocode).toHaveBeenCalledTimes(2)
  })

  it('IME confirmation Enter does not trigger a search', async () => {
    useAppStore.setState({ originMarker: null, originText: '' })
    render(<RouteForm />)
    fireEvent.change(originInput(), { target: { value: '台北' } })
    await act(async () => {
      fireEvent.keyDown(originInput(), { key: 'Enter', isComposing: true, keyCode: 229 })
    })
    expect(geocode).not.toHaveBeenCalled()
  })
})

describe('chat input (#21)', () => {
  const routeResult = {
    routes: [{ ...route([[25.01, 121.52], [25.02, 121.53]]), queueCameras: [camera()] }],
  }

  function send() {
    let reply!: (value: ChatMessageResponse) => void
    vi.mocked(postChatMessage).mockImplementationOnce(
      () => new Promise<ChatMessageResponse>((resolve) => { reply = resolve }),
    )
    render(<ChatPanel />)
    const input = screen.getByRole('textbox')
    fireEvent.change(input, { target: { value: '規劃送貨路線' } })
    fireEvent.click(screen.getByRole('button', { name: '送出' }))
    return async () => {
      await act(async () => reply({ reply: '查詢結果', suggested_actions: [], routeResult }))
      expect(screen.getByText('查詢結果')).toBeInTheDocument()
    }
  }

  it('anchors a chat route with queue evidence when no newer map action intervened', async () => {
    const reply = send()
    act(() => useAppStore.getState().setOriginText(useAppStore.getState().originText))
    await reply()
    expect(useAppStore.getState().currentRoute).toBe(routeResult)
    expect(useAppStore.getState().originMarker).toEqual([25.01, 121.52])
  })

  it.each(['empty', 'rejected'])('a newer %s route request still supersedes chat', async (outcome) => {
    const previous = { routes: [route([])] }
    useAppStore.getState().setCurrentRoute(previous)
    useAppStore.getState().setSelectedQueueCameraId('A')
    const reply = send()
    if (outcome === 'empty') vi.mocked(postRoute).mockResolvedValueOnce({ routes: [] })
    else vi.mocked(postRoute).mockRejectedValueOnce(new Error('offline'))
    render(<RouteForm />)
    await act(async () => {
      fireEvent.keyDown(originInput(), { key: 'Enter' })
    })
    expect(postRoute).toHaveBeenCalledTimes(1)
    expect(useAppStore.getState().loading).toBe(false)
    await reply()
    expect(useAppStore.getState().currentRoute).toBe(previous)
    expect(useAppStore.getState().selectedQueueCameraId).toBeNull()
    expect(useAppStore.getState().originMarker).toEqual([25.05, 121.51])
  })

  it.each([
    ['clearing', () => useAppStore.getState().setCurrentRoute(null)],
    ['picking', () => useAppStore.getState().setDestMarker([25.08, 121.55])],
    ['editing', () => useAppStore.getState().setOriginText('忠孝東路')],
    ['switching', () => useAppStore.getState().setSelectedRouteIndex(1)],
    ['new result', () => useAppStore.getState().setCurrentRoute({ routes: [route([])] })],
    ['new form request', () => { useAppStore.getState().beginRouteRequest() }],
  ] as const)('after %s, a late chat reply cannot restore old CCTV layers', async (_, change) => {
    const reply = send()
    act(change)
    const manual = useAppStore.getState()
    await reply()
    const final = useAppStore.getState()
    expect(final.currentRoute).toBe(manual.currentRoute)
    expect(final.selectedRouteIndex).toBe(manual.selectedRouteIndex)
    expect(final.originText).toBe(manual.originText)
    expect(final.destMarker).toBe(manual.destMarker)
  })

  it('puts a planned route back on the map from its reply, and sends suggested actions', async () => {
    vi.mocked(postChatMessage).mockResolvedValueOnce({
      reply: '走忠孝東路比較快', suggested_actions: ['規劃路線', '查詢停車位'], routeResult,
    })
    useAppStore.getState().setPanelTab('chat')
    render(<ChatPanel />)
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '我要從台北車站到忠孝復興' }))
    })
    expect(postChatMessage).toHaveBeenLastCalledWith('我要從台北車站到忠孝復興', expect.any(String))
    // Offering to plan makes no sense right under a planned route.
    expect(screen.queryByRole('button', { name: '規劃路線' })).toBeNull()

    act(() => useAppStore.getState().setCurrentRoute(null))
    fireEvent.click(screen.getByRole('button', { name: /^路線 1/ }))
    expect(useAppStore.getState().currentRoute).toBe(routeResult)
    expect(useAppStore.getState().panelTab).toBe('route')

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '查詢停車位' }))
    })
    expect(postChatMessage).toHaveBeenLastCalledWith('查詢停車位', expect.any(String))
    fireEvent.click(screen.getByRole('button', { name: '清除對話' }))
    expect(useAppStore.getState().messages).toEqual([])
  })

  it('IME completion Enter does not send the unfinished draft', async () => {
    render(<ChatPanel />)
    const input = screen.getByRole('textbox')
    fireEvent.change(input, { target: { value: '中文' } })
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter', isComposing: true, keyCode: 229 })
    })
    expect(postChatMessage).not.toHaveBeenCalled()
  })

  it('plain Enter sends the message', async () => {
    render(<ChatPanel />)
    const input = screen.getByRole('textbox')
    fireEvent.change(input, { target: { value: 'hello' } })
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' })
    })
    expect(postChatMessage).toHaveBeenCalledTimes(1)
  })
})

describe('route geometry (#05)', () => {
  it('draws the full polyline when present', () => {
    const r = {
      ...route([[25.0, 121.5], [25.01, 121.51]]),
      polyline: [[25.0, 121.5], [24.998, 121.505], [25.01, 121.51]] as [number, number][],
    }
    expect(routeShape(r)).toHaveLength(3)
  })

  it('falls back to node coordinates without a polyline', () => {
    expect(routeShape(route([[25.0, 121.5], [25.01, 121.51]]))).toHaveLength(2)
  })
})
