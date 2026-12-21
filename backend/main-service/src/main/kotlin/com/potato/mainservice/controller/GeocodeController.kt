package com.potato.mainservice.controller

import com.fasterxml.jackson.databind.ObjectMapper
import com.potato.mainservice.domain.GeocodeResponse
import com.potato.mainservice.kafka.GeocodeRequestProducer
import com.potato.mainservice.kafka.PendingRequestStore
import com.potato.mainservice.kafka.PublishFailedException
import org.springframework.http.HttpStatus
import org.springframework.http.ResponseEntity
import org.springframework.web.bind.annotation.*
import java.util.UUID
import java.util.concurrent.TimeoutException

@RestController
@RequestMapping("/api/v1/geocode")
class GeocodeController(
    private val geocodeRequestProducer: GeocodeRequestProducer,
    private val pendingRequestStore: PendingRequestStore,
    private val objectMapper: ObjectMapper,
) {

    companion object {
        private const val MAX_LIMIT = 10
        private const val MIN_LIMIT = 1
        private const val DEFAULT_LIMIT = 5
    }

    @GetMapping(produces = ["application/json;charset=UTF-8"])
    fun geocode(
        @RequestParam("q", required = false) q: String?,
        @RequestParam("cityHint", required = false) cityHint: String?,
        @RequestParam("limit", required = false) limit: Int?,
    ): ResponseEntity<Any> {
        val query = q?.trim().orEmpty()
        if (query.isEmpty()) {
            return ResponseEntity.status(HttpStatus.BAD_REQUEST)
                .contentType(JSON_UTF8)
                .body(mapOf("error" to "q is required"))
        }

        val effectiveLimit = (limit ?: DEFAULT_LIMIT).coerceIn(MIN_LIMIT, MAX_LIMIT)

        val correlationId = UUID.randomUUID().toString()
        return try {
            val responseJson = pendingRequestStore.request(correlationId, PendingRequestStore.DEFAULT_TIMEOUT_SECONDS) {
                geocodeRequestProducer.send(correlationId, query, cityHint, effectiveLimit)
            }
            val response = objectMapper.readValue(responseJson, GeocodeResponse::class.java)
            ResponseEntity.ok(response)
        } catch (e: TimeoutException) {
            gatewayTimeout()
        } catch (e: PublishFailedException) {
            brokerUnavailable()
        }
    }
}
