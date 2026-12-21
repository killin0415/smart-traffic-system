package com.potato.mainservice.controller

import com.fasterxml.jackson.databind.ObjectMapper
import com.potato.mainservice.domain.ChatMessageRequest
import com.potato.mainservice.domain.ChatMessageResponse
import com.potato.mainservice.kafka.ChatRequestProducer
import com.potato.mainservice.kafka.PendingRequestStore
import com.potato.mainservice.kafka.PublishFailedException
import com.potato.mainservice.kafka.RouteResponse
import org.slf4j.LoggerFactory
import org.springframework.http.ResponseEntity
import org.springframework.web.bind.annotation.*
import java.util.UUID
import java.util.concurrent.TimeoutException

@RestController
@RequestMapping("/api/v1/chat")
class ChatController(
    private val chatRequestProducer: ChatRequestProducer,
    private val pendingRequestStore: PendingRequestStore,
    private val objectMapper: ObjectMapper,
) {

    private val log = LoggerFactory.getLogger(ChatController::class.java)

    @PostMapping("/message", produces = ["application/json;charset=UTF-8"])
    fun sendMessage(@RequestBody request: ChatMessageRequest): ResponseEntity<Any> {
        val correlationId = UUID.randomUUID().toString()

        return try {
            val responseJson: String = pendingRequestStore.request(correlationId, PendingRequestStore.DEFAULT_TIMEOUT_SECONDS) {
                chatRequestProducer.send(correlationId, request.session_id, request.content)
            }
            val responseMap = objectMapper.readTree(responseJson)

            val routeResult = responseMap["route_payload"]?.takeUnless { it.isNull }?.let { node ->
                try {
                    objectMapper.treeToValue(node, RouteResponse::class.java)
                } catch (e: Exception) {
                    log.warn(
                        "[ChatController] route_payload failed to deserialize ({}): {}",
                        e.javaClass.simpleName,
                        e.message,
                    )
                    null
                }
            }

            val response = ChatMessageResponse(
                reply = responseMap["reply"]?.asText() ?: "",
                suggested_actions = responseMap["suggested_actions"]
                    ?.map { it.asText() } ?: emptyList(),
                routeResult = routeResult,
            )
            ResponseEntity.ok(response)
        } catch (e: TimeoutException) {
            gatewayTimeout()
        } catch (e: PublishFailedException) {
            brokerUnavailable()
        }
    }
}
