import type { ChatMessage as ChatMessageType } from '../store'
import { routeTitles } from '../lib/routeLabels'
import RouteHeadline from './RouteHeadline'
import { ChevronIcon } from './icons'

interface Props {
  message: ChatMessageType
  onOpenRoute(message: ChatMessageType): void
}

export default function ChatMessage({ message, onOpenRoute }: Props) {
  if (message.role === 'user') {
    return (
      <div className="max-w-[85%] self-end whitespace-pre-wrap break-words rounded-control rounded-br bg-sign px-4 py-[11px] text-base text-white">
        {message.content}
      </div>
    )
  }
  const routes = message.route?.routes ?? []
  return (
    <>
      <p className="whitespace-pre-wrap break-words text-base leading-[1.7] max-md:px-1">{message.content}</p>
      {routes.length > 0 && (
        <button
          type="button"
          onClick={() => onOpenRoute(message)}
          className="flex min-h-[84px] w-full items-center gap-3 rounded-control bg-surface-2 py-3 pl-[18px] pr-3.5 text-left max-md:min-h-20 max-md:py-2.5"
        >
          <RouteHeadline route={routes[0]} title={routeTitles(routes)[0]} />
          <ChevronIcon to="right" />
        </button>
      )}
    </>
  )
}
