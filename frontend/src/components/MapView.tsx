import { Fragment, useEffect, useEffectEvent, useMemo, useState } from 'react'
import {
  AttributionControl,
  MapContainer,
  Marker,
  Polyline,
  Popup,
  TileLayer,
  useMap,
  useMapEvents,
  ZoomControl,
} from 'react-leaflet'
import L from 'leaflet'
import { useQueueOverlay, useSelectedCamera } from '../hooks/useQueueOverlay'
import {
  cameraIcon, destIcon, originIcon, parkingIcon, speedCameraIcon, timeTagIcon,
} from '../lib/mapIcons'
import { cameraStatus } from '../lib/queueOverlay'
import { routeTitles, tagPoints } from '../lib/routeLabels'
import { routeShape } from '../lib/routeShape'
import { isPhone, prefersReducedMotion, useIsPhone } from '../lib/viewport'
import { useAppStore } from '../store'
import type { RouteResponse } from '../types/api'

const DEFAULT_CENTER: [number, number] = [25.0478, 121.517]
const DEFAULT_ZOOM = 14

/** What the floating panels cover on a wide screen: width plus its inset. */
const ROUTE_PANEL = 412
const CAMERA_PANEL = 364

/** Line widths: [halo, line] for a wide screen and for a phone. */
const WIDTHS = {
  alternative: { wide: [8, 4.5], phone: [6, 3.5] },
  selected: { wide: [11, 7], phone: [9, 5.5] },
  jam: { wide: [13, 9], phone: [10, 6.5] },
}

function fitRoute(map: L.Map, response: RouteResponse) {
  const baseline = response.queueBaseline
  const bounds = L.latLngBounds([
    ...response.routes.flatMap(routeShape),
    ...routeShape(baseline?.rerouted ? baseline : null),
  ])
  for (const source of [...response.routes, baseline]) {
    for (const camera of source?.queueCameras ?? []) {
      bounds.extend([camera.latitude, camera.longitude])
      for (const point of camera.approachCoordinates) bounds.extend(point)
    }
  }
  if (!bounds.isValid()) return
  // Leaflet caches the map's size, and the sheet may have just resized it.
  map.invalidateSize({ animate: false, pan: false })
  const { y } = map.getSize()
  // Not animated: Leaflet's zoom animation would undo a pan started during it.
  map.fitBounds(bounds, isPhone()
    ? { animate: false, paddingTopLeft: [36, Math.min(128, y * 0.4)], paddingBottomRight: [36, Math.min(44, y * 0.15)] }
    : { animate: false, paddingTopLeft: [ROUTE_PANEL + 48, 60], paddingBottomRight: [80, 60] })
}

/** Shows every offered route once per result; switching between them stays put. */
function RouteFitter() {
  const map = useMap()
  const currentRoute = useAppStore((s) => s.currentRoute)

  useEffect(() => {
    if (currentRoute) fitRoute(map, currentRoute)
  }, [map, currentRoute])

  useEffect(() => {
    const observer = new ResizeObserver(() => {
      map.invalidateSize({ animate: false })
      const { currentRoute: shown } = useAppStore.getState()
      // The sheet changes height with its content; keep the route in the gap.
      if (shown && isPhone()) fitRoute(map, shown)
    })
    observer.observe(map.getContainer())
    return () => observer.disconnect()
  }, [map])

  return null
}

/** Slides the map clear of the camera details while they are open. */
function CameraShift() {
  const map = useMap()
  const camera = useSelectedCamera()
  const open = camera !== null

  const slide = useEffectEvent((offset: number) => {
    if (offset !== 0) map.panBy([offset, 0], { animate: !prefersReducedMotion() })
  })
  const offsetToCamera = useEffectEvent(() => {
    if (!camera || isPhone()) return 0
    const { x } = map.latLngToContainerPoint([camera.latitude, camera.longitude])
    const width = map.getSize().x
    // Below `lg` the camera details stand in for the route panel.
    const left = (width < 1024 ? 0 : ROUTE_PANEL) + 32
    const { originMarker } = useAppStore.getState()
    const start = originMarker ? map.latLngToContainerPoint(originMarker).x : 0
    // Half the panel's width keeps the view balanced, but stop before the
    // start of the route goes under the other panel.
    const wanted = Math.min(CAMERA_PANEL / 2, x - left, start > left ? start - left : Infinity)
    return Math.max(x - (width - CAMERA_PANEL - 48), wanted)
  })

  useEffect(() => {
    if (!open) return
    const offset = offsetToCamera()
    slide(offset)
    return () => slide(-offset)
  }, [open])

  return null
}

/**
 * Sets the focused end where the map is clicked, with a pin that says which
 * end that is. Off while a route is shown, so a stray click cannot discard it.
 */
function PointPicker({ phone }: { phone: boolean }) {
  const focusedInput = useAppStore((s) => s.focusedInput)
  const setOriginMarker = useAppStore((s) => s.setOriginMarker)
  const setDestMarker = useAppStore((s) => s.setDestMarker)
  const hasRoute = useAppStore((s) => s.currentRoute !== null)
  const complete = useAppStore((s) => s.originMarker !== null && s.destMarker !== null)
  const onRouteTab = useAppStore((s) => s.panelTab === 'route')
  const [pointer, setPointer] = useState<{ x: number; y: number } | null>(null)
  const showPin = !hasRoute && !complete && onRouteTab && focusedInput !== null

  useMapEvents({
    click(event) {
      if (!focusedInput || hasRoute) return
      const point: [number, number] = [event.latlng.lat, event.latlng.lng]
      if (focusedInput === 'origin') setOriginMarker(point)
      else setDestMarker(point)
    },
    mousemove(event) {
      // Touch screens fake a mouse move per tap, which would strand the pin.
      if (showPin && !phone) setPointer({ x: event.containerPoint.x, y: event.containerPoint.y })
    },
  })

  if (!showPin) return null
  return (
    <div
      aria-hidden
      className="pointer-events-none absolute left-1/2 top-[200px] z-[700] flex -translate-x-1/2 -translate-y-full flex-col items-center drop-shadow-[0_4px_6px_rgb(23_35_45/0.35)] md:left-[calc(50%+208px)] md:top-[41%]"
      style={pointer && !phone ? { left: pointer.x, top: pointer.y } : undefined}
    >
      <span className="whitespace-nowrap rounded-[10px] bg-plate px-4 py-[9px] text-[15px] font-bold leading-[1.3] text-white">
        {focusedInput === 'origin' ? '起點' : '終點'}
      </span>
      <svg width="18" height="16" viewBox="0 0 18 16" className="-mt-px">
        <path d="M0 0h18L9 16z" className="fill-plate" />
      </svg>
    </div>
  )
}

export default function MapView() {
  const currentRoute = useAppStore((s) => s.currentRoute)
  const routeRevision = useAppStore((s) => s.routeRevision)
  const originMarker = useAppStore((s) => s.originMarker)
  const destMarker = useAppStore((s) => s.destMarker)
  const selectCamera = useAppStore((s) => s.setSelectedQueueCameraId)
  const selectRoute = useAppStore((s) => s.setSelectedRouteIndex)
  const picking = useAppStore((s) => s.currentRoute === null && !(s.originMarker && s.destMarker))
  const cameraOpen = useSelectedCamera() !== null
  const phone = useIsPhone()
  const { route, cameras, delayed, baselineShape, originalIndex } = useQueueOverlay()

  const { shapes, titles, tags } = useMemo(() => {
    const routes = currentRoute?.routes ?? []
    const baseline = currentRoute?.queueBaseline
    const shapes = routes.map(routeShape)
    const seen = [...routes, baseline].flatMap((r) => r?.queueCameras ?? [])
    return {
      shapes,
      titles: routeTitles(routes),
      // Independent of the selection, so tags do not jump when it changes.
      tags: tagPoints(
        [...shapes, baselineShape],
        seen.map((camera) => [camera.latitude, camera.longitude]),
      ),
    }
  }, [currentRoute, baselineShape])

  const selected = route ? currentRoute!.routes.indexOf(route) : -1
  const parking = currentRoute?.routes.find((r) => r.parkingStatus || r.parkingSuggestions.length > 0)
  const widths = (kind: keyof typeof WIDTHS) => WIDTHS[kind][phone ? 'phone' : 'wide']

  /** A line over a wider one in the map's color, so crossings stay readable. */
  function line(
    key: string, positions: [number, number][], kind: keyof typeof WIDTHS,
    options: { color: string; halo: string; dashArray?: string; onClick?: (e: L.LeafletMouseEvent) => void },
  ) {
    if (positions.length < 2) return null
    const [halo, weight] = widths(kind)
    const { color, dashArray, onClick } = options
    return (
      <Fragment key={key}>
        <Polyline positions={positions} interactive={false} pathOptions={{ color: options.halo, weight: halo, opacity: 1 }} />
        <Polyline
          positions={positions}
          interactive={onClick !== undefined}
          bubblingMouseEvents={false}
          pathOptions={{ color, weight, opacity: 1, dashArray }}
          eventHandlers={onClick && { click: onClick }}
        />
      </Fragment>
    )
  }

  const quiet = { color: 'var(--alternative)', halo: 'var(--map)' }
  const dashed = { ...quiet, dashArray: phone ? '7 7' : '9 9' }

  function onMarker(run: () => void): L.LeafletEventHandlerFnMap {
    return {
      click: (event) => {
        L.DomEvent.stopPropagation(event.originalEvent)
        run()
      },
      keydown: ({ originalEvent }) => {
        if (originalEvent.key !== 'Enter' && originalEvent.key !== ' ') return
        L.DomEvent.stop(originalEvent)
        run()
      },
    }
  }

  return (
    <div className={`h-full w-full ${picking ? 'stm-picking' : ''} ${cameraOpen ? 'stm-camera-open' : ''}`}>
      <MapContainer
        center={DEFAULT_CENTER}
        zoom={DEFAULT_ZOOM}
        scrollWheelZoom
        zoomControl={false}
        attributionControl={false}
        className="isolate h-full w-full"
      >
        <TileLayer
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        />
        <AttributionControl position="bottomright" prefix={false} />
        <ZoomControl position="bottomright" zoomInTitle="放大" zoomOutTitle="縮小" />
        <PointPicker phone={phone} />
        <RouteFitter />
        <CameraShift />

        {/* Leaflet stacks lines in the order they are added, so re-add them all
            when the selection moves to another route. */}
        <Fragment key={`${routeRevision}-${phone}`}>
          {line('baseline', baselineShape, 'alternative', dashed)}
          {shapes.map((shape, i) => i !== selected &&
            line(`route-${i}`, shape, 'alternative', i === originalIndex ? dashed : quiet))}
          {selected >= 0 && line('selected', shapes[selected], 'selected', { color: '#1761c4', halo: '#ffffff' })}
          {delayed.map((camera, i) => line(
            `approach-${camera.approachEdgeId ?? camera.cameraId + '-' + i}`,
            camera.approachCoordinates, 'jam',
            {
              color: cameraStatus(camera).color,
              halo: '#ffffff',
              onClick: (event) => {
                L.DomEvent.stopPropagation(event.originalEvent)
                selectCamera(camera.cameraId)
              },
            },
          ))}
        </Fragment>

        {/* The sheet lists the same times right below a phone's map. */}
        {!phone && currentRoute?.routes.map((r, i) => tags[i] && (
          <Marker
            key={`tag-${i}`}
            position={tags[i]}
            title={`選擇${titles[i]}，${Math.round(r.estimatedTimeMin)} 分鐘`}
            icon={timeTagIcon(r.estimatedTimeMin, i === selected)}
            zIndexOffset={i === selected ? 400 : 300}
            bubblingMouseEvents={false}
            eventHandlers={onMarker(() => { if (i !== selected) selectRoute(i) })}
          />
        ))}
        {!phone && baselineShape.length > 1 && tags[shapes.length] && (
          <Marker
            position={tags[shapes.length]!}
            title={`原路線，${Math.round(currentRoute!.queueBaseline!.estimatedTimeMin)} 分鐘`}
            icon={timeTagIcon(currentRoute!.queueBaseline!.estimatedTimeMin, false)}
            interactive={false}
            zIndexOffset={200}
          />
        )}

        {cameras.map((camera) => {
          const { label, tone, color } = cameraStatus(camera)
          return (
            <Marker
              key={`queue-${camera.cameraId}-${camera.state}-${camera.trafficLevel ?? ''}`}
              title={`${camera.name}，${label}，開啟回堵詳情`}
              position={[camera.latitude, camera.longitude]}
              icon={cameraIcon(tone, color, phone)}
              zIndexOffset={500}
              bubblingMouseEvents={false}
              eventHandlers={onMarker(() => selectCamera(camera.cameraId))}
            />
          )
        })}

        {route?.speedCameras.map((cam, i) => (
          <Marker
            key={`cam-${i}`}
            position={[cam.latitude, cam.longitude]}
            title={cam.speedLimit > 0 ? `測速照相，速限 ${cam.speedLimit}` : '測速照相'}
            icon={speedCameraIcon(cam.speedLimit)}
          >
            <Popup>
              <div className="text-sm">
                <div className="font-bold">測速照相</div>
                {cam.address && <div>{cam.address}</div>}
                {cam.speedLimit > 0 && <div>速限 {cam.speedLimit} km/h</div>}
              </div>
            </Popup>
          </Marker>
        ))}

        {/* The backend attaches parking to the best route only, but every
            alternative ends at the same place. */}
        {parking?.parkingSuggestions.map((p, i) => (
          <Marker
            key={`park-${p.id ?? i}`}
            position={[p.latitude, p.longitude]}
            title={`${p.name ?? '停車場'}，剩 ${p.availableCar} 位`}
            icon={parkingIcon(p.availableCar)}
          >
            <Popup>
              <div className="text-sm">
                <div className="font-bold">{p.name ?? '停車場'}</div>
                {p.address && <div>{p.address}</div>}
                <div>剩餘車位 {p.availableCar}，距離終點 {Math.round(p.distanceM)} 公尺</div>
              </div>
            </Popup>
          </Marker>
        ))}
        {parking?.parkingStatus === 'unavailable' && destMarker && (
          <Marker
            position={destMarker}
            title="附近停車場，車位未知"
            icon={parkingIcon(null, [-28, 44])}
            interactive={false}
          />
        )}

        {originMarker && (
          <Marker position={originMarker} icon={originIcon(phone)} interactive={false} zIndexOffset={600} />
        )}
        {destMarker && (
          <Marker position={destMarker} icon={destIcon(phone)} interactive={false} zIndexOffset={600} />
        )}
      </MapContainer>
    </div>
  )
}
