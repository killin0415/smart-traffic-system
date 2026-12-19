import { useAppStore } from '../store'
import { postRoute } from '../api/route'
import AddressInput from './AddressInput'

export default function RouteForm() {
  const originMarker = useAppStore((s) => s.originMarker)
  const destMarker = useAppStore((s) => s.destMarker)
  const originText = useAppStore((s) => s.originText)
  const destText = useAppStore((s) => s.destText)
  const setOriginMarker = useAppStore((s) => s.setOriginMarker)
  const setDestMarker = useAppStore((s) => s.setDestMarker)
  const setOriginText = useAppStore((s) => s.setOriginText)
  const setDestText = useAppStore((s) => s.setDestText)
  const setCurrentRoute = useAppStore((s) => s.setCurrentRoute)
  const loading = useAppStore((s) => s.loading)
  const setLoading = useAppStore((s) => s.setLoading)
  const showError = useAppStore((s) => s.showError)

  const canSubmit = originMarker !== null && destMarker !== null && !loading
  const canClear =
    !loading &&
    (originMarker !== null ||
      destMarker !== null ||
      originText.length > 0 ||
      destText.length > 0)

  function handleClear() {
    setCurrentRoute(null)
  }

  async function handleSubmit() {
    if (!originMarker || !destMarker) return
    // The exact endpoints this request is for. If either changes before the
    // response lands (new map pick, edit, clear), the response is stale and
    // must not touch the map or the markers.
    const sentOrigin = originMarker
    const sentDest = destMarker
    const isCurrent = () => {
      const s = useAppStore.getState()
      return s.originMarker === sentOrigin && s.destMarker === sentDest
    }
    setLoading(true)
    try {
      const res = await postRoute({
        originLat: sentOrigin[0],
        originLng: sentOrigin[1],
        destLat: sentDest[0],
        destLng: sentDest[1],
        topK: 3,
      })
      if (!isCurrent()) return
      if (!res.routes || res.routes.length === 0) {
        showError(res.error ?? '找不到可行路線')
        return
      }
      setCurrentRoute(res)
    } catch {
      // client.ts already showed an error toast
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className="space-y-3">
      <AddressInput
        label="起點"
        placeholder="輸入地址後按 Enter，或在地圖上點選"
        focusKey="origin"
        value={originMarker}
        text={originText}
        onTextChange={setOriginText}
        onSelect={({ lat, lng, displayName }) => setOriginMarker([lat, lng], displayName)}
      />
      <AddressInput
        label="終點"
        placeholder="輸入地址後按 Enter，或在地圖上點選"
        focusKey="dest"
        value={destMarker}
        text={destText}
        onTextChange={setDestText}
        onSelect={({ lat, lng, displayName }) => setDestMarker([lat, lng], displayName)}
      />
      <div className="flex gap-2">
        <button
          type="button"
          disabled={!canSubmit}
          onClick={handleSubmit}
          className={[
            'flex-1 rounded-md px-4 py-2 text-sm font-medium text-white',
            'bg-blue-600 hover:bg-blue-700',
            'disabled:cursor-not-allowed disabled:bg-slate-400',
          ].join(' ')}
        >
          {loading ? '規劃中…' : '規劃路線'}
        </button>
        <button
          type="button"
          disabled={!canClear}
          onClick={handleClear}
          className={[
            'rounded-md border px-3 py-2 text-sm font-medium',
            'border-slate-300 bg-white text-slate-700 hover:bg-slate-100',
            'dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700',
            'disabled:cursor-not-allowed disabled:opacity-50',
          ].join(' ')}
        >
          清除
        </button>
      </div>
    </section>
  )
}
