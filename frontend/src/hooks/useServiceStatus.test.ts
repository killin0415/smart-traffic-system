import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAppStore } from '../store'
import { useServiceStatus } from './useServiceStatus'

const json = (status: number) =>
  new Response('{}', { status, headers: { 'Content-Type': 'application/json' } })

const flush = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms))
const ready = () => useAppStore.getState().serviceReady

describe('useServiceStatus', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    vi.useFakeTimers()
    vi.stubGlobal('fetch', fetchMock)
    useAppStore.setState({ serviceReady: null, errorToast: null })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    fetchMock.mockReset()
    useAppStore.setState({ serviceReady: null })
  })

  it('polls while the backend is starting, then stops', async () => {
    fetchMock.mockResolvedValueOnce(json(503)).mockResolvedValue(json(200))
    renderHook(() => useServiceStatus())
    expect(ready()).toBeNull() // not checked yet

    await flush()
    expect(ready()).toBe(false)
    expect(useAppStore.getState().errorToast).toBeNull()

    await flush(3000)
    expect(ready()).toBe(true)

    await flush(30000)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/health')
  })

  it('treats an unreachable backend as not ready and stops polling on unmount', async () => {
    fetchMock.mockRejectedValue(new TypeError('network'))
    const { unmount } = renderHook(() => useServiceStatus())
    await flush()
    expect(ready()).toBe(false)

    unmount()
    await flush(30000)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})
