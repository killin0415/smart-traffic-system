import L from 'leaflet'
import type { Tone } from './queueOverlay'

/**
 * HTML for the map's signs. Only numbers and fixed text go into it, never API
 * strings. A marker's name is its `title`, so the drawing itself is hidden from
 * screen readers.
 *
 * Icons are cached because react-leaflet redraws a marker whenever its `icon`
 * is a new object.
 */
const cache = new Map<string, L.DivIcon>()

function icon(html: string, options: L.DivIconOptions): L.DivIcon {
  const key = JSON.stringify([html, options])
  let made = cache.get(key)
  if (!made) {
    made = L.divIcon({ className: 'stm-marker', ...options, html })
    cache.set(key, made)
  }
  return made
}

export function originIcon(phone: boolean) {
  const size = phone ? 20 : 26
  return icon(
    `<div role="img" aria-label="起點" class="h-full w-full rounded-full border-plate bg-white shadow-[0_0_0_3px_#fff] ${phone ? 'border-[5px]' : 'border-[6px]'}"></div>`,
    { iconSize: [size, size] },
  )
}

export function destIcon(phone: boolean) {
  const [width, height] = phone ? [30, 38] : [38, 48]
  return icon(
    `<svg role="img" aria-label="終點" width="${width}" height="${height}" viewBox="0 0 38 48">
      <path d="M5 2h28a3 3 0 0 1 3 3v26a3 3 0 0 1-3 3H25l-6 11-6-11H5a3 3 0 0 1-3-3V5a3 3 0 0 1 3-3z" fill="#17232d" stroke="#fff" stroke-width="2.5"/>
      <rect x="12" y="11" width="14" height="14" rx="2" fill="#fff"/>
    </svg>`,
    { iconSize: [width, height], iconAnchor: [width / 2, height * 0.95] },
  )
}

const SIGNS: Record<Tone, string> = {
  ok: '<circle cx="24" cy="24" r="22.5"/>',
  warn: '<path d="M24 1.5 46.5 24 24 46.5 1.5 24z"/>',
  bad: '<rect x="1.5" y="1.5" width="45" height="45" rx="9"/>',
  unknown: '<circle cx="24" cy="24" r="22.5"/>',
}

export function cameraIcon(tone: Tone, color: string, phone: boolean) {
  const size = phone ? 36 : 48
  const ink = tone === 'warn' ? '#17232d' : '#fff'
  return icon(
    `<div class="grid h-full w-full place-items-center">
      <svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 48 48" class="overflow-visible drop-shadow" stroke-linejoin="round">
        <g fill="${color}" stroke="#fff" stroke-width="3">${SIGNS[tone]}</g>
        <g fill="none" stroke="${ink}" stroke-width="2" stroke-linecap="round" transform="${phone ? 'translate(8 8) scale(1.333)' : 'translate(12 12)'}">
          <rect x="3" y="7" width="12" height="10" rx="2"/><path d="M15 11l6-3v8l-6-3z"/>
          ${tone === 'unknown' ? '<path d="M4 20 20 4"/>' : ''}
        </g>
      </svg>
    </div>`,
    { iconSize: [48, 48] },
  )
}

export function timeTagIcon(minutes: number, selected: boolean) {
  const look = selected
    ? 'border-white bg-[#12509e] text-white'
    : 'border-[#7f93a4] bg-[var(--tag)] text-[color:var(--tag-ink)]'
  // The 48px touch target is centred on the point; the visible tag is smaller.
  return icon(
    `<span aria-hidden="true" class="grid h-12 w-max -translate-x-1/2 -translate-y-1/2 place-items-center"><span class="whitespace-nowrap rounded-lg border-2 px-2.5 py-[7px] text-sm font-bold leading-none shadow-[0_1px_3px_rgb(23_35_45/0.3)] ${look}"><span class="font-num text-lg leading-none">${Math.round(minutes)}</span> 分</span></span>`,
    { className: 'stm-tag', iconSize: undefined },
  )
}

export function speedCameraIcon(limit: number) {
  const shown = limit > 0 ? Math.round(limit) : '–'
  return icon(
    `<div aria-hidden="true" class="grid h-full w-full place-items-center rounded-full border-4 border-[#c4302b] bg-white font-num text-sm font-bold leading-none text-plate">${shown}</div>`,
    { iconSize: [32, 32] },
  )
}

const PARKING_ANCHOR: L.PointTuple = [13, 13]

/** `free` is null when the live count is missing, which is not "no space". */
export function parkingIcon(free: number | null, anchor = PARKING_ANCHOR) {
  return icon(
    `<div aria-hidden="true" class="flex h-[26px] w-max items-center gap-1.5 rounded-md bg-surface pl-[3px] pr-[7px] font-num text-base font-bold leading-none text-ink shadow-pin"><span class="grid h-5 w-5 place-items-center rounded bg-route text-white">P</span>${free === null ? '–' : Math.round(free)}</div>`,
    { iconSize: undefined, iconAnchor: anchor },
  )
}
