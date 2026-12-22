import { useState } from 'react'
import { formatDuration } from '../lib/format'
import { isActive } from '../lib/queueOverlay'
import { routeTitles } from '../lib/routeLabels'
import { useAppStore } from '../store'
import type { EndpointAdjustment, RouteItem, TimeBreakdown } from '../types/api'
import RouteHeadline from './RouteHeadline'
import { ChevronIcon } from './icons'

/** The bit that has to be walked because no road reaches the chosen point. */
function WalkNote({ adjustment: { endpoint, distanceM } }: { adjustment: EndpointAdjustment }) {
  const origin = endpoint === 'origin'
  return (
    <p className="flex items-center gap-4 px-1 text-lg font-bold">
      <svg aria-hidden="true" width="72" height="40" viewBox="0 0 72 40" className="shrink-0">
        {origin
          ? <circle cx="11" cy="20" r="6" fill="none" className="stroke-ink" strokeWidth="4" />
          : <rect x="3" y="12" width="16" height="16" rx="3" className="fill-ink" />}
        <path d="M25 20h30" className="stroke-ink" strokeWidth="3" strokeDasharray="4 5" />
        <path d="M64 2v36" className="stroke-route" strokeWidth="8" strokeLinecap="round" />
      </svg>
      <span>{origin ? '上車前要走' : '下車後還有'} {distanceM} 公尺</span>
    </p>
  )
}

function TimeDetails({ route, times }: { route: RouteItem; times: TimeBreakdown }) {
  const { drivingSeconds, signalCount, signalSeconds, queueSeconds } = times
  // No working camera on the way is not the same as a measured empty road.
  const observed = queueSeconds > 0 || route.queueCameras?.some(isActive)
  const rows = [
    { name: '行駛', color: 'bg-white', seconds: drivingSeconds, value: formatDuration(drivingSeconds) },
    {
      name: `等 ${signalCount} 個號誌`, color: 'bg-signal',
      seconds: signalSeconds, value: formatDuration(signalSeconds),
    },
    {
      name: '路口回堵', color: 'bg-caution',
      seconds: queueSeconds, value: observed ? formatDuration(queueSeconds) : '無資料',
    },
  ]
  return (
    <div className="px-[18px] pb-5 pt-1">
      <div aria-hidden className="mb-3.5 flex h-2 gap-0.5">
        {rows.filter((row) => row.seconds > 0).map((row) => (
          <div key={row.name} className={row.color} style={{ flex: `${row.seconds} 1 0` }} />
        ))}
      </div>
      <dl aria-label="車程明細" className="grid grid-cols-[1fr_auto] gap-y-2.5 text-[15px]">
        {rows.map((row) => (
          <div key={row.name} className="contents">
            <dt className="flex items-center gap-2.5">
              <span aria-hidden className={`h-2.5 w-2.5 ${row.color}`} />
              {row.name}
            </dt>
            <dd className="text-right font-bold">{row.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

export default function RouteSummary() {
  const currentRoute = useAppStore((s) => s.currentRoute)
  const selectedRouteIndex = useAppStore((s) => s.selectedRouteIndex)
  const setSelectedRouteIndex = useAppStore((s) => s.setSelectedRouteIndex)
  const routeRevision = useAppStore((s) => s.routeRevision)
  // Details belong to one choice: another route or a new result closes them.
  const [openRevision, setOpenRevision] = useState<number | null>(null)

  if (!currentRoute || currentRoute.routes.length === 0) return null

  const { routes, endpointAdjustments = [] } = currentRoute
  const selected = Math.min(Math.max(0, selectedRouteIndex), routes.length - 1)
  const titles = routeTitles(routes)

  return (
    <section aria-label="路線資訊" className="flex flex-col gap-5 max-md:gap-3.5">
      {(endpointAdjustments ?? []).map((adjustment) => (
        <WalkNote key={adjustment.endpoint} adjustment={adjustment} />
      ))}
      <div className="flex flex-col gap-2 max-md:gap-1.5">
        {routes.map((route, i) => {
          const on = i === selected
          const times = on ? route.timeBreakdown : null
          const open = times != null && openRevision === routeRevision
          const jammed = (route.queueDelayMin ?? 0) > 0
          return (
            <div key={i} className={`rounded-control ${on ? 'bg-sign text-white' : ''}`}>
              <button
                type="button"
                aria-label={`${titles[i]}，${Math.round(route.estimatedTimeMin)} 分鐘，${route.distanceKm.toFixed(1)} 公里${jammed ? '，有回堵' : ''}`}
                aria-pressed={on}
                aria-expanded={times ? open : undefined}
                onClick={() => {
                  if (!on) setSelectedRouteIndex(i)
                  else if (times) setOpenRevision(open ? null : routeRevision)
                }}
                className="flex min-h-[84px] w-full items-center gap-3 rounded-control py-3 pl-[18px] pr-3.5 text-left max-md:min-h-20 max-md:py-2.5 max-md:pr-[18px]"
              >
                <RouteHeadline route={route} title={titles[i]} selected={on} />
                {times && <ChevronIcon to={open ? 'up' : 'down'} className="max-md:hidden" />}
              </button>
              {open && <TimeDetails route={route} times={times} />}
            </div>
          )
        })}
      </div>
    </section>
  )
}
