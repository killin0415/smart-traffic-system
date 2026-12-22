/** Whole minutes and seconds, e.g. 90 → [[1, '分'], [30, '秒']]; 0 → [[0, '分']]. */
export function durationParts(seconds: number): [number, string][] {
  const total = Math.round(seconds)
  const parts: [number, string][] = [
    [Math.floor(total / 60), '分'],
    [total % 60, '秒'],
  ]
  const shown = parts.filter(([value]) => value > 0)
  return shown.length > 0 ? shown : [[0, '分']]
}

export function formatDuration(seconds: number): string {
  if (seconds > 0 && seconds < 0.5) return '不到 1 秒'
  return durationParts(seconds)
    .map(([value, unit]) => `${value} ${unit}`)
    .join(' ')
}

/**
 * The part of a Nominatim display name that people would say:
 * "臺北車站, 3, 北平西路, …" → "臺北車站". A leading house number is joined
 * to its street; coordinates from a map pick are kept as they are.
 */
export function shortPlace(name: string): string {
  if (/^-?\d+\.\d+,\s*-?\d+\.\d+$/.test(name.trim())) return name.trim()
  const [first = '', second] = name.split(',').map((part) => part.trim())
  if (second && /^\d[\d-]*號?$/.test(first)) return `${second}${first.replace(/號?$/, '號')}`
  return first || name.trim()
}
