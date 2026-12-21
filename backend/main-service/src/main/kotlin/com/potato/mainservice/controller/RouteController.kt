package com.potato.mainservice.controller

import com.fasterxml.jackson.databind.ObjectMapper
import com.potato.mainservice.domain.RouteRequest
import com.potato.mainservice.kafka.PendingRequestStore
import com.potato.mainservice.kafka.PublishFailedException
import com.potato.mainservice.kafka.RouteRequestProducer
import com.potato.mainservice.kafka.RouteResponse
import org.springframework.http.HttpStatus
import org.springframework.http.ResponseEntity
import org.springframework.web.bind.annotation.*
import java.util.UUID
import java.util.concurrent.TimeoutException

@RestController
@RequestMapping("/api/v1/route")
class RouteController(
    private val routeRequestProducer: RouteRequestProducer,
    private val pendingRequestStore: PendingRequestStore,
    private val objectMapper: ObjectMapper,
) {

    companion object {
        const val DEFAULT_TOP_K = 3
        // Same bound as the agent tool (PlanRouteInput.top_k) and the
        // multiagent route.request handler.
        const val MIN_TOP_K = 1
        const val MAX_TOP_K = 10
    }

    @PostMapping(produces = ["application/json;charset=UTF-8"])
    fun planRoute(@RequestBody request: RouteRequest): ResponseEntity<Any> {
        val originLat = request.originLat ?: return errorResponse(HttpStatus.BAD_REQUEST, "originLat is required")
        val originLng = request.originLng ?: return errorResponse(HttpStatus.BAD_REQUEST, "originLng is required")
        val destLat = request.destLat ?: return errorResponse(HttpStatus.BAD_REQUEST, "destLat is required")
        val destLng = request.destLng ?: return errorResponse(HttpStatus.BAD_REQUEST, "destLng is required")

        invalidCoordinate("origin", originLat, originLng)?.let { return errorResponse(HttpStatus.BAD_REQUEST, it) }
        invalidCoordinate("dest", destLat, destLng)?.let { return errorResponse(HttpStatus.BAD_REQUEST, it) }

        val topK = request.topK ?: DEFAULT_TOP_K
        if (topK !in MIN_TOP_K..MAX_TOP_K) {
            return errorResponse(HttpStatus.BAD_REQUEST, "topK must be between $MIN_TOP_K and $MAX_TOP_K")
        }

        val correlationId = UUID.randomUUID().toString()
        return try {
            val responseJson = pendingRequestStore.request(correlationId, PendingRequestStore.DEFAULT_TIMEOUT_SECONDS) {
                routeRequestProducer.send(correlationId, originLat, originLng, destLat, destLng, topK)
            }
            ResponseEntity.ok(objectMapper.readValue(responseJson, RouteResponse::class.java))
        } catch (e: TimeoutException) {
            gatewayTimeout()
        } catch (e: PublishFailedException) {
            brokerUnavailable()
        }
    }

    private fun invalidCoordinate(prefix: String, lat: Double, lng: Double): String? = when {
        !lat.isFinite() || lat < -90.0 || lat > 90.0 -> "${prefix}Lat must be a finite number between -90 and 90"
        !lng.isFinite() || lng < -180.0 || lng > 180.0 -> "${prefix}Lng must be a finite number between -180 and 180"
        else -> null
    }
}
