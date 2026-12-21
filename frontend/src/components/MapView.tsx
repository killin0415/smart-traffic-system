import { useEffect, useMemo } from 'react'
import {
  MapContainer,
  Marker,
  Polyline,
  Popup,
  TileLayer,
  useMap,
  useMapEvents,
} from 'react-leaflet'
import L from 'leaflet'
import { useAppStore } from '../store'
import { cameraStatus, queueOverlay } from '../lib/queueOverlay'
import { routeShape } from '../lib/routeShape'
import type { QueueCamera } from '../types/api'

const DEFAULT_CENTER: [number, number] = [25.0478, 121.517]
const DEFAULT_ZOOM = 14

function makeColoredIcon(color: string) {
  const svg = `
    <svg xmlns="http://www.w3.org/2000/svg" width="28" height="40" viewBox="0 0 28 40">
      <path d="M14 0c7.732 0 14 6.268 14 14 0 9-14 26-14 26S0 23 0 14C0 6.268 6.268 0 14 0z" fill="${color}" stroke="#1f2937" stroke-width="1.5"/>
      <circle cx="14" cy="14" r="5" fill="#ffffff"/>
    </svg>`.trim()
  return L.divIcon({
    html: svg,
    className: 'stm-marker',
    iconSize: [28, 40],
    iconAnchor: [14, 38],
    popupAnchor: [0, -32],
  })
}

const ORIGIN_ICON = makeColoredIcon('#2563eb')
const DEST_ICON = makeColoredIcon('#7c3aed')
const CAMERA_ICON = makeColoredIcon('#dc2626')
const PARKING_ICON = makeColoredIcon('#16a34a')

function queueIcon(camera: QueueCamera) {
  // Only a local color token goes into divIcon HTML, never API text.
  const { color } = cameraStatus(camera)
  return L.divIcon({
    className: 'stm-queue-marker',
    iconSize: [34, 34],
    iconAnchor: [17, 17],
    html: `<svg aria-hidden="true" width="34" height="34" viewBox="0 0 34 34">
      <circle cx="17" cy="17" r="15" fill="${color}" stroke="white" stroke-width="2.5"/>
      <rect x="8.5" y="11" width="13" height="12" rx="2.5" fill="white" stroke="#0f172a"/>
      <circle cx="15" cy="17" r="3.5" fill="#0f172a"/>
      <path d="M21.5 14 26 11.5v11L21.5 20z" fill="white" stroke="#0f172a"/>
    </svg>`,
  })
}

function RouteFitter({ overlay }: { overlay: ReturnType<typeof queueOverlay> }) {
  const map = useMap()

  useEffect(() => {
    const bounds = L.latLngBounds([...routeShape(overlay.route), ...overlay.baselineShape])
    for (const camera of overlay.cameras) {
      bounds.extend([camera.latitude, camera.longitude])
    }
    for (const camera of overlay.delayed) {
      for (const point of camera.approachCoordinates) bounds.extend(point)
    }
    if (bounds.isValid()) {
      map.fitBounds(bounds, { padding: [40, 40] })
    }
  }, [map, overlay])

  return null
}

function MapClickHandler() {
  const focusedInput = useAppStore((s) => s.focusedInput)
  const setOriginMarker = useAppStore((s) => s.setOriginMarker)
  const setDestMarker = useAppStore((s) => s.setDestMarker)

  useMapEvents({
    click(event) {
      if (!focusedInput) return
      const point: [number, number] = [event.latlng.lat, event.latlng.lng]
      if (focusedInput === 'origin') {
        setOriginMarker(point)
      } else {
        setDestMarker(point)
      }
    },
  })
  return null
}

export default function MapView() {
  const currentRoute = useAppStore((s) => s.currentRoute)
  const selectedRouteIndex = useAppStore((s) => s.selectedRouteIndex)
  const originMarker = useAppStore((s) => s.originMarker)
  const destMarker = useAppStore((s) => s.destMarker)
  const selectCamera = useAppStore((s) => s.setSelectedQueueCameraId)

  const overlay = useMemo(
    () => queueOverlay(currentRoute, selectedRouteIndex),
    [currentRoute, selectedRouteIndex],
  )
  const { route, cameras, delayed, baselineShape } = overlay
  const polylinePositions = routeShape(route)

  function selectOnClick(id: string) {
    return (event: L.LeafletMouseEvent) => {
      L.DomEvent.stopPropagation(event.originalEvent)
      selectCamera(id)
    }
  }

  return (
    <MapContainer
      center={DEFAULT_CENTER}
      zoom={DEFAULT_ZOOM}
      scrollWheelZoom
      className="isolate h-full w-full"
    >
      <TileLayer
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
      />
      <MapClickHandler />
      <RouteFitter overlay={overlay} />

      {baselineShape.length > 1 && (
        <Polyline
          positions={baselineShape}
          interactive={false}
          pathOptions={{ color: '#475569', weight: 4, opacity: 0.85, dashArray: '8 7' }}
        />
      )}

      {polylinePositions.length > 1 && (
        <Polyline
          positions={polylinePositions}
          pathOptions={{ color: '#2563eb', weight: 5, opacity: 0.85 }}
        />
      )}

      {delayed.map((camera, i) => (
        <Polyline
          key={`approach-${camera.approachEdgeId ?? camera.cameraId + '-' + i}`}
          positions={camera.approachCoordinates}
          bubblingMouseEvents={false}
          pathOptions={{ color: cameraStatus(camera).color, weight: 9, opacity: 0.9 }}
          eventHandlers={{ click: selectOnClick(camera.cameraId) }}
        />
      ))}

      {cameras.map((camera) => (
        <Marker
          key={`queue-${camera.cameraId}-${camera.state}-${camera.trafficLevel ?? ''}`}
          title={`${camera.name}：${cameraStatus(camera).label}`}
          position={[camera.latitude, camera.longitude]}
          icon={queueIcon(camera)}
          zIndexOffset={500}
          bubblingMouseEvents={false}
          eventHandlers={{
            click: selectOnClick(camera.cameraId),
            keydown: ({ originalEvent }) => {
              if (originalEvent.key === 'Enter' || originalEvent.key === ' ') {
                L.DomEvent.stop(originalEvent)
                selectCamera(camera.cameraId)
              }
            },
          }}
        />
      ))}

      {originMarker && (
        <Marker position={originMarker} icon={ORIGIN_ICON}>
          <Popup>起點</Popup>
        </Marker>
      )}
      {destMarker && (
        <Marker position={destMarker} icon={DEST_ICON}>
          <Popup>終點</Popup>
        </Marker>
      )}

      {route?.speedCameras.map((cam, i) => (
        <Marker
          key={`cam-${i}`}
          position={[cam.latitude, cam.longitude]}
          icon={CAMERA_ICON}
        >
          <Popup>
            <div className="text-sm">
              <div className="font-semibold">測速照相</div>
              {cam.address && <div>{cam.address}</div>}
              {cam.speedLimit > 0 && <div>速限 {cam.speedLimit} km/h</div>}
            </div>
          </Popup>
        </Marker>
      ))}

      {route?.parkingSuggestions.map((p, i) => (
        <Marker
          key={`park-${p.id ?? i}`}
          position={[p.latitude, p.longitude]}
          icon={PARKING_ICON}
        >
          <Popup>
            <div className="text-sm">
              <div className="font-semibold">{p.name ?? '停車場'}</div>
              {p.address && <div>{p.address}</div>}
              <div>剩餘車位 {p.availableCar}</div>
            </div>
          </Popup>
        </Marker>
      ))}
    </MapContainer>
  )
}
