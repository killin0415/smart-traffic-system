package com.potato.mainservice.kafka

import org.apache.kafka.clients.consumer.ConsumerRecord
import org.slf4j.LoggerFactory
import org.springframework.kafka.annotation.KafkaListener
import org.springframework.stereotype.Component

/**
 * Bridges `chat.response` back to the waiting HTTP request. Logs carry the
 * correlation id and payload size only — payloads can contain addresses,
 * trips or chat text.
 */
@Component
class ChatResponseConsumer(
    private val pendingRequestStore: PendingRequestStore,
) {

    private val log = LoggerFactory.getLogger(ChatResponseConsumer::class.java)

    @KafkaListener(topics = ["chat.response"], groupId = "main-service-group")
    fun onChatResponse(record: ConsumerRecord<String, String>) {
        val correlationId = record.key()
        if (correlationId == null) {
            log.warn("[ChatResponseConsumer] Record key is null, cannot correlate response")
            return
        }
        val value = record.value()
        if (value == null) {
            log.warn("[ChatResponseConsumer] Empty value for correlationId={}, dropping", correlationId)
            return
        }

        val matched = pendingRequestStore.complete(correlationId, value)
        if (matched) {
            log.info("[ChatResponseConsumer] correlationId={} matched ({} chars)", correlationId, value.length)
        } else {
            log.info(
                "[ChatResponseConsumer] No pending request for correlationId={} — likely already timed out, dropping",
                correlationId,
            )
        }
    }
}
