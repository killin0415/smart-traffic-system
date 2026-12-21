import { useEffect } from 'react'
import { apiCall } from '../api/client'
import { useAppStore } from '../store'

const POLL_MS = 3000

/**
 * Polls the readiness endpoint until the backend (main-service, its Kafka
 * reply listeners and multiagent-service) can answer, and shows a banner
 * while it is still starting — requests sent before that would time out.
 */
export default function ServiceStatusBanner() {
  const serviceReady = useAppStore((s) => s.serviceReady)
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

  if (serviceReady !== false) return null
  return (
    <div
      role="status"
      className="border-b border-amber-200 bg-amber-50 px-4 py-1.5 text-xs text-amber-800 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200"
    >
      後端服務初始化中（載入路網、連接訊息佇列），請稍候…
    </div>
  )
}
