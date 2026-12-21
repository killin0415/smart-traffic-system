import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ServiceStatusBanner from './ServiceStatusBanner'
import { useAppStore } from '../store'

const json = (status: number) =>
  new Response('{}', { status, headers: { 'Content-Type': 'application/json' } })

const flush = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms))

describe('<ServiceStatusBanner />', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    vi.useFakeTimers()
    vi.stubGlobal('fetch', fetchMock)
    useAppStore.setState({ serviceReady: null })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    fetchMock.mockReset()
  })

  it('shows while the backend is starting, then hides and stops polling', async () => {
    fetchMock.mockResolvedValueOnce(json(503)).mockResolvedValue(json(200))
    render(<ServiceStatusBanner />)
    expect(screen.queryByRole('status')).toBeNull() // not checked yet

    await flush()
    expect(screen.getByRole('status')).toHaveTextContent('後端服務初始化中')

    await flush(3000)
    expect(screen.queryByRole('status')).toBeNull()

    await flush(30000)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/health')
  })

  it('treats an unreachable backend as not ready and stops polling on unmount', async () => {
    fetchMock.mockRejectedValue(new TypeError('network'))
    const { unmount } = render(<ServiceStatusBanner />)
    await flush()
    expect(screen.getByRole('status')).toBeInTheDocument()

    unmount()
    await flush(30000)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})
