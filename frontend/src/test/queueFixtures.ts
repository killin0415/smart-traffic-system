import type { QueueBaseline, QueueCamera, RouteItem } from '../types/api'

export function camera(changes: Partial<QueueCamera> = {}): QueueCamera {
  return {
    cameraId: 'A', name: '復興南路一段北向', latitude: 25.04155, longitude: 121.54385,
    state: 'congested', consecutiveUncleared: 2, penaltyMin: 1.5,
    observedAt: '2026-06-01T01:02:00.000001+00:00',
    snapshotUrl: '/cctv/cameras/A/snapshot.jpg',
    approachCoordinates: [[25.04085, 121.5438], [25.04155, 121.54385]],
    cycles: [
      {
        greenStart: '2026-06-01T01:00:00Z', greenEnd: '2026-06-01T01:00:30Z',
        queuedAtGreenStart: 8, crossedDuringGreen: 5, remainingAtGreenEnd: 3, uncleared: true,
      },
      {
        greenStart: '2026-06-01T01:01:30Z', greenEnd: '2026-06-01T01:02:00.000001+00:00',
        queuedAtGreenStart: 6, crossedDuringGreen: 4, remainingAtGreenEnd: 2, uncleared: true,
      },
    ],
    ...changes,
  }
}

export function route(changes: Partial<RouteItem> = {}): RouteItem {
  return {
    path: [1, 2], edges: [10], coordinates: [[25.032, 121.53], [25.048, 121.535]],
    roadNames: ['測試路'], distanceKm: 3.2, estimatedTimeMin: 7.6,
    speedCameras: [], parkingSuggestions: [], ...changes,
  }
}

export function baseline(changes: Partial<QueueBaseline> = {}): QueueBaseline {
  return {
    edges: [11, 12], coordinates: route().coordinates,
    polyline: [[25.032, 121.53], [25.04155, 121.54385], [25.048, 121.535]],
    estimatedTimeMin: 10.6, estimatedTimeMinWithoutQueue: 7.1, rerouted: true,
    queueCameras: [camera()], ...changes,
  }
}
