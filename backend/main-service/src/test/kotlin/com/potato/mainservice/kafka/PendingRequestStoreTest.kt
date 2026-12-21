package com.potato.mainservice.kafka

import org.junit.jupiter.api.Assertions.*
import org.junit.jupiter.api.BeforeEach
import org.junit.jupiter.api.Test
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

class PendingRequestStoreTest {

    private lateinit var store: PendingRequestStore

    @BeforeEach
    fun setUp() {
        store = PendingRequestStore()
    }

    @Test
    fun `reply that arrives before the caller waits is delivered`() {
        // The "consumer" completes synchronously inside send(), i.e. before
        // request() reaches future.get() — the race the review reproduced.
        val response = store.request("corr-fast", 5) {
            assertTrue(store.complete("corr-fast", """{"reply":"instant"}"""))
            null
        }
        assertEquals("""{"reply":"instant"}""", response)
        assertEquals(0, store.pendingCount())
    }

    @Test
    fun `reply from another thread after waiting starts is delivered`() {
        val sent = CountDownLatch(1)
        Thread {
            sent.await(5, TimeUnit.SECONDS)
            Thread.sleep(50)
            store.complete("corr-1", """{"reply":"world"}""")
        }.start()

        val response = store.request("corr-1", 5) {
            sent.countDown()
            null
        }
        assertEquals("""{"reply":"world"}""", response)
    }

    @Test
    fun `synchronous send failure throws PublishFailedException and leaves nothing pending`() {
        assertThrows(PublishFailedException::class.java) {
            store.request("corr-sync", 5) { throw IllegalStateException("broker down") }
        }
        assertEquals(0, store.pendingCount())
        // A late reply for the failed request is not matched.
        assertFalse(store.complete("corr-sync", "late"))
    }

    @Test
    fun `asynchronous send failure is reported without waiting for the timeout`() {
        val started = System.nanoTime()
        assertThrows(PublishFailedException::class.java) {
            store.request("corr-async", 30) {
                CompletableFuture.failedFuture<Any>(RuntimeException("delivery failed"))
            }
        }
        assertTrue(TimeUnit.NANOSECONDS.toSeconds(System.nanoTime() - started) < 5)
        assertEquals(0, store.pendingCount())
    }

    @Test
    fun `timeout throws TimeoutException and removes the waiter`() {
        assertThrows(TimeoutException::class.java) {
            store.request("corr-slow", 1) { null }
        }
        assertEquals(0, store.pendingCount())
        assertFalse(store.complete("corr-slow", "too late"))
    }

    @Test
    fun `duplicate reply is ignored`() {
        val response = store.request("corr-dup", 5) {
            assertTrue(store.complete("corr-dup", "first"))
            assertFalse(store.complete("corr-dup", "second"))
            null
        }
        assertEquals("first", response)
    }

    @Test
    fun `complete with unknown correlationId should return false`() {
        assertFalse(store.complete("unknown-id", """{"reply":"hello"}"""))
    }

    @Test
    fun `duplicate correlationId in flight is rejected`() {
        val inner = CountDownLatch(1)
        val outer = Thread {
            runCatching { store.request("corr-x", 2) { inner.countDown(); null } }
        }
        outer.start()
        inner.await(5, TimeUnit.SECONDS)
        assertThrows(IllegalStateException::class.java) {
            store.request("corr-x", 1) { null }
        }
        outer.join()
    }
}
