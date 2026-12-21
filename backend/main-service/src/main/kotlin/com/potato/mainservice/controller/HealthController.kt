package com.potato.mainservice.controller

import org.springframework.beans.factory.annotation.Value
import org.springframework.http.HttpStatus
import org.springframework.http.ResponseEntity
import org.springframework.kafka.config.KafkaListenerEndpointRegistry
import org.springframework.stereotype.Component
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.RestController
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.time.Duration

/** Asks multiagent-service whether it can answer requests (its `/health`). */
@Component
class MultiagentHealthClient(
    @Value("\${multiagent.health-url:http://localhost:8000/health}") private val healthUrl: String,
) {
    private val http: HttpClient = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build()

    /** null when the check is disabled (blank URL). */
    fun isReady(): Boolean? {
        if (healthUrl.isBlank()) return null
        return try {
            val request = HttpRequest.newBuilder(URI.create(healthUrl))
                .timeout(Duration.ofSeconds(2))
                .GET()
                .build()
            http.send(request, HttpResponse.BodyHandlers.discarding()).statusCode() == 200
        } catch (e: Exception) {
            if (e is InterruptedException) Thread.currentThread().interrupt()
            false
        }
    }
}

/**
 * `/health/live` — the JVM serves HTTP.
 * `/health` (also `/api/v1/health` for the frontend proxy) — readiness: every
 * Kafka reply listener is running with partitions assigned, and
 * multiagent-service reports ready. 503 until then, so callers don't send
 * requests that would be dropped or time out during a cold start.
 */
@RestController
class HealthController(
    private val listenerRegistry: KafkaListenerEndpointRegistry,
    private val multiagentHealthClient: MultiagentHealthClient,
) {

    data class HealthStatus(
        val main_service: String,
        val checks: Map<String, Boolean> = emptyMap(),
    )

    @GetMapping("/health/live")
    fun liveness(): HealthStatus = HealthStatus(main_service = "SERVING")

    @GetMapping("/health", "/api/v1/health")
    fun readiness(): ResponseEntity<HealthStatus> {
        val containers = listenerRegistry.listenerContainers
        val checks = linkedMapOf(
            "kafka_listeners" to (
                containers.isNotEmpty() &&
                    containers.all { it.isRunning && !it.assignedPartitions.isNullOrEmpty() }
                ),
        )
        multiagentHealthClient.isReady()?.let { checks["multiagent_service"] = it }

        val ready = checks.values.all { it }
        val body = HealthStatus(main_service = if (ready) "SERVING" else "NOT_SERVING", checks = checks)
        return ResponseEntity.status(if (ready) HttpStatus.OK else HttpStatus.SERVICE_UNAVAILABLE).body(body)
    }
}
