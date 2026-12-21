package com.potato.mainservice.kafka

import org.apache.kafka.clients.consumer.ConsumerRecord
import org.slf4j.LoggerFactory
import org.springframework.kafka.annotation.KafkaListener
import org.springframework.stereotype.Component

/**
 * Bridges `geocode.response` back to the waiting HTTP request. Logs carry the
 * correlation id and payload size only — payloads can contain addresses,
 * trips or chat text.
 */
@Component
class GeocodeResponseConsumer(
    private val pendingRequestStore: PendingRequestStore,
) {

    private val log = LoggerFactory.getLogger(GeocodeResponseConsumer::class.java)

    @KafkaListener(topics = ["geocode.response"], groupId = "main-service-group")
    fun onGeocodeResponse(record: ConsumerRecord<String, String>) {
        val correlationId = record.key()
        if (correlationId == null) {
            log.warn("[GeocodeResponseConsumer] Record key is null, cannot correlate response")
            return
        }
        val value = record.value()
        if (value == null) {
            log.warn("[GeocodeResponseConsumer] Empty value for correlationId={}, dropping", correlationId)
            return
        }

        val matched = pendingRequestStore.complete(correlationId, value)
        if (matched) {
            log.info("[GeocodeResponseConsumer] correlationId={} matched ({} chars)", correlationId, value.length)
        } else {
            log.info(
                "[GeocodeResponseConsumer] No pending request for correlationId={} — likely already timed out, dropping",
                correlationId,
            )
        }
    }
}
