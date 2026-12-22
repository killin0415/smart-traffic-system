import { useRef, useState } from 'react'
import { postRoute } from '../api/route'
import { useAddressSearch } from '../hooks/useAddressSearch'
import type { AddressSearch } from '../hooks/useAddressSearch'
import { shortPlace } from '../lib/format'
import { useAppStore } from '../store'
import type { FocusedInput } from '../store'
import AddressInput from './AddressInput'
import { PlaceIcon, SpinnerIcon } from './icons'

type End = NonNullable<FocusedInput>

const PRIMARY_BUTTON =
  'flex h-14 items-center justify-center gap-2.5 rounded-control bg-sign text-[17px] font-bold text-white disabled:cursor-not-allowed'

/**
 * Which end to change when no road joins the two points, or null when the
 * request failed for another reason (multiagent-service: "no path found…",
 * "origin is outside…", "could not snap…" against "routing failed: timed out").
 */
function unreachableEnd(error: string | null | undefined): End | null {
  if (error && !/no path found|outside the|could not snap/.test(error)) return null
  return /^origin |snap origin/.test(error ?? '') ? 'origin' : 'dest'
}

function SearchResults({ focusKey, search, onSelect }: {
  focusKey: End
  search: AddressSearch
  onSelect(point: [number, number], label: string): void
}) {
  if (search.notFound) {
    return (
      <p
        id={`${focusKey}-not-found`}
        role="status"
        className="-mt-2.5 text-base font-medium text-bad max-md:-mt-1"
      >
        找不到這個地址
      </p>
    )
  }
  if (search.places.length === 0) return null
  return (
    <ul className="-mt-3 max-md:mt-0">
      {search.places.map(({ latitude, longitude, displayName }, i) => {
        const name = shortPlace(displayName)
        return (
          <li key={`${latitude}-${longitude}-${i}`}>
            <button
              type="button"
              onClick={() => onSelect([latitude, longitude], name)}
              className="flex min-h-14 w-full items-center gap-3.5 rounded-xl px-3.5 py-2 text-left hover:bg-surface-2 max-md:gap-3 max-md:px-3"
            >
              <PlaceIcon className="text-muted" />
              <span className="min-w-0">
                <span className="block text-base">{name}</span>
                {/* Tells apart places that share a name. */}
                {name !== displayName && (
                  <span className="block truncate text-sm text-muted">{displayName}</span>
                )}
              </span>
            </button>
          </li>
        )
      })}
    </ul>
  )
}

export default function RouteForm() {
  const originMarker = useAppStore((s) => s.originMarker)
  const destMarker = useAppStore((s) => s.destMarker)
  const originText = useAppStore((s) => s.originText)
  const destText = useAppStore((s) => s.destText)
  const setOriginMarker = useAppStore((s) => s.setOriginMarker)
  const setDestMarker = useAppStore((s) => s.setDestMarker)
  const setOriginText = useAppStore((s) => s.setOriginText)
  const setDestText = useAppStore((s) => s.setDestText)
  const hasRoute = useAppStore((s) => s.currentRoute !== null)
  const setCurrentRoute = useAppStore((s) => s.setCurrentRoute)
  const routeRevision = useAppStore((s) => s.routeRevision)
  const loading = useAppStore((s) => s.loading)
  const starting = useAppStore((s) => s.serviceReady === false)
  const beginRouteRequest = useAppStore((s) => s.beginRouteRequest)
  const finishRouteRequest = useAppStore((s) => s.finishRouteRequest)
  const showError = useAppStore((s) => s.showError)

  const originInput = useRef<HTMLInputElement>(null)
  const destInput = useRef<HTMLInputElement>(null)
  const originSearch = useAddressSearch(originText, originMarker !== null)
  const destSearch = useAddressSearch(destText, destMarker !== null)
  // Any later edit or route moves the revision on, which retires the message.
  const [failure, setFailure] = useState<{ revision: number; end: End } | null>(null)
  const failedEnd = failure?.revision === routeRevision ? failure.end : null

  function clearOrigin() {
    originSearch.reset()
    setOriginMarker(null)
    originInput.current?.focus()
  }

  function clearDest() {
    destSearch.reset()
    setDestMarker(null)
    destInput.current?.focus()
  }

  async function handleSubmit() {
    if (loading || starting) return
    if (!originMarker || !destMarker) {
      ;(originMarker ? destInput : originInput).current?.focus()
      return
    }
    const sentRevision = beginRouteRequest()
    try {
      const res = await postRoute({
        originLat: originMarker[0],
        originLng: originMarker[1],
        destLat: destMarker[0],
        destLng: destMarker[1],
        topK: 3,
      })
      if (useAppStore.getState().routeRevision !== sentRevision) return
      if (!res.routes || res.routes.length === 0) {
        const end = unreachableEnd(res.error)
        if (end) setFailure({ revision: sentRevision, end })
        else showError(res.error ?? '找不到可行路線')
        return
      }
      setCurrentRoute(res)
    } catch {
      // client.ts already showed an error toast
    } finally {
      finishRouteRequest()
    }
  }

  const listing = originSearch.places.length > 0 || destSearch.places.length > 0

  return (
    <section aria-label="起點與終點" className="flex flex-col gap-5 max-md:gap-3.5">
      <div className="rounded-control border border-field">
        <AddressInput
          label="起點"
          focusKey="origin"
          value={originMarker}
          text={originText}
          search={originSearch}
          inputRef={originInput}
          onTextChange={setOriginText}
          onClear={clearOrigin}
          onSubmit={() => void handleSubmit()}
        />
        <div className="ml-[46px] h-px bg-line max-md:ml-9" />
        <AddressInput
          label="終點"
          focusKey="dest"
          value={destMarker}
          text={destText}
          search={destSearch}
          inputRef={destInput}
          onTextChange={setDestText}
          onClear={clearDest}
          onSubmit={() => void handleSubmit()}
        />
      </div>

      <SearchResults focusKey="origin" search={originSearch} onSelect={setOriginMarker} />
      <SearchResults focusKey="dest" search={destSearch} onSelect={setDestMarker} />

      {failedEnd ? (
        <div role="alert" className="flex flex-col gap-4">
          <strong className="text-lg font-bold">這兩點之間開不過去</strong>
          <button
            type="button"
            onClick={failedEnd === 'origin' ? clearOrigin : clearDest}
            className={PRIMARY_BUTTON}
          >
            換個{failedEnd === 'origin' ? '起點' : '終點'}
          </button>
        </div>
      ) : (!hasRoute || loading) && (
        <button
          type="button"
          onClick={() => void handleSubmit()}
          disabled={loading || starting}
          className={`${PRIMARY_BUTTON} ${listing ? 'max-md:hidden' : ''}`}
        >
          {(loading || starting) && <SpinnerIcon />}
          {starting ? '啟動中' : loading ? '規劃中' : '規劃路線'}
        </button>
      )}
    </section>
  )
}
