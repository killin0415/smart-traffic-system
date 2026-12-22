import type { RouteItem } from '../types/api'

type Point = [number, number]

/** Road → number of its sections (段) the route uses, in travel order. */
function roadSections(names: string[]) {
  const main = names.filter((name) => !/[巷弄]/.test(name))
  const roads = new Map<string, number>()
  for (const name of main.length > 0 ? main : names) {
    const road = name.replace(/[一二三四五六七八九十\d]+段$/, '')
    roads.set(road, (roads.get(road) ?? 0) + 1)
  }
  return roads
}

/**
 * "經忠孝東路": names each route after a road the others do not use, preferring
 * the one it follows for the most sections (the response has no road lengths).
 */
export function routeTitles(routes: Pick<RouteItem, 'roadNames'>[]): string[] {
  const all = routes.map((route) => roadSections(route.roadNames))
  return all.map((roads, i) => {
    const names = [...roads.keys()]
    const own = names.filter((name) => !all.some((other, j) => j !== i && other.has(name)))
    let best: string | undefined
    for (const name of own.length > 0 ? own : names) {
      if (best === undefined || roads.get(name)! > roads.get(best)!) best = name
    }
    return best ? `經${best}` : `路線 ${i + 1}`
  })
}

const SAMPLES = 40
const LNG_SCALE = Math.cos((25 * Math.PI) / 180) // Taipei

function distance(a: Point, b: Point) {
  return Math.hypot(a[0] - b[0], (a[1] - b[1]) * LNG_SCALE)
}

/** Evenly spaced points along the line, so long straight roads count too. */
function resample(shape: Point[]): Point[] {
  const lengths = shape.slice(1).map((point, i) => distance(shape[i], point))
  const step = lengths.reduce((sum, length) => sum + length, 0) / SAMPLES
  if (step === 0) return shape.slice(0, 1)
  const points: Point[] = [shape[0]]
  let travelled = 0
  lengths.forEach((length, i) => {
    const [from, to] = [shape[i], shape[i + 1]]
    while (points.length <= SAMPLES && points.length * step <= travelled + length) {
      const t = (points.length * step - travelled) / length
      points.push([from[0] + (to[0] - from[0]) * t, from[1] + (to[1] - from[1]) * t])
    }
    travelled += length
  })
  return points
}

/**
 * Where to put each route's time tag: the point farthest from the other
 * routes, from `obstacles` and from tags already placed, so it is clear which
 * line a tag belongs to. Ties go to the middle of the route.
 */
export function tagPoints(shapes: Point[][], obstacles: Point[] = []): (Point | null)[] {
  const lines = shapes.map(resample)
  const placed: Point[] = []
  return lines.map((line, i) => {
    if (line.length === 0) return null
    const taken = [...lines.flatMap((other, j) => (j === i ? [] : other)), ...obstacles, ...placed]
    const middle = (line.length - 1) / 2
    const inner = line
      .map((point, at) => ({ point, off: Math.abs(at - middle) }))
      .filter(({ off }) => off <= middle * 0.8)
      .sort((a, b) => a.off - b.off)
    let best = inner[0].point
    let clearance = -1
    for (const { point } of inner) {
      const nearest = Math.min(...taken.map((other) => distance(point, other)))
      if (nearest > clearance) [best, clearance] = [point, nearest]
    }
    placed.push(best)
    return best
  })
}
