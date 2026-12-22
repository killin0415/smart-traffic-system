import { vi } from 'vitest'

/** The Leaflet map methods our components call; jsdom cannot run the real map. */
export function mapStub() {
  const container = document.createElement('div')
  return {
    fitBounds: vi.fn(),
    invalidateSize: vi.fn(),
    panBy: vi.fn(),
    getSize: () => ({ x: 1440, y: 900 }),
    getContainer: () => container,
    latLngToContainerPoint: vi.fn(() => ({ x: 700, y: 400 })),
  }
}
