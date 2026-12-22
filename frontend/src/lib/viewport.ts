import { useSyncExternalStore } from 'react'

/** Below Tailwind's `md`, the panel is a bottom sheet instead of a card. */
const PHONE = '(max-width: 767.98px)'

export function isPhone(): boolean {
  return window.matchMedia(PHONE).matches
}

export function prefersReducedMotion(): boolean {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

function subscribe(onChange: () => void) {
  const query = window.matchMedia(PHONE)
  query.addEventListener('change', onChange)
  return () => query.removeEventListener('change', onChange)
}

export function useIsPhone(): boolean {
  return useSyncExternalStore(subscribe, isPhone)
}
