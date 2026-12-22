import { useEffect, useRef, useState } from 'react'
import { geocode } from '../api/geocode'
import type { GeocodeResult } from '../types/api'

/**
 * Explicit address search for one field (Enter or the search button).
 *
 * There is deliberately no search-as-you-type: the public Nominatim service
 * behind /api/v1/geocode forbids autocomplete use, and only text the user
 * typed should ever be looked up — never a label filled in from a map pick or
 * a chosen result. Results that come back after the text changed are dropped.
 */
export function useAddressSearch(text: string, hasPoint: boolean) {
  const query = text.trim()
  const [pending, setPending] = useState<string | null>(null)
  const [found, setFound] = useState<{ query: string; places: GeocodeResult[] } | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  // Typing, a map pick or clearing the field makes a running search useless.
  useEffect(() => () => abortRef.current?.abort(), [query])

  const loading = pending !== null && pending === query
  const result = !hasPoint && found?.query === query ? found.places : null

  function reset() {
    abortRef.current?.abort()
    setPending(null)
    setFound(null)
  }

  async function search() {
    if (query.length < 2 || hasPoint || loading) return
    abortRef.current?.abort()
    const ac = new AbortController()
    abortRef.current = ac
    setPending(query)
    setFound(null)
    let places: GeocodeResult[] = []
    try {
      places = await geocode(query, { limit: 5, signal: ac.signal })
    } catch {
      // Shown as "not found": the user can retry or pick the point on the map.
    }
    if (abortRef.current !== ac) return
    abortRef.current = null
    setPending(null)
    if (!ac.signal.aborted) setFound({ query, places })
  }

  return {
    canSearch: query.length >= 2 && !hasPoint,
    loading,
    places: result ?? [],
    notFound: result?.length === 0,
    search,
    reset,
  }
}

export type AddressSearch = ReturnType<typeof useAddressSearch>
