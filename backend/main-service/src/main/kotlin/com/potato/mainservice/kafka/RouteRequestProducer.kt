package com.potato.mainservice.kafka

import com.fasterxml.jackson.databind.ObjectMapper
import org.springframework.kafka.core.KafkaTemplate
import org.springframework.kafka.support.SendResult
import java.util.concurrent.CompletableFuture
import org.springframework.stereotype.Component

@Component
class RouteRequestProducer(
    private val kafkaTemplate: KafkaTemplate<String, String>,
    private val objectMapper: ObjectMapper,
) {

    companion object {
        const val TOPIC = "route.request"
    }

    fun send(
        correlationId: String,
        originLat: Double,
        originLng: Double,
        destLat: Double,
        destLng: Double,
        topK: Int,
    ): CompletableFuture<SendResult<String, String>> {
        val payload = objectMapper.writeValueAsString(
            mapOf(
                "correlation_id" to correlationId,
                "origin_lat" to originLat,
                "origin_lng" to originLng,
                "dest_lat" to destLat,
                "dest_lng" to destLng,
                "top_k" to topK,
            )
        )
        return kafkaTemplate.send(TOPIC, correlationId, payload)
    }
}
