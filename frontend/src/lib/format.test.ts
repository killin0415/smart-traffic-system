import { expect, it } from 'vitest'
import { formatDuration, shortPlace } from './format'

it.each([
  [0, '0 分'],
  [0.3, '不到 1 秒'],
  [30, '30 秒'],
  [59.6, '1 分'],
  [90, '1 分 30 秒'],
  [540, '9 分'],
])('formats %s seconds without rounding it up to a minute', (seconds, text) => {
  expect(formatDuration(seconds)).toBe(text)
})

it.each([
  ['臺北車站, 3, 北平西路, 中正區, 臺北市, 臺灣', '臺北車站'],
  ['100, 忠孝東路四段, 大安區, 臺北市', '忠孝東路四段100號'],
  ['12-1號, 青島東路, 臺北市', '青島東路12-1號'],
  ['25.04780, 121.51700', '25.04780, 121.51700'],
  ['捷運忠孝復興站', '捷運忠孝復興站'],
])('shortens %s', (name, short) => {
  expect(shortPlace(name)).toBe(short)
})
