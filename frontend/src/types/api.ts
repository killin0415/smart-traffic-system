export interface SpeedCamera {
  latitude: number
  longitude: number
  direction?: string | null
  speedLimit: number
  address?: string | null
}

export interface ParkingSuggestion {
  id: number
  name?: string | null
  address?: string | null
  latitude: number
  longitude: number
  availableCar: number
  distanceM: number
}

export interface RouteItem {
  path: number[]
  edges: number[]
  /** Graph nodes along `path`, as [lat, lng]. */
  coordinates: [number, number][]
  /** Full road shape in travel order, as [lat, lng] — draw this. */
  polyline?: [number, number][]
  roadNames: string[]
  estimatedTimeMin: number
  distanceKm: number
  speedCameras: SpeedCamera[]
  parkingSuggestions: ParkingSuggestion[]
  /** Best route only. `unavailable` = no recent parking data (not "no space"). */
  parkingStatus?: 'ok' | 'none_nearby' | 'unavailable' | null
}

export interface RouteResponse {
  correlationId?: string | null
  routes: RouteItem[]
  error?: string | null
}

export interface RouteRequest {
  originLat: number
  originLng: number
  destLat: number
  destLng: number
  topK?: number
}

export interface GeocodeResult {
  latitude: number
  longitude: number
  displayName: string
}

export interface GeocodeResponse {
  results: GeocodeResult[]
  error?: string | null
}

export interface ChatMessageRequest {
  session_id: string
  content: string
}

export interface ChatMessageResponse {
  reply: string
  suggested_actions: string[]
  routeResult?: RouteResponse | null
}
