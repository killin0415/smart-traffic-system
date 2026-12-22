import { useState } from 'react'
import ChatPanel from './components/ChatPanel'
import MapView from './components/MapView'
import QueueDetailPanel from './components/QueueDetailPanel'
import RouteForm from './components/RouteForm'
import RouteSummary from './components/RouteSummary'
import ThemeToggle from './components/ThemeToggle'
import Toast from './components/Toast'
import TripBar from './components/TripBar'
import { useSelectedCamera } from './hooks/useQueueOverlay'
import { useServiceStatus } from './hooks/useServiceStatus'
import { isPhone } from './lib/viewport'
import { useAppStore } from './store'
import type { PanelTab } from './store'

const TABS: [PanelTab, string][] = [['route', '路線'], ['chat', '助理']]

/**
 * The map fills the page. On a wide screen the panels float over it (between
 * `md` and `lg` there is room for one, so the camera details win); on a
 * phone they are a sheet below it, where the camera details replace the panel's
 * content and a planned trip shrinks to a bar over the map.
 */
export default function App() {
  const panelTab = useAppStore((s) => s.panelTab)
  const setPanelTab = useAppStore((s) => s.setPanelTab)
  const hasRoute = useAppStore((s) => s.currentRoute !== null)
  const routeRevision = useAppStore((s) => s.routeRevision)
  const selectCamera = useAppStore((s) => s.setSelectedQueueCameraId)
  const cameraOpen = useSelectedCamera() !== null
  // Phone only: back at the form while a route exists. Ends with the next route.
  const [editRevision, setEditRevision] = useState<number | null>(null)
  const editing = hasRoute && panelTab === 'route' && editRevision === routeRevision
  const showTrip = hasRoute && !editing

  useServiceStatus()

  function openTab(tab: PanelTab) {
    setPanelTab(tab)
    setEditRevision(null)
    if (isPhone()) selectCamera(null)
  }

  return (
    <div className="relative flex h-dvh flex-col overflow-hidden bg-map text-ink">
      <h1 className="sr-only">智慧交通導航</h1>
      <div className="relative isolate min-h-0 flex-1 md:absolute md:inset-0">
        <MapView />
      </div>

      {showTrip ? (
        <TripBar
          onEdit={() => {
            setPanelTab('route')
            setEditRevision(routeRevision)
            selectCamera(null)
          }}
        />
      ) : (
        <ThemeToggle className="absolute right-4 top-4 z-10 bg-surface shadow-panel md:hidden" />
      )}

      <section
        aria-label="導航面板"
        className={[
          'z-10 flex flex-col overflow-hidden bg-surface',
          'max-md:relative max-md:shrink-0',
          cameraOpen ? 'max-md:order-last md:max-lg:hidden' : 'max-md:-mt-4 max-md:max-h-[67%] max-md:rounded-t-2xl max-md:shadow-sheet',
          !cameraOpen && panelTab === 'chat' ? 'max-md:h-[500px]' : '',
          'md:absolute md:left-5 md:top-5 md:max-h-[calc(100%-40px)] md:w-[392px] md:rounded-2xl md:shadow-panel',
        ].join(' ')}
      >
        <nav
          aria-label="功能"
          className="flex shrink-0 max-md:order-last max-md:border-t max-md:border-line max-md:pb-5 md:items-center md:gap-6 md:pl-6 md:pr-3 md:pt-2.5"
        >
          {TABS.map(([tab, label]) => (
            <button
              key={tab}
              type="button"
              aria-pressed={panelTab === tab}
              onClick={() => openTab(tab)}
              className={[
                'h-[52px] font-bold max-md:flex-1 max-md:border-t-[3px] max-md:text-[15px] md:border-b-[3px] md:text-[17px]',
                panelTab === tab ? 'border-link text-link' : 'border-transparent text-muted',
              ].join(' ')}
            >
              {label}
            </button>
          ))}
          <ThemeToggle className="ml-auto max-md:hidden" />
        </nav>

        {/* Both stay mounted: a search, draft or pending reply survives a tab switch. */}
        <div className={`min-h-0 flex-1 flex-col ${cameraOpen ? 'max-md:hidden' : ''} ${panelTab === 'route' ? 'flex' : 'hidden'}`}>
          <div className="flex min-h-0 flex-col gap-5 overflow-y-auto px-5 pb-6 pt-5 max-md:px-4 max-md:pb-5">
            <div className={showTrip ? 'max-md:hidden' : ''}><RouteForm /></div>
            <div className={`empty:hidden ${editing ? 'max-md:hidden' : ''}`}><RouteSummary /></div>
          </div>
        </div>
        <div className={`min-h-0 flex-1 flex-col ${cameraOpen ? 'max-md:hidden' : ''} ${panelTab === 'chat' ? 'flex' : 'hidden'}`}>
          <ChatPanel />
        </div>
      </section>

      <QueueDetailPanel />
      <Toast />
    </div>
  )
}
