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

export interface QueueCycle {
  greenStart: string
  greenEnd: string
  queuedAtGreenStart: number
  crossedDuringGreen: number
  remainingAtGreenEnd: number
  uncleared: boolean
}

export interface QueueCamera {
  cameraId: string
  name: string
  latitude: number
  longitude: number
  state: 'clear' | 'queued' | 'congested' | 'offline' | 'stale'
  /** Volume at green onset, not the clearance state. Absent on older servers. */
  trafficLevel?: 'light' | 'moderate' | 'heavy' | null
  consecutiveUncleared: number
  penaltyMin: number
  /** This camera's contribution for this approach, before rounding to minutes. */
  penaltySeconds?: number | null
  approachEdgeId?: number | null
  cycles: QueueCycle[]
  snapshotUrl: string | null
  observedAt: string
  approachCoordinates: [number, number][]
}

export interface QueueBaseline {
  edges: number[]
  coordinates: [number, number][]
  polyline?: [number, number][]
  estimatedTimeMin: number
  estimatedTimeMinWithoutQueue: number
  rerouted: boolean
  queueCameras?: QueueCamera[]
}

/** All three durations are already in the ETA. */
export interface TimeBreakdown {
  drivingSeconds: number
  signalCount: number
  signalSeconds: number
  queueSeconds: number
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
  timeBreakdown?: TimeBreakdown | null
  distanceKm: number
  /** Already included in estimatedTimeMin. */
  queueDelayMin?: number
  queueCameras?: QueueCamera[]
  speedCameras: SpeedCamera[]
  parkingSuggestions: ParkingSuggestion[]
  /** Best route only. `unavailable` = no recent parking data (not "no space"). */
  parkingStatus?: 'ok' | 'none_nearby' | 'unavailable' | null
}

/** An end that could not be driven to, and the nearest road that could. */
export interface EndpointAdjustment {
  endpoint: 'origin' | 'destination'
  latitude: number
  longitude: number
  distanceM: number
}

export interface RouteResponse {
  correlationId?: string | null
  routes: RouteItem[]
  queueBaseline?: QueueBaseline | null
  endpointAdjustments?: EndpointAdjustment[]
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
