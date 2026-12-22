import { useMemo } from 'react'
import { queueOverlay } from '../lib/queueOverlay'
import { useAppStore } from '../store'

export function useQueueOverlay() {
  const currentRoute = useAppStore((s) => s.currentRoute)
  const selectedRouteIndex = useAppStore((s) => s.selectedRouteIndex)
  return useMemo(
    () => queueOverlay(currentRoute, selectedRouteIndex),
    [currentRoute, selectedRouteIndex],
  )
}

/** The camera whose details are open, or null once the map no longer shows it. */
export function useSelectedCamera() {
  const { cameras } = useQueueOverlay()
  const selected = useAppStore((s) => s.selectedQueueCameraId)
  return cameras.find((camera) => camera.cameraId === selected) ?? null
}
