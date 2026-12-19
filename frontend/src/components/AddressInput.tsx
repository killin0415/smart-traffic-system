import { useEffect, useRef, useState } from 'react'
import { geocode } from '../api/geocode'
import { useAppStore } from '../store'
import type { FocusedInput } from '../store'
import type { GeocodeResult } from '../types/api'

interface Props {
  label: string
  placeholder?: string
  focusKey: NonNullable<FocusedInput>
  value: [number, number] | null
  text: string
  onTextChange(text: string): void
  onSelect(result: { lat: number; lng: number; displayName: string }): void
}

/**
 * Address field with an explicit search (Enter or the 搜尋 button).
 *
 * There is deliberately no search-as-you-type: the public Nominatim service
 * behind /api/v1/geocode forbids autocomplete use, and only text the user
 * typed should ever be looked up — never a label filled in from a map pick or
 * a chosen result. Results that come back after the text changed are dropped.
 */
export default function AddressInput({
  label,
  placeholder,
  focusKey,
  value,
  text,
  onTextChange,
  onSelect,
}: Props) {
  const setFocusedInput = useAppStore((s) => s.setFocusedInput)
  const focusedInput = useAppStore((s) => s.focusedInput)
  const [suggestions, setSuggestions] = useState<GeocodeResult[]>([])
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [notFound, setNotFound] = useState(false)
  const wrapperRef = useRef<HTMLDivElement | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const inflightQueryRef = useRef<string | null>(null)

  // Text changed while a search was running (typing, map pick, clear):
  // its results no longer match the field, so abort it.
  useEffect(() => {
    const inflight = inflightQueryRef.current
    if (inflight !== null && text.trim() !== inflight) {
      abortRef.current?.abort()
    }
  }, [text])

  useEffect(() => {
    function onDocClick(ev: MouseEvent) {
      if (
        wrapperRef.current &&
        !wrapperRef.current.contains(ev.target as Node)
      ) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', onDocClick)
    return () => {
      document.removeEventListener('mousedown', onDocClick)
      abortRef.current?.abort()
    }
  }, [])

  const query = text.trim()
  const canSearch = query.length >= 2 && value === null && !loading

  async function search() {
    if (!canSearch) return
    abortRef.current?.abort()
    const ac = new AbortController()
    abortRef.current = ac
    inflightQueryRef.current = query
    setLoading(true)
    setNotFound(false)
    try {
      const results = await geocode(query, { limit: 5, signal: ac.signal })
      if (ac.signal.aborted) return
      setSuggestions(results)
      setOpen(results.length > 0)
      setNotFound(results.length === 0)
    } catch {
      if (!ac.signal.aborted) {
        setSuggestions([])
        setNotFound(true)
      }
    } finally {
      if (abortRef.current === ac) {
        abortRef.current = null
        inflightQueryRef.current = null
        setLoading(false)
      }
    }
  }

  function cancelPending() {
    abortRef.current?.abort()
    abortRef.current = null
    inflightQueryRef.current = null
    setLoading(false)
  }

  const isFocused = focusedInput === focusKey

  return (
    <div ref={wrapperRef} className="relative">
      <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
        {label}
      </label>
      <div className="flex gap-2">
        <input
          type="text"
          value={text}
          placeholder={placeholder}
          aria-label={label}
          onFocus={() => setFocusedInput(focusKey)}
          onChange={(e) => {
            cancelPending()
            onTextChange(e.target.value)
            setSuggestions([])
            setOpen(false)
            setNotFound(false)
          }}
          onKeyDown={(e) => {
            if (e.key !== 'Enter') return
            if (e.nativeEvent.isComposing || e.keyCode === 229) return
            e.preventDefault()
            void search()
          }}
          className={[
            'w-full rounded-md border px-3 py-2 text-sm',
            'bg-white dark:bg-slate-800',
            'border-slate-300 dark:border-slate-700',
            'focus:outline-none focus:ring-2',
            isFocused ? 'ring-2 ring-blue-500' : '',
          ].join(' ')}
        />
        <button
          type="button"
          onClick={() => void search()}
          disabled={!canSearch}
          aria-label={`搜尋${label}`}
          className={[
            'shrink-0 rounded-md border px-2 py-1 text-xs',
            'border-slate-300 bg-white text-slate-700 hover:bg-slate-100',
            'dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700',
            'disabled:cursor-not-allowed disabled:opacity-50',
          ].join(' ')}
        >
          {loading ? '⋯' : '搜尋'}
        </button>
      </div>
      {value && (
        <div className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
          {value[0].toFixed(5)}, {value[1].toFixed(5)}
        </div>
      )}
      {!value && notFound && (
        <div className="mt-1 text-[11px] text-amber-600 dark:text-amber-400">
          找不到符合的地址，請換個關鍵字或在地圖上點選
        </div>
      )}
      {open && suggestions.length > 0 && (
        <ul className="absolute z-10 mt-1 max-h-56 w-full overflow-auto rounded-md border border-slate-200 bg-white shadow-lg dark:border-slate-700 dark:bg-slate-800">
          {suggestions.map((s, i) => (
            <li key={`${s.latitude}-${s.longitude}-${i}`}>
              <button
                type="button"
                onClick={() => {
                  onSelect({
                    lat: s.latitude,
                    lng: s.longitude,
                    displayName: s.displayName,
                  })
                  setSuggestions([])
                  setOpen(false)
                }}
                className="block w-full px-3 py-2 text-left text-sm hover:bg-slate-100 dark:hover:bg-slate-700"
              >
                {s.displayName}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
