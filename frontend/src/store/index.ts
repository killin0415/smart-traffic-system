import { create } from 'zustand'
import type { RouteResponse } from '../types/api'
import { routeShape } from '../lib/routeShape'

export interface ChatMessage {
  id: string
  role: 'user' | 'agent'
  content: string
  ts: number
  /** Route planned in this reply; opening it puts it back on the map. */
  route?: RouteResponse
  suggestedActions?: string[]
}

export type FocusedInput = 'origin' | 'dest' | null
export type PanelTab = 'route' | 'chat'
export type Theme = 'light' | 'dark'

export interface SetRouteOptions {
  /**
   * Move the origin/dest markers to the route's first/last point. Only for
   * routes the user did not pin themselves (chat-driven); a form-driven route
   * keeps the user's own points so a snapped node never replaces them.
   */
  anchorMarkers?: boolean
}

/**
 * Each endpoint is a (text, marker) pair that always changes together:
 * picking on the map or choosing a search result sets both; typing replaces
 * the text and drops the marker until a new point is chosen, so the form can
 * never submit coordinates that no longer match what the field shows.
 */
interface RouteSlice {
  /** A newer route choice or edit invalidates in-flight responses, even after undo. */
  routeRevision: number
  loading: boolean
  beginRouteRequest(): number
  finishRouteRequest(): void
  currentRoute: RouteResponse | null
  selectedRouteIndex: number
  selectedQueueCameraId: string | null
  originMarker: [number, number] | null
  destMarker: [number, number] | null
  originText: string
  destText: string
  setCurrentRoute(route: RouteResponse | null, options?: SetRouteOptions): void
  setSelectedRouteIndex(index: number): void
  setSelectedQueueCameraId(id: string | null): void
  setOriginMarker(marker: [number, number] | null, label?: string): void
  setDestMarker(marker: [number, number] | null, label?: string): void
  setOriginText(text: string): void
  setDestText(text: string): void
}

interface StatusSlice {
  /** null = not checked yet; false = backend still starting / unreachable. */
  serviceReady: boolean | null
  setServiceReady(ready: boolean): void
}

interface ChatSlice {
  messages: ChatMessage[]
  sessionId: string
  appendMessage(message: ChatMessage): void
  clearChat(): void
}

interface UiSlice {
  errorToast: string | null
  theme: Theme
  focusedInput: FocusedInput
  panelTab: PanelTab
  showError(message: string): void
  clearError(): void
  setTheme(theme: Theme): void
  toggleTheme(): void
  setFocusedInput(focused: FocusedInput): void
  setPanelTab(tab: PanelTab): void
}

export type AppState = RouteSlice & ChatSlice & UiSlice & StatusSlice

export function formatPoint(point: [number, number]): string {
  return `${point[0].toFixed(5)}, ${point[1].toFixed(5)}`
}

const STORAGE_KEY_SESSION = 'sid'
const STORAGE_KEY_THEME = 'theme'

function generateSessionId(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : Math.random().toString(36).slice(2)
}

function initialSessionId(): string {
  if (typeof window === 'undefined') return 'ssr-placeholder'
  const existing = window.localStorage.getItem(STORAGE_KEY_SESSION)
  if (existing) return existing
  const generated = generateSessionId()
  window.localStorage.setItem(STORAGE_KEY_SESSION, generated)
  return generated
}

function initialTheme(): Theme {
  if (typeof window === 'undefined') return 'light'
  const stored = window.localStorage.getItem(STORAGE_KEY_THEME)
  if (stored === 'dark' || stored === 'light') return stored
  if (window.matchMedia?.('(prefers-color-scheme: dark)').matches) return 'dark'
  return 'light'
}

function applyThemeToDocument(theme: Theme) {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  if (theme === 'dark') {
    root.classList.add('dark')
  } else {
    root.classList.remove('dark')
  }
}

function clearedRoute(previous?: RouteSlice) {
  return {
    routeRevision: previous ? previous.routeRevision + 1 : 0,
    currentRoute: null,
    selectedRouteIndex: 0,
    selectedQueueCameraId: null,
  }
}

export const useAppStore = create<AppState>((set, get) => ({
  ...clearedRoute(),
  originMarker: null,
  destMarker: null,
  originText: '',
  destText: '',
  loading: false,
  beginRouteRequest() {
    // Supersede older chat results even if this request fails or finds no route.
    const routeRevision = get().routeRevision + 1
    set({ routeRevision, loading: true, selectedQueueCameraId: null })
    return routeRevision
  },
  finishRouteRequest() {
    set({ loading: false })
  },
  setCurrentRoute(route, options = {}) {
    const reset = clearedRoute(get())
    if (route === null) {
      set({
        ...reset,
        originMarker: null,
        destMarker: null,
        originText: '',
        destText: '',
      })
      return
    }
    const firstRoute = route.routes[0]
    const coords = routeShape(firstRoute ?? null)
    if (options.anchorMarkers && coords.length > 0) {
      const first: [number, number] = [coords[0][0], coords[0][1]]
      const lastPoint = coords[coords.length - 1]
      const last: [number, number] = [lastPoint[0], lastPoint[1]]
      set({
        ...reset,
        currentRoute: route,
        originMarker: first,
        destMarker: last,
        originText: formatPoint(first),
        destText: formatPoint(last),
      })
      return
    }
    set({ ...reset, currentRoute: route })
  },
  setSelectedRouteIndex(index) {
    set({
      routeRevision: get().routeRevision + 1,
      selectedRouteIndex: index,
      selectedQueueCameraId: null,
    })
  },
  setSelectedQueueCameraId(id) {
    set({ selectedQueueCameraId: id })
  },
  // A chosen point hands the next map click to the other end if that is empty.
  setOriginMarker(marker, label) {
    set((state) => ({
      originMarker: marker,
      originText: marker ? (label ?? formatPoint(marker)) : '',
      focusedInput: marker && !state.destMarker ? 'dest' : 'origin',
      ...clearedRoute(state),
    }))
  },
  setDestMarker(marker, label) {
    set((state) => ({
      destMarker: marker,
      destText: marker ? (label ?? formatPoint(marker)) : '',
      focusedInput: marker && !state.originMarker ? 'origin' : 'dest',
      ...clearedRoute(state),
    }))
  },
  setOriginText(text) {
    set((state) =>
      text === state.originText
        ? state
        : { originText: text, originMarker: null, ...clearedRoute(state) },
    )
  },
  setDestText(text) {
    set((state) =>
      text === state.destText
        ? state
        : { destText: text, destMarker: null, ...clearedRoute(state) },
    )
  },

  serviceReady: null,
  setServiceReady(ready) {
    set({ serviceReady: ready })
  },

  messages: [],
  sessionId: initialSessionId(),
  appendMessage(message) {
    set((state) => ({ messages: [...state.messages, message] }))
  },
  clearChat() {
    const nextSessionId = generateSessionId()
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(STORAGE_KEY_SESSION, nextSessionId)
    }
    set({ messages: [], sessionId: nextSessionId })
  },

  errorToast: null,
  theme: initialTheme(),
  focusedInput: 'origin',
  panelTab: 'route',
  showError(message) {
    set({ errorToast: message })
  },
  clearError() {
    set({ errorToast: null })
  },
  setTheme(theme) {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(STORAGE_KEY_THEME, theme)
    }
    applyThemeToDocument(theme)
    set({ theme })
  },
  toggleTheme() {
    const next: Theme = get().theme === 'dark' ? 'light' : 'dark'
    get().setTheme(next)
  },
  setFocusedInput(focused) {
    set({ focusedInput: focused })
  },
  setPanelTab(tab) {
    set({ panelTab: tab })
  },
}))

export function initializeTheme() {
  applyThemeToDocument(useAppStore.getState().theme)
}
