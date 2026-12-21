package com.potato.mainservice.kafka

import org.springframework.stereotype.Component
import java.util.concurrent.CompletableFuture
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ExecutionException
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/** The request could not be handed to Kafka (send threw, or delivery failed). */
class PublishFailedException(cause: Throwable) :
    RuntimeException("Failed to publish request to Kafka: ${cause.javaClass.simpleName}", cause)

/**
 * Correlates a Kafka request with its reply on a `*.response` topic.
 *
 * [request] registers the waiter *before* publishing and waits on that same
 * future, so a reply that arrives before the caller starts waiting is never
 * lost; the entry is always removed when the call returns (reply, timeout or
 * publish failure), so late or duplicate replies are simply dropped.
 *
 * Single-instance only: waiters live in this JVM's memory while all
 * main-service instances share the `main-service-group` consumer group, so
 * with two replicas a reply can be consumed by the instance that did not
 * send the request. Scaling out needs reply routing (per-instance reply
 * topic/partition or a shared store) first — see README "Known limitations".
 */
@Component
class PendingRequestStore {

    companion object {
        const val DEFAULT_TIMEOUT_SECONDS = 30L
    }

    private val pending = ConcurrentHashMap<String, CompletableFuture<String>>()

    /**
     * Register [correlationId], run [send] (which publishes the request and may
     * return the Kafka send future), and wait up to [timeoutSeconds] for the reply.
     *
     * @throws TimeoutException no reply in time
     * @throws PublishFailedException [send] threw or its future failed
     */
    fun request(
        correlationId: String,
        timeoutSeconds: Long = DEFAULT_TIMEOUT_SECONDS,
        send: () -> CompletableFuture<*>?,
    ): String {
        val future = CompletableFuture<String>()
        check(pending.putIfAbsent(correlationId, future) == null) {
            "Duplicate correlationId: $correlationId"
        }
        try {
            val sendFuture = try {
                send()
            } catch (e: Exception) {
                throw PublishFailedException(e)
            }
            sendFuture?.whenComplete { _, error ->
                if (error != null) future.completeExceptionally(PublishFailedException(error))
            }
            return try {
                future.get(timeoutSeconds, TimeUnit.SECONDS)
            } catch (e: ExecutionException) {
                throw (e.cause as? PublishFailedException) ?: PublishFailedException(e.cause ?: e)
            }
        } finally {
            pending.remove(correlationId, future)
        }
    }

    /** Deliver a reply; false when nobody is waiting (timed out, duplicate, unknown). */
    fun complete(correlationId: String, response: String): Boolean {
        val future = pending.remove(correlationId) ?: return false
        return future.complete(response)
    }

    fun pendingCount(): Int = pending.size
}
