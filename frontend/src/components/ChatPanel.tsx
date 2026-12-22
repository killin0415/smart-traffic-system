import { useEffect, useRef, useState } from 'react'
import { useAppStore } from '../store'
import type { ChatMessage as ChatMessageType } from '../store'
import { postChatMessage } from '../api/chat'
import ChatMessage from './ChatMessage'
import { SendIcon, SpinnerIcon } from './icons'

const SAMPLE = '我要從台北車站到忠孝復興'
const CHIP = 'min-h-12 rounded-control border border-field px-4 hover:bg-surface-2'

function newId() {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) {
    return crypto.randomUUID()
  }
  return Math.random().toString(36).slice(2)
}

export default function ChatPanel() {
  const messages = useAppStore((s) => s.messages)
  const sessionId = useAppStore((s) => s.sessionId)
  const appendMessage = useAppStore((s) => s.appendMessage)
  const clearChat = useAppStore((s) => s.clearChat)
  const setCurrentRoute = useAppStore((s) => s.setCurrentRoute)
  const panelTab = useAppStore((s) => s.panelTab)
  const setPanelTab = useAppStore((s) => s.setPanelTab)
  const starting = useAppStore((s) => s.serviceReady === false)

  const [draft, setDraft] = useState('')
  const [thinking, setThinking] = useState(false)
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const last = messages[messages.length - 1]

  // The panel has no height while the other tab is open, so scroll on return too.
  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    el.scrollTop = el.scrollHeight
  }, [messages.length, thinking, panelTab])

  async function send(text: string) {
    const content = text.trim()
    if (content.length === 0 || thinking || starting) return
    appendMessage({
      id: newId(),
      role: 'user',
      content,
      ts: Date.now(),
    })
    setThinking(true)
    const sentRevision = useAppStore.getState().routeRevision
    try {
      const res = await postChatMessage(content, sessionId)
      const route = res.routeResult?.routes.length ? res.routeResult : undefined
      appendMessage({
        id: newId(),
        role: 'agent',
        content: res.reply,
        ts: Date.now(),
        route,
        suggestedActions: res.suggested_actions,
      })
      // Keep the reply, but don't undo a map edit or replace a newer manual query.
      const current = useAppStore.getState()
      if (current.routeRevision !== sentRevision || current.loading) return
      // The agent chose the endpoints, so show them as the markers.
      if (route) setCurrentRoute(route, { anchorMarkers: true })
    } catch {
      // toast already shown by client.ts
    } finally {
      setThinking(false)
    }
  }

  function sendDraft() {
    if (thinking || starting || draft.trim().length === 0) return
    void send(draft)
    setDraft('')
  }

  function openRoute({ route }: ChatMessageType) {
    if (route && useAppStore.getState().currentRoute !== route) {
      setCurrentRoute(route, { anchorMarkers: true })
    }
    setPanelTab('route')
  }

  return (
    <section aria-label="助理對話" className="flex min-h-0 flex-1 flex-col">
      <div
        ref={scrollRef}
        className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto px-5 py-6 max-md:px-4 max-md:py-5"
      >
        {messages.length === 0 && (
          <button
            type="button"
            onClick={() => void send(SAMPLE)}
            disabled={starting}
            className={`${CHIP} self-end py-2.5 text-left text-base`}
          >
            {SAMPLE}
          </button>
        )}
        {messages.map((m) => (
          <ChatMessage key={m.id} message={m} onOpenRoute={openRoute} />
        ))}
        {thinking && (
          <div role="status" aria-label="助理回覆中" className="py-1 text-link">
            <SpinnerIcon size={22} />
          </div>
        )}
        {last && !thinking && (
          <div className="flex flex-wrap gap-2 text-[15px] font-medium">
            {last.suggestedActions
              // Offering to plan makes no sense right under a planned route.
              ?.filter((action) => !(last.route && action === '規劃路線'))
              .map((action) => (
                <button key={action} type="button" onClick={() => void send(action)} className={CHIP}>
                  {action}
                </button>
              ))}
            <button
              type="button"
              onClick={clearChat}
              className="min-h-12 rounded-control px-3 text-muted hover:bg-surface-2"
            >
              清除對話
            </button>
          </div>
        )}
      </div>
      <div className="mx-5 mb-5 flex shrink-0 items-center gap-1 rounded-control border border-field py-[3px] pr-1 max-md:mx-4 max-md:mb-4">
        <input
          type="text"
          value={draft}
          aria-label="訊息"
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            // Enter that confirms an IME candidate (Chinese/Japanese input)
            // must not send the half-composed draft.
            if (e.nativeEvent.isComposing || e.keyCode === 229) return
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              sendDraft()
            }
          }}
          placeholder="想去哪裡？"
          disabled={thinking}
          className="h-12 min-w-0 flex-1 rounded-xl bg-transparent px-4 text-base -outline-offset-[3px]"
        />
        <button
          type="button"
          onClick={sendDraft}
          disabled={thinking || starting || draft.trim().length === 0}
          aria-label={starting ? '啟動中' : '送出'}
          className="grid h-12 w-12 shrink-0 place-items-center rounded-[11px] bg-sign text-white disabled:cursor-not-allowed"
        >
          {starting ? <SpinnerIcon size={22} /> : <SendIcon size={22} />}
        </button>
      </div>
    </section>
  )
}
