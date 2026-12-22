import { expect, it } from 'vitest'
import { routeTitles, tagPoints } from './routeLabels'

const named = (...roadNames: string[]) => ({ roadNames })

it('names each route after the road that sets it apart', () => {
  expect(routeTitles([
    named('忠孝西路一段', '公園路', '忠孝東路一段', '忠孝東路二段', '復興南路一段'),
    named('忠孝西路一段', '市民大道二段', '市民大道三段', '復興南路一段'),
    named('忠孝西路一段', '長安東路一段', '長安東路二段', '復興南路一段', '長安東路一段12巷'),
  ])).toEqual(['經忠孝東路', '經市民大道', '經長安東路'])
})

it('falls back to a shared road, a lane, then a number', () => {
  expect(routeTitles([named('中山北路一段'), named('中山北路一段')])).toEqual(['經中山北路', '經中山北路'])
  expect(routeTitles([named('永康街10巷')])).toEqual(['經永康街10巷'])
  expect(routeTitles([named(), named()])).toEqual(['路線 1', '路線 2'])
})

it('puts a lone tag in the middle and separates tags on routes that share roads', () => {
  const [only] = tagPoints([[[25, 121], [25, 121.1]]])
  expect(only![1]).toBeCloseTo(121.05)
  const north: [number, number][] = [[25, 121], [25.02, 121.02], [25.02, 121.08], [25, 121.1]]
  const south: [number, number][] = [[25, 121], [24.98, 121.02], [24.98, 121.08], [25, 121.1]]
  const [a, b] = tagPoints([north, south])
  expect(a![0]).toBeCloseTo(25.02)
  expect(b![0]).toBeCloseTo(24.98)
})

it('keeps a tag off a camera marker and copes with empty or single-point shapes', () => {
  const [tag] = tagPoints([[[25, 121], [25, 121.1]]], [[25, 121.05]])
  expect(Math.abs(tag![1] - 121.05)).toBeGreaterThan(0.02)
  expect(tagPoints([[], [[25, 121]]])).toEqual([null, [25, 121]])
})
