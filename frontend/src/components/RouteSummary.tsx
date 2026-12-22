import { formatSeconds, isActive } from '../lib/queueOverlay'
import { useAppStore } from '../store'
import type { RouteItem } from '../types/api'

function TimeDetails({ route }: { route: RouteItem }) {
  const times = route.timeBreakdown
  if (!times) return null
  const { drivingSeconds, signalCount, signalSeconds, queueSeconds } = times
  const signalDetail = signalCount > 0
    ? `${signalCount} 個 × ${Number((signalSeconds / signalCount).toFixed(2))} 秒 = ${signalSeconds} 秒`
    : '0 個'
  const cameraDetail = queueSeconds > 0 || route.queueCameras?.some(isActive)
    ? formatSeconds(queueSeconds)
    : '沿線無有效判讀'

  return (
    <dl
      aria-label="車程明細"
      className="mt-3 grid grid-cols-[1fr_auto] items-baseline gap-x-2 gap-y-1.5 border-y border-slate-200 py-2 text-xs tabular-nums dark:border-slate-700"
    >
      <dt>行駛</dt>
      <dd className="text-right font-medium">{(drivingSeconds / 60).toFixed(2)} 分鐘</dd>
      <dt>
        號誌停等
        <span className="ml-1.5 inline-block text-slate-500 dark:text-slate-400">{signalDetail}</span>
      </dt>
      <dd className="text-right font-medium">{(signalSeconds / 60).toFixed(2)} 分鐘</dd>
      <dt>
        CCTV 加時
        <span className="ml-1.5 inline-block text-slate-500 dark:text-slate-400">{cameraDetail}</span>
      </dt>
      <dd className="text-right font-medium">{(queueSeconds / 60).toFixed(2)} 分鐘</dd>
    </dl>
  )
}

export default function RouteSummary() {
  const currentRoute = useAppStore((s) => s.currentRoute)
  const selectedRouteIndex = useAppStore((s) => s.selectedRouteIndex)
  const setSelectedRouteIndex = useAppStore((s) => s.setSelectedRouteIndex)

  if (!currentRoute || currentRoute.routes.length === 0) {
    return null
  }

  const safeIndex = Math.min(
    Math.max(0, selectedRouteIndex),
    currentRoute.routes.length - 1,
  )
  const route = currentRoute.routes[safeIndex]
  const distanceKm = route.distanceKm.toFixed(1)
  const timeMin = route.timeBreakdown ? route.estimatedTimeMin.toFixed(2) : Math.round(route.estimatedTimeMin)
  const delay = route.queueDelayMin ?? 0

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-3 shadow-sm dark:border-slate-700 dark:bg-slate-800">
      <h3 className="mb-2 text-sm font-semibold text-slate-700 dark:text-slate-200">
        路線資訊
      </h3>

      {currentRoute.routes.length > 1 && (
        <div className="mb-3 flex gap-1">
          {currentRoute.routes.map((_, i) => (
            <button
              key={i}
              type="button"
              onClick={() => setSelectedRouteIndex(i)}
              className={[
                'flex-1 rounded-md px-2 py-1 text-xs',
                i === safeIndex
                  ? 'bg-blue-600 text-white'
                  : 'bg-slate-100 text-slate-700 hover:bg-slate-200 dark:bg-slate-700 dark:text-slate-200 dark:hover:bg-slate-600',
              ].join(' ')}
            >
              路線 {i + 1}
            </button>
          ))}
        </div>
      )}

      {currentRoute.endpointAdjustments?.map(({ endpoint, distanceM }) => (
        <p
          key={endpoint}
          className="mb-3 rounded-md bg-amber-50 px-2 py-1.5 text-xs text-amber-900 dark:bg-amber-950 dark:text-amber-200"
        >
          {`${endpoint === 'origin' ? '起點' : '終點'}無法直接開車到達，已改到最近可到達的道路（約 ${distanceM} 公尺外）。`}
        </p>
      ))}

      <dl className="grid grid-cols-2 gap-2 text-sm">
        <div>
          <dt className="text-xs text-slate-500 dark:text-slate-400">距離</dt>
          <dd className="font-semibold">{distanceKm} km</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-500 dark:text-slate-400">預估時間</dt>
          <dd className="font-semibold">{timeMin} 分鐘</dd>
          {!route.timeBreakdown && delay > 0 && (
            <dd className="mt-0.5 text-xs font-medium text-red-700 dark:text-red-300">
              含路口回堵 +{formatSeconds(delay * 60)}
            </dd>
          )}
        </div>
        <div>
          <dt className="text-xs text-slate-500 dark:text-slate-400">測速照相</dt>
          <dd className="font-semibold">{route.speedCameras.length} 處</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-500 dark:text-slate-400">建議停車場</dt>
          <dd className="font-semibold">
            {route.parkingStatus === 'unavailable'
              ? '即時資料暫缺'
              : `${route.parkingSuggestions.length} 處`}
          </dd>
        </div>
      </dl>

      <TimeDetails route={route} />

      {route.roadNames.length > 0 && (
        <div className="mt-3 text-xs text-slate-500 dark:text-slate-400">
          途經：{route.roadNames.slice(0, 5).join('、')}
          {route.roadNames.length > 5 ? ' …' : ''}
        </div>
      )}

      {route.parkingSuggestions.length > 0 && (
        <ul className="mt-3 space-y-1 text-xs">
          {route.parkingSuggestions.map((p, i) => (
            <li
              key={p.id ?? i}
              className="flex items-start justify-between gap-2"
            >
              <span className="text-slate-700 dark:text-slate-200">
                {p.name ?? '停車場'}
              </span>
              <span className="shrink-0 text-slate-500 dark:text-slate-400">
                {p.availableCar} 位 · {Math.round(p.distanceM)} m
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
