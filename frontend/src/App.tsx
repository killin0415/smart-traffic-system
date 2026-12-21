import MapView from './components/MapView'
import QueueDetailPanel from './components/QueueDetailPanel'
import RouteForm from './components/RouteForm'
import RouteSummary from './components/RouteSummary'
import ChatPanel from './components/ChatPanel'
import ThemeToggle from './components/ThemeToggle'
import Toast from './components/Toast'
import ServiceStatusBanner from './components/ServiceStatusBanner'

export default function App() {
  return (
    <div className="flex h-screen flex-col bg-slate-50 text-slate-900 dark:bg-slate-900 dark:text-slate-100">
      <header className="flex items-center justify-between border-b border-slate-200 px-4 py-2 dark:border-slate-700">
        <h1 className="text-sm font-semibold tracking-tight">
          智慧交通導航 · Demo
        </h1>
        <ThemeToggle />
      </header>
      <ServiceStatusBanner />
      <main className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3 md:flex-row md:overflow-hidden">
        <aside className="contents shrink-0 flex-col gap-3 md:flex md:w-[360px] md:overflow-y-auto">
          <RouteForm />
          <RouteSummary />
          <div className="order-last min-h-[260px] flex-1 md:order-none">
            <ChatPanel />
          </div>
        </aside>
        <section className="relative isolate min-h-[28rem] flex-1 overflow-hidden rounded-lg border border-slate-200 dark:border-slate-700 md:min-h-0">
          <MapView />
          <QueueDetailPanel />
        </section>
      </main>
      <Toast />
    </div>
  )
}
