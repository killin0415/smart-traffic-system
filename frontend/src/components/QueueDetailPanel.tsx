import { useEffect, useState } from 'react'
import {
  cameraSeconds, cameraStatus, formatSeconds, isActive, queueOverlay, queueStatus, sameApproach,
} from '../lib/queueOverlay'
import { useAppStore } from '../store'
import type { QueueCamera, QueueCycle } from '../types/api'

const taipeiClock = new Intl.DateTimeFormat('zh-TW', {
  timeZone: 'Asia/Taipei', hourCycle: 'h23',
  hour: '2-digit', minute: '2-digit', second: '2-digit',
})

function Clock({ utc }: { utc: string }) {
  const date = new Date(utc)
  return Number.isNaN(date.getTime()) ? null : (
    <time dateTime={utc} title={utc}>{taipeiClock.format(date)}</time>
  )
}

function DecisionStill({ camera }: { camera: QueueCamera }) {
  const [failed, setFailed] = useState(false)
  const { cameraId, name, snapshotUrl, observedAt } = camera
  const valid = observedAt && snapshotUrl === `/cctv/cameras/${cameraId}/snapshot.jpg` &&
    !/^(?:\.{1,2})$|[\s/\\?#%]/.test(cameraId)
  if (!valid || failed) {
    return (
      <p role="status" className="bg-slate-100 px-4 py-5 text-center text-sm dark:bg-slate-900">
        {failed ? '該次判讀畫面已無法取得，請重新查詢路線' : '暫無判讀畫面'}
      </p>
    )
  }

  return (
    <img
      className="max-h-56 w-full bg-slate-950 object-contain"
      src={`${snapshotUrl}?observedAt=${encodeURIComponent(observedAt)}`}
      alt={`${name}綠燈結束時的去識別化判讀畫面`}
      onError={() => setFailed(true)}
    />
  )
}

function CycleTable({ cycles }: { cycles: QueueCycle[] }) {
  if (!cycles.length) return null
  return (
    <table className="w-full text-right text-sm tabular-nums">
      <caption className="sr-only">最近綠燈週期（臺北時間）</caption>
      <thead className="text-xs text-slate-600 dark:text-slate-300">
        <tr>
          <th className="pb-1 text-left" scope="col">綠燈開始</th>
          <th className="pb-1" scope="col">排隊（輛）</th>
          <th className="pb-1" scope="col">剩餘（輛）</th>
          <th className="pb-1" scope="col">結果</th>
        </tr>
      </thead>
      <tbody>
        {cycles.map((cycle) => (
          <tr key={cycle.greenStart} className="border-t border-slate-200 dark:border-slate-700">
            <th scope="row" className="py-1.5 text-left font-medium"><Clock utc={cycle.greenStart} /></th>
            <td>{cycle.queuedAtGreenStart}</td>
            <td>{cycle.remainingAtGreenEnd}</td>
            <td className={cycle.uncleared ? 'font-medium text-red-700 dark:text-red-300' : ''}>
              {cycle.uncleared ? '未消散' : '已消散'}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function contribution(visits: QueueCamera[], delayed: QueueCamera[], scope: string) {
  const seconds = visits.reduce((total, camera) => total + cameraSeconds(camera), 0)
  if (!seconds && visits.some((camera) => delayed.some((c) =>
    c.cameraId !== camera.cameraId && sameApproach(c, camera)
  ))) {
    return `${scope ? scope + '：' : ''}同路段採用其他鏡頭，未重複加時`
  }
  return `${scope}此鏡頭加時 ${formatSeconds(seconds)}`
}

export default function QueueDetailPanel() {
  const current = useAppStore((s) => s.currentRoute)
  const index = useAppStore((s) => s.selectedRouteIndex)
  const selected = useAppStore((s) => s.selectedQueueCameraId)
  const select = useAppStore((s) => s.setSelectedQueueCameraId)
  const { route, cameras, delayed } = queueOverlay(current, index)
  const camera = cameras.find((c) => c.cameraId === selected)

  useEffect(() => {
    if (!camera) return
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') select(null)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [camera, select])

  if (!camera || !current) return null
  const { label, color } = cameraStatus(camera)
  const inactive = !isActive(camera)
  const others = cameras.filter((c) => c.cameraId !== selected && (
    sameApproach(c, camera) ||
    (c.latitude === camera.latitude && c.longitude === camera.longitude)
  ))
  const otherDelay = delayed.some((c) => c.cameraId !== selected && sameApproach(c, camera))
  // Markers are unique by camera, but the same camera can contribute on
  // multiple approaches and a detour can revisit an approach.
  const chosen = route?.queueCameras?.filter((c) => c.cameraId === selected) ?? []
  const comparison = current.queueBaseline
  const original = comparison?.queueCameras?.filter((c) => c.cameraId === selected) ?? []
  const split = chosen.length > 0 && original.length > 0 && (
    chosen.length !== original.length || chosen.some((c, i) =>
      !sameApproach(c, original[i]) || cameraSeconds(c) !== cameraSeconds(original[i])
    )
  )
  const detailed = !!current.routes[0].timeBreakdown
  const included = detailed ? '含 CCTV' : '含回堵'
  const minutes = (value: number) => detailed ? value.toFixed(2) : Math.round(value)

  return (
    <aside
      aria-label="路口回堵詳情"
      className="absolute inset-x-2 bottom-5 z-10 max-h-[calc(100%-2rem)] overflow-y-auto overscroll-contain rounded-lg bg-white text-slate-900 shadow-xl ring-1 ring-slate-950/15 dark:bg-slate-800 dark:text-slate-100 sm:left-auto sm:right-3 sm:w-[22rem]"
    >
      <header className="sticky top-0 flex items-start justify-between gap-2 bg-inherit px-4 py-3">
        <div>
          <h2 className="break-words font-semibold">{camera.name}</h2>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
            <span className="flex items-center gap-1.5">
              <span aria-hidden className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: color }} />
              {label}
            </span>
            {!inactive && camera.trafficLevel && (
              <span>{camera.state === 'clear' ? '已消散' : queueStatus[camera.state].label}</span>
            )}
            <span className="text-xs tabular-nums text-slate-600 dark:text-slate-300">
              最後判讀 <Clock utc={camera.observedAt} />
            </span>
          </div>
          {!inactive && camera.trafficLevel && (
            <div className="mt-1 text-xs font-medium tabular-nums">
              {chosen.length > 0 && <p>{contribution(chosen, delayed, split ? '所選路線' : '')}</p>}
              {(split || !chosen.length) && <p>{contribution(original, delayed, '原路線')}</p>}
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={() => select(null)}
          aria-label="關閉回堵詳情"
          className="-mr-1 grid h-9 w-9 shrink-0 place-items-center rounded-md text-xl hover:bg-slate-100 focus-visible:ring-2 focus-visible:ring-blue-500 dark:hover:bg-slate-700"
        >
          <span aria-hidden>×</span>
        </button>
      </header>

      {inactive ? (
        <p className="px-4 pb-3 text-sm">
          {label}{otherDelay ? '，僅排除此攝影機，同路段仍有其他鏡頭加時' : '，不計此鏡頭加時，仍計行駛時間與號誌停等'}
        </p>
      ) : (
        <>
          <DecisionStill key={camera.cameraId + ':' + camera.observedAt} camera={camera} />
          {camera.cycles.length > 0 && (
            <div className="px-4 py-3"><CycleTable cycles={camera.cycles} /></div>
          )}
        </>
      )}

      {comparison && (
        <div className="bg-slate-100 px-4 py-3 dark:bg-slate-900">
          <p className="text-sm font-semibold tabular-nums">
            {comparison.rerouted
              ? `原路線（${included}）${minutes(comparison.estimatedTimeMin)} 分鐘 → 建議路線 ${minutes(current.routes[0].estimatedTimeMin)} 分鐘`
              : `未達改道門檻（原路線${included} ${minutes(comparison.estimatedTimeMin)} 分鐘）`}
          </p>
          <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
            車程差僅供比較路線，不代表實際可節省的時間
          </p>
        </div>
      )}
      {others.map((other) => (
        <button
          key={other.cameraId}
          type="button"
          className="block w-full px-4 py-2 text-left text-sm text-blue-700 hover:underline dark:text-blue-300"
          onClick={() => select(other.cameraId)}
        >
          查看同路口鏡頭：{other.name}
        </button>
      ))}
    </aside>
  )
}
