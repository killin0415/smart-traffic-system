import { useEffect } from 'react'
import { apiCall } from '../api/client'
import { useAppStore } from '../store'

const POLL_MS = 3000

/**
 * Polls the readiness endpoint until the backend (main-service, its Kafka
 * reply listeners and multiagent-service) can answer. While `serviceReady` is
 * false the plan and send buttons say so: requests sent before that would time
 * out.
 */
export function useServiceStatus() {
  const setServiceReady = useAppStore((s) => s.setServiceReady)

  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined

    async function check() {
      let ready: boolean
      try {
        await apiCall('/api/v1/health', { suppressToast: true })
        ready = true
      } catch {
        ready = false
      }
      if (cancelled) return
      setServiceReady(ready)
      if (!ready) timer = setTimeout(check, POLL_MS)
    }

    void check()
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [setServiceReady])
}
