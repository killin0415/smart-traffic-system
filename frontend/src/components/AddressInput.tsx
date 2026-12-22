import type { RefObject } from 'react'
import type { AddressSearch } from '../hooks/useAddressSearch'
import { useAppStore } from '../store'
import type { FocusedInput } from '../store'
import { CloseIcon, SearchIcon, SpinnerIcon } from './icons'

interface Props {
  label: string
  focusKey: NonNullable<FocusedInput>
  value: [number, number] | null
  text: string
  search: AddressSearch
  inputRef: RefObject<HTMLInputElement | null>
  onTextChange(text: string): void
  onClear(): void
  /** Enter on a field whose point is already set. */
  onSubmit(): void
}

const ICON_BUTTON =
  'grid h-12 w-12 shrink-0 place-items-center rounded-[10px] hover:bg-surface-2'

/** One row of the origin/destination box; results show under the box. */
export default function AddressInput({
  label,
  focusKey,
  value,
  text,
  search,
  inputRef,
  onTextChange,
  onClear,
  onSubmit,
}: Props) {
  const setFocusedInput = useAppStore((s) => s.setFocusedInput)
  const focused = useAppStore((s) => s.focusedInput === focusKey)
  const hasRoute = useAppStore((s) => s.currentRoute !== null)
  const { canSearch, loading, notFound } = search

  return (
    <div
      className={[
        'flex h-14 items-center gap-3.5 pl-4 pr-1 max-md:h-[58px] max-md:pl-3 max-md:pr-0',
        focusKey === 'origin' ? 'rounded-t-[13px]' : 'rounded-b-[13px]',
        notFound ? 'ring-2 ring-inset ring-bad' : focused && !hasRoute ? 'bg-tint' : '',
      ].join(' ')}
    >
      {focusKey === 'origin' ? (
        <span aria-hidden className="h-[15px] w-[15px] shrink-0 rounded-full border-4 border-ink" />
      ) : (
        <span aria-hidden className="h-[15px] w-[15px] shrink-0 rounded-[3px] bg-ink" />
      )}
      <input
        ref={inputRef}
        type="text"
        value={text}
        placeholder={label}
        aria-label={label}
        aria-invalid={notFound || undefined}
        aria-describedby={notFound ? `${focusKey}-not-found` : undefined}
        enterKeyHint="search"
        onFocus={() => setFocusedInput(focusKey)}
        onChange={(e) => {
          search.reset()
          onTextChange(e.target.value)
        }}
        onKeyDown={(e) => {
          if (e.key !== 'Enter') return
          if (e.nativeEvent.isComposing || e.keyCode === 229) return
          e.preventDefault()
          if (value) onSubmit()
          else void search.search()
        }}
        className="-ml-2 h-12 min-w-0 flex-1 text-ellipsis bg-transparent pl-2.5 pr-0.5 text-base font-medium -outline-offset-[3px]"
      />
      {canSearch && !notFound && (
        <button
          type="button"
          onClick={() => void search.search()}
          disabled={loading}
          aria-label={`搜尋${label}`}
          className={`${ICON_BUTTON} text-link`}
        >
          {loading ? <SpinnerIcon /> : <SearchIcon />}
        </button>
      )}
      {(value || notFound) && (
        <button
          type="button"
          onClick={onClear}
          aria-label={`清除${label}`}
          className={`${ICON_BUTTON} text-muted ${focused || notFound ? '' : 'max-md:hidden'}`}
        >
          <CloseIcon size={18} />
        </button>
      )}
    </div>
  )
}
