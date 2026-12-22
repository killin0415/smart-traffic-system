package com.potato.mainservice.kafka

import com.fasterxml.jackson.annotation.JsonAlias
import com.fasterxml.jackson.annotation.JsonIgnoreProperties

/**
 * Kafka `route.response` payload.
 *
 * Mirrors the Python multiagent-service `RouteResponse` schema. Marked
 * `@JsonIgnoreProperties(ignoreUnknown = true)` so future fields added on the
 * Python side won't break deserialization here.
 *
 * The Python side serialises with snake_case (`estimated_time_min`,
 * `road_names`, ...) while these Kotlin DTOs use camelCase for HTTP responses
 * to the frontend. The `@JsonAlias` annotations let Jackson accept both names
 * on the way in; serialisation continues to produce camelCase.
 */
@JsonIgnoreProperties(ignoreUnknown = true)
data class RouteResponse(
    @JsonAlias("correlation_id")
    val correlationId: String? = null,
    val routes: List<RouteItem> = emptyList(),
    val error: String? = null,
    @JsonAlias("queue_baseline")
    val queueBaseline: QueueBaseline? = null,
    @JsonAlias("endpoint_adjustments")
    val endpointAdjustments: List<EndpointAdjustment> = emptyList(),
)

/** An end that could not be driven to, and the nearest road that could. */
@JsonIgnoreProperties(ignoreUnknown = true)
data class EndpointAdjustment(
    /** "origin" or "destination". */
    val endpoint: String = "",
    val latitude: Double = 0.0,
    val longitude: Double = 0.0,
    @JsonAlias("distance_m")
    val distanceM: Int = 0,
)

@JsonIgnoreProperties(ignoreUnknown = true)
data class RouteItem(
    val path: List<Int> = emptyList(),
    val edges: List<Int> = emptyList(),
    val coordinates: List<List<Double>> = emptyList(),
    /** Full road shape ([lat, lng] in travel order); `coordinates` holds graph nodes only. */
    val polyline: List<List<Double>> = emptyList(),
    @JsonAlias("road_names")
    val roadNames: List<String> = emptyList(),
    @JsonAlias("estimated_time_min")
    val estimatedTimeMin: Double = 0.0,
    @JsonAlias("distance_km")
    val distanceKm: Double = 0.0,
    @JsonAlias("speed_cameras")
    val speedCameras: List<SpeedCamera> = emptyList(),
    @JsonAlias("parking_suggestions")
    val parkingSuggestions: List<ParkingSuggestion> = emptyList(),
    /** Best route only: "ok", "none_nearby" or "unavailable" (no recent parking data). */
    @JsonAlias("parking_status")
    val parkingStatus: String? = null,
    /** Included in estimatedTimeMin; do not add this again. */
    @JsonAlias("queue_delay_min")
    val queueDelayMin: Double = 0.0,
    @JsonAlias("queue_cameras")
    val queueCameras: List<QueueCamera> = emptyList(),
    @JsonAlias("time_breakdown")
    val timeBreakdown: TimeBreakdown? = null,
)

/** Durations already included in estimatedTimeMin, not additional charges. */
@JsonIgnoreProperties(ignoreUnknown = true)
data class TimeBreakdown(
    @JsonAlias("driving_seconds")
    val drivingSeconds: Double,
    @JsonAlias("signal_count")
    val signalCount: Int,
    @JsonAlias("signal_seconds")
    val signalSeconds: Double,
    @JsonAlias("queue_seconds")
    val queueSeconds: Double,
)

@JsonIgnoreProperties(ignoreUnknown = true)
data class QueueCycle(
    @JsonAlias("green_start")
    val greenStart: String = "",
    @JsonAlias("green_end")
    val greenEnd: String = "",
    @JsonAlias("queued_at_green_start")
    val queuedAtGreenStart: Int = 0,
    @JsonAlias("crossed_during_green")
    val crossedDuringGreen: Int = 0,
    @JsonAlias("remaining_at_green_end")
    val remainingAtGreenEnd: Int = 0,
    val uncleared: Boolean = false,
)

@JsonIgnoreProperties(ignoreUnknown = true)
data class QueueCamera(
    @JsonAlias("camera_id")
    val cameraId: String = "",
    val name: String = "",
    val latitude: Double = 0.0,
    val longitude: Double = 0.0,
    val state: String = "offline",
    @JsonAlias("consecutive_uncleared")
    val consecutiveUncleared: Int = 0,
    @JsonAlias("penalty_min")
    val penaltyMin: Double = 0.0,
    val cycles: List<QueueCycle> = emptyList(),
    @JsonAlias("snapshot_url")
    val snapshotUrl: String? = null,
    /** Keep the producer's UTC text unchanged for the observedAt snapshot key. */
    @JsonAlias("observed_at")
    val observedAt: String = "",
    @JsonAlias("approach_coordinates")
    val approachCoordinates: List<List<Double>> = emptyList(),
    @JsonAlias("traffic_level")
    val trafficLevel: String? = null,
    @JsonAlias("penalty_seconds")
    val penaltySeconds: Double? = null,
    @JsonAlias("approach_edge_id")
    val approachEdgeId: Int? = null,
)

@JsonIgnoreProperties(ignoreUnknown = true)
data class QueueBaseline(
    val edges: List<Int> = emptyList(),
    val coordinates: List<List<Double>> = emptyList(),
    val polyline: List<List<Double>> = emptyList(),
    @JsonAlias("estimated_time_min")
    val estimatedTimeMin: Double = 0.0,
    @JsonAlias("estimated_time_min_without_queue")
    val estimatedTimeMinWithoutQueue: Double = 0.0,
    val rerouted: Boolean = false,
    @JsonAlias("queue_cameras")
    val queueCameras: List<QueueCamera> = emptyList(),
)

@JsonIgnoreProperties(ignoreUnknown = true)
data class SpeedCamera(
    val latitude: Double = 0.0,
    val longitude: Double = 0.0,
    val direction: String? = null,
    @JsonAlias("speed_limit")
    val speedLimit: Int = 0,
    val address: String? = null,
)

@JsonIgnoreProperties(ignoreUnknown = true)
data class ParkingSuggestion(
    val id: Int = 0,
    val name: String? = null,
    val address: String? = null,
    val latitude: Double = 0.0,
    val longitude: Double = 0.0,
    @JsonAlias("available_car")
    val availableCar: Int = 0,
    @JsonAlias("distance_m")
    val distanceM: Double = 0.0,
)
