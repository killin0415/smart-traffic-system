import type { RouteItem } from '../types/api'

/**
 * Points to draw for a route: the full road shape (`polyline`, curves
 * included) when the backend sent it, else the graph nodes (`coordinates`).
 */
export function routeShape(
  route: Pick<RouteItem, 'polyline' | 'coordinates'> | null,
): [number, number][] {
  if (!route) return []
  const shape =
    route.polyline && (route.polyline.length > 1 || route.coordinates.length === 0)
      ? route.polyline
      : route.coordinates
  return shape.map(([lat, lng]) => [lat, lng] as [number, number])
}
