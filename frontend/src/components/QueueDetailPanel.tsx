import { useEffect, useState } from 'react'
import { useQueueOverlay, useSelectedCamera } from '../hooks/useQueueOverlay'
import { durationParts, formatDuration } from '../lib/format'
import {
  cameraHeadline, cameraSeconds, cameraStatus, isActive, queueStatus, sameApproach,
} from '../lib/queueOverlay'
import type { Tone } from '../lib/queueOverlay'
import { useAppStore } from '../store'
import type { QueueCamera, QueueCycle } from '../types/api'
import { CloseIcon } from './icons'

const taipeiClock = new Intl.DateTimeFormat('zh-TW', {
  timeZone: 'Asia/Taipei', hourCycle: 'h23',
  hour: '2-digit', minute: '2-digit', second: '2-digit',
})

const TONE_TEXT: Record<Tone, string> = {
  ok: 'text-ok', warn: 'text-warn', bad: 'text-bad', unknown: 'text-muted',
}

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
  return (
    <div className="grid aspect-[16/10] w-full place-items-center overflow-hidden bg-screen text-sm text-screen-ink max-md:aspect-video max-md:rounded-xl">
      {!valid || failed ? (
        <p role="status" className="max-w-[16em] text-center">
          {failed ? '該次判讀畫面已無法取得，請重新查詢路線' : '暫無判讀畫面'}
        </p>
      ) : (
        <img
          className="h-full w-full object-contain"
          src={`${snapshotUrl}?observedAt=${encodeURIComponent(observedAt)}`}
          alt={`${name}綠燈結束時的去識別化判讀畫面`}
          onError={() => setFailed(true)}
        />
      )}
    </div>
  )
}

function CycleTable({ cycles }: { cycles: QueueCycle[] }) {
  if (!cycles.length) return null
  const head = 'pb-2 text-sm font-medium text-muted'
  const cell = 'border-t border-line py-3'
  return (
    <table className="mt-5 w-full table-fixed text-right text-[15px] max-md:mt-4">
      <caption className="sr-only">最近綠燈週期（臺北時間）</caption>
      <thead>
        <tr>
          <th scope="col" className={`w-2/5 text-left ${head}`}>綠燈</th>
          <th scope="col" className={head}>排隊</th>
          <th scope="col" className={head}>沒過</th>
        </tr>
      </thead>
      <tbody>
        {cycles.map((cycle) => (
          <tr key={cycle.greenStart}>
            <th scope="row" className={`text-left font-medium ${cell}`}><Clock utc={cycle.greenStart} /></th>
            <td className={cell}>{cycle.queuedAtGreenStart} 輛</td>
            <td className={`${cell} ${cycle.uncleared ? 'font-bold text-bad' : ''}`}>
              {cycle.remainingAtGreenEnd} 輛
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function totalSeconds(visits: QueueCamera[]) {
  return visits.reduce((total, camera) => total + cameraSeconds(camera), 0)
}

/** Why this camera adds nothing here: another one already covers the road. */
function coveredByAnother(visits: QueueCamera[], delayed: QueueCamera[]) {
  return totalSeconds(visits) === 0 && visits.some((camera) => delayed.some((c) =>
    c.cameraId !== camera.cameraId && sameApproach(c, camera)
  ))
}

function Delay({ seconds }: { seconds: number }) {
  if (seconds <= 0) return null
  return (
    <span className="shrink-0 text-base font-bold">
      {seconds < 0.5 ? formatDuration(seconds) : durationParts(seconds).map(([value, unit], i) => (
        <span key={unit}>
          <span className="font-num text-[40px] leading-none">{i === 0 ? '+' : ' '}{value}</span> {unit}
        </span>
      ))}
    </span>
  )
}

export default function QueueDetailPanel() {
  const current = useAppStore((s) => s.currentRoute)
  const select = useAppStore((s) => s.setSelectedQueueCameraId)
  const { route, cameras, delayed } = useQueueOverlay()
  const camera = useSelectedCamera()

  useEffect(() => {
    if (!camera) return
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') select(null)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [camera, select])

  if (!camera || !current) return null
  const selected = camera.cameraId
  const active = isActive(camera)
  const others = cameras.filter((c) => c.cameraId !== selected && (
    sameApproach(c, camera) ||
    (c.latitude === camera.latitude && c.longitude === camera.longitude)
  ))
  // Markers are unique by camera, but the same camera can contribute on
  // multiple approaches and a detour can revisit an approach.
  const chosen = route?.queueCameras?.filter((c) => c.cameraId === selected) ?? []
  const original = current.queueBaseline?.queueCameras?.filter((c) => c.cameraId === selected) ?? []
  const split = chosen.length > 0 && original.length > 0 && (
    chosen.length !== original.length || chosen.some((c, i) =>
      !sameApproach(c, original[i]) || cameraSeconds(c) !== cameraSeconds(original[i])
    )
  )
  const visits = chosen.length > 0 ? chosen : original
  // One number is enough unless the two routes meet this camera differently.
  const notes = split
    ? [['所選路線', chosen] as const, ['原路線', original] as const].map(([name, list]) =>
        `${name}：${coveredByAnother(list, delayed) ? '已由其他鏡頭計入' : `加 ${formatDuration(totalSeconds(list))}`}`)
    : coveredByAnother(visits, delayed) ? ['同路段已由其他鏡頭計入'] : []

  return (
    <aside
      aria-label="路口回堵詳情"
      className="z-10 overflow-y-auto overscroll-contain bg-surface max-md:relative max-md:-mt-4 max-md:max-h-[58%] max-md:shrink-0 max-md:rounded-t-2xl max-md:px-4 max-md:py-5 max-md:shadow-sheet md:absolute md:right-5 md:top-5 md:max-h-[calc(100%-40px)] md:w-[344px] md:rounded-2xl md:shadow-panel"
    >
      <div className="relative">
        {active ? (
          <DecisionStill key={camera.cameraId + ':' + camera.observedAt} camera={camera} />
        ) : (
          <p role="status" className="grid h-[104px] place-items-center bg-screen text-base font-medium text-white max-md:rounded-xl">
            {queueStatus[camera.state].label}
          </p>
        )}
        <button
          type="button"
          onClick={() => select(null)}
          aria-label="關閉回堵詳情"
          className="absolute right-2 top-2 grid h-12 w-12 place-items-center rounded-full bg-screen/75 text-white"
        >
          <CloseIcon size={22} />
        </button>
      </div>

      <div className="px-6 pb-6 pt-5 max-md:px-1 max-md:pb-0 max-md:pt-[18px]">
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0">
            <h2 className="break-words text-lg font-bold leading-[1.4]">{camera.name}</h2>
            {active && (
              <p className={`mt-0.5 text-[15px] font-bold ${TONE_TEXT[cameraStatus(camera).tone]}`}>
                {cameraHeadline(camera)}
              </p>
            )}
          </div>
          {active && <Delay seconds={totalSeconds(visits)} />}
        </div>
        {active && notes.map((note) => <p key={note} className="mt-1 text-sm text-muted">{note}</p>)}
        {active && <CycleTable cycles={camera.cycles} />}
        {others.map((other) => (
          <button
            key={other.cameraId}
            type="button"
            className="mt-3 block min-h-12 w-full text-left text-[15px] font-medium text-link hover:underline"
            onClick={() => select(other.cameraId)}
          >
            查看同路口鏡頭：{other.name}
          </button>
        ))}
      </div>
    </aside>
  )
}
