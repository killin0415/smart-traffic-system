package com.potato.mainservice.controller

import org.apache.kafka.common.TopicPartition
import org.junit.jupiter.api.BeforeEach
import org.junit.jupiter.api.Test
import org.mockito.kotlin.mock
import org.mockito.kotlin.whenever
import org.springframework.kafka.config.KafkaListenerEndpointRegistry
import org.springframework.kafka.listener.MessageListenerContainer
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.get
import org.springframework.test.web.servlet.setup.MockMvcBuilders

class HealthControllerTest {

    private lateinit var mockMvc: MockMvc
    private lateinit var registry: KafkaListenerEndpointRegistry
    private lateinit var multiagent: MultiagentHealthClient
    private lateinit var container: MessageListenerContainer

    @BeforeEach
    fun setUp() {
        registry = mock()
        multiagent = mock()
        container = mock()
        whenever(registry.listenerContainers).thenReturn(listOf(container))
        mockMvc = MockMvcBuilders.standaloneSetup(HealthController(registry, multiagent)).build()
    }

    private fun listenersReady(ready: Boolean) {
        whenever(container.isRunning).thenReturn(true)
        whenever(container.assignedPartitions).thenReturn(
            if (ready) listOf(TopicPartition("route.response", 0)) else emptyList()
        )
    }

    @Test
    fun `GET health is 200 SERVING when listeners are assigned and multiagent is ready`() {
        listenersReady(true)
        whenever(multiagent.isReady()).thenReturn(true)
        mockMvc.get("/health").andExpect {
            status { isOk() }
            jsonPath("$.main_service") { value("SERVING") }
            jsonPath("$.checks.kafka_listeners") { value(true) }
            jsonPath("$.checks.multiagent_service") { value(true) }
        }
    }

    @Test
    fun `GET health is 503 while reply listeners have no partitions`() {
        listenersReady(false)
        whenever(multiagent.isReady()).thenReturn(true)
        mockMvc.get("/health").andExpect {
            status { isServiceUnavailable() }
            jsonPath("$.main_service") { value("NOT_SERVING") }
            jsonPath("$.checks.kafka_listeners") { value(false) }
        }
    }

    @Test
    fun `GET health is 503 while multiagent is not ready`() {
        listenersReady(true)
        whenever(multiagent.isReady()).thenReturn(false)
        mockMvc.get("/health").andExpect {
            status { isServiceUnavailable() }
            jsonPath("$.checks.multiagent_service") { value(false) }
        }
    }

    @Test
    fun `multiagent check is skipped when disabled`() {
        listenersReady(true)
        whenever(multiagent.isReady()).thenReturn(null)
        mockMvc.get("/api/v1/health").andExpect {
            status { isOk() }
            jsonPath("$.checks.multiagent_service") { doesNotExist() }
        }
    }

    @Test
    fun `GET health live is always 200`() {
        listenersReady(false)
        mockMvc.get("/health/live").andExpect {
            status { isOk() }
            jsonPath("$.main_service") { value("SERVING") }
        }
    }
}
