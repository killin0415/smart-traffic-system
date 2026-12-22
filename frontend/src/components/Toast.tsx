import { useEffect } from 'react'
import { useAppStore } from '../store'

const AUTO_DISMISS_MS = 3000

export default function Toast() {
  const errorToast = useAppStore((s) => s.errorToast)
  const clearError = useAppStore((s) => s.clearError)

  useEffect(() => {
    if (!errorToast) return
    const id = setTimeout(() => clearError(), AUTO_DISMISS_MS)
    return () => clearTimeout(id)
  }, [errorToast, clearError])

  if (!errorToast) return null

  return (
    <div
      role="alert"
      className="fixed bottom-4 left-1/2 z-[1000] w-max max-w-[calc(100%-2rem)] -translate-x-1/2 rounded-control bg-[#b3261e] px-5 py-3 text-base font-medium text-white shadow-panel max-md:bottom-auto max-md:top-4"
    >
      {errorToast}
    </div>
  )
}
