import type { RouteItem } from '../types/api'

interface Props {
  route: RouteItem
  title: string
  /** On the blue sign background. */
  selected?: boolean
}

/** One route at a glance: which way, how far, whether it queues, how long. */
export default function RouteHeadline({ route, title, selected = false }: Props) {
  return (
    <>
      <span className="min-w-0 flex-1">
        <span className="block text-[17px] font-bold max-md:text-lg">{title}</span>
        <span className={`block text-sm ${selected ? 'text-sign-soft' : 'text-muted'}`}>
          {route.distanceKm.toFixed(1)} 公里
          {(route.queueDelayMin ?? 0) > 0 && (
            <span className={`ml-3 font-bold ${selected ? 'text-caution' : 'text-bad'}`}>回堵</span>
          )}
        </span>
      </span>
      <span className="shrink-0 text-base font-bold">
        <span className="font-num text-[40px] leading-none">{Math.round(route.estimatedTimeMin)}</span> 分
      </span>
    </>
  )
}
