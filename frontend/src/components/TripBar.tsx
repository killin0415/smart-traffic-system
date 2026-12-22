import { shortPlace } from '../lib/format'
import { useAppStore } from '../store'
import { ArrowRightIcon, ChevronIcon } from './icons'

/** Phone only: the planned trip, floating over the map. Tapping it edits the ends. */
export default function TripBar({ onEdit }: { onEdit(): void }) {
  const origin = shortPlace(useAppStore((s) => s.originText))
  const dest = shortPlace(useAppStore((s) => s.destText))

  return (
    <button
      type="button"
      onClick={onEdit}
      aria-label={`返回修改起點和終點，目前從${origin}到${dest}`}
      className="absolute inset-x-4 top-14 z-10 flex h-14 items-center gap-2.5 rounded-control bg-surface pl-3 pr-4 text-left text-base font-medium shadow-panel md:hidden"
    >
      <ChevronIcon to="left" size={24} />
      <span className="truncate">{origin}</span>
      <ArrowRightIcon size={18} className="text-muted" />
      <span className="truncate">{dest}</span>
    </button>
  )
}
