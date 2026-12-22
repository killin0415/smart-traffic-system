package com.potato.mainservice.kafka

import com.fasterxml.jackson.module.kotlin.jacksonObjectMapper
import com.fasterxml.jackson.module.kotlin.readValue
import com.potato.mainservice.domain.ChatMessageResponse
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

class RouteDtosTest {
    private val mapper = jacksonObjectMapper()

    @Test
    fun `route item reads polyline and parking status from the python reply`() {
        val json = """
            {"path":[1,2],"edges":[10],"coordinates":[[25.0,121.5],[25.1,121.6]],
             "polyline":[[25.0,121.5],[25.05,121.55],[25.1,121.6]],
             "road_names":["測試路"],"estimated_time_min":3.5,"distance_km":1.2,
             "speed_cameras":[],"parking_suggestions":[],"parking_status":"unavailable"}
        """.trimIndent()

        val item: RouteItem = mapper.readValue(json)

        assertEquals(3, item.polyline.size)
        assertEquals("unavailable", item.parkingStatus)
        val out = mapper.writeValueAsString(item)
        assert(out.contains("\"parkingStatus\":\"unavailable\"")) { out }
    }

    @Test
    fun `parking status is optional`() {
        val item: RouteItem = mapper.readValue(
            """{"path":[],"edges":[],"estimated_time_min":0,"distance_km":0}"""
        )
        assertNull(item.parkingStatus)
        assertNull(item.timeBreakdown)
        assertEquals(0.0, item.queueDelayMin)
        assertTrue(item.queueCameras.isEmpty())
        assertNull(mapper.readValue<RouteResponse>("""{"routes":[{}]}""").queueBaseline)
        val oldComparison = mapper.readValue<RouteResponse>("""{"queue_baseline":{"edges":[10]}}""")
        assertTrue(oldComparison.queueBaseline!!.queueCameras.isEmpty())
    }

    @Test
    fun `moved endpoints reach the client in camelCase and default to none`() {
        val json = """{"routes":[],"endpoint_adjustments":[
            {"endpoint":"destination","latitude":25.063552,"longitude":121.5530219,"distance_m":378}]}"""

        val response: RouteResponse = mapper.readValue(json)

        val tree = mapper.valueToTree<com.fasterxml.jackson.databind.JsonNode>(response)
        val moved = tree["endpointAdjustments"].single()
        assertEquals("destination", moved["endpoint"].asText())
        assertEquals(25.063552, moved["latitude"].asDouble())
        assertEquals(121.5530219, moved["longitude"].asDouble())
        assertEquals(378, moved["distanceM"].asInt())
        assertFalse(tree.has("endpoint_adjustments"))
        assertTrue(mapper.readValue<RouteResponse>("""{"routes":[]}""").endpointAdjustments.isEmpty())
    }

    private val camera = """
        {
          "camera_id":"T000262","name":"測試路口","latitude":25.04155,"longitude":121.54385,
          "state":"congested","traffic_level":"heavy","consecutive_uncleared":2,"penalty_min":1.5,
          "penalty_seconds":90.0,"approach_edge_id":10,
          "cycles":[
            {"green_start":"2026-01-01T01:00:00Z","green_end":"2026-01-01T01:00:30Z",
             "queued_at_green_start":8,"crossed_during_green":5,"remaining_at_green_end":3,"uncleared":true},
            {"green_start":"2026-01-01T01:01:30Z","green_end":"2026-01-01T01:02:00Z",
             "queued_at_green_start":6,"crossed_during_green":4,"remaining_at_green_end":2,"uncleared":true,
             "future_field":1}],
          "observed_at":"2026-01-01T01:02:00Z","snapshot_url":"/cctv/cameras/T000262/snapshot.jpg",
          "approach_coordinates":[[25.04,121.54],[25.04155,121.54385]],"extra":null
        }
    """.trimIndent()

    @Test
    fun `queue evidence survives route and chat responses in both naming conventions`() {
        val payload = """
            {"routes":[{"queue_delay_min":1.5,"queue_cameras":[$camera],"estimated_time_min":4.0,
              "time_breakdown":{"driving_seconds":110.0,"signal_count":2,"signal_seconds":40.0,
                                "queue_seconds":90.0,"future_field":true}}],
             "queue_baseline":{"edges":[10],"coordinates":[[25.04,121.54],[25.04155,121.54385]],
              "polyline":[[25.04,121.54],[25.041,121.541],[25.04155,121.54385]],
              "estimated_time_min":4.0,"estimated_time_min_without_queue":2.5,"rerouted":false,
              "queue_cameras":[$camera],"future_field":true}}
        """.trimIndent()
        val route: RouteResponse = mapper.readValue(payload)
        val item = route.routes.single()
        val cam = item.queueCameras.single()
        assertEquals(1.5, item.queueDelayMin)
        assertEquals("T000262", cam.cameraId)
        assertEquals("測試路口", cam.name)
        assertEquals(25.04155, cam.latitude)
        assertEquals(121.54385, cam.longitude)
        assertEquals("congested", cam.state)
        assertEquals(2, cam.consecutiveUncleared)
        assertEquals(1.5, cam.penaltyMin)
        assertEquals("/cctv/cameras/T000262/snapshot.jpg", cam.snapshotUrl)
        assertEquals("2026-01-01T01:02:00Z", cam.observedAt)
        assertEquals(2, cam.cycles.size)
        assertEquals(
            QueueCycle("2026-01-01T01:00:00Z", "2026-01-01T01:00:30Z", 8, 5, 3, true),
            cam.cycles.first(),
        )
        val baseline = requireNotNull(route.queueBaseline)
        assertEquals(listOf(10), baseline.edges)
        assertEquals(3, baseline.polyline.size)
        assertEquals(2, cam.approachCoordinates.size)
        assertEquals(cam.approachCoordinates, baseline.coordinates)
        assertEquals(4.0, baseline.estimatedTimeMin)
        assertEquals(2.5, baseline.estimatedTimeMinWithoutQueue)
        assertFalse(baseline.rerouted)
        assertEquals(cam, baseline.queueCameras.single())

        val http = mapper.writeValueAsString(route)
        assertEquals(route, mapper.readValue<RouteResponse>(http))
        for (json in listOf(payload, http)) {
            val chat = mapper.readTree("""{"reply":"ok","route_payload":$json}""")
            val parsed = mapper.treeToValue(chat["route_payload"], RouteResponse::class.java)
            assertEquals(route, parsed)
            val response = mapper.writeValueAsString(ChatMessageResponse("ok", emptyList(), parsed))
            assertEquals(mapper.readTree(http), mapper.readTree(response)["routeResult"])
        }
        val tree = mapper.readTree(http)
        assertEquals(1.5, tree["routes"][0]["queueDelayMin"].asDouble())
        val times = tree["routes"][0].path("timeBreakdown")
        assertEquals(110.0, times.path("drivingSeconds").asDouble())
        assertEquals(2, times.path("signalCount").asInt())
        assertEquals(40.0, times.path("signalSeconds").asDouble())
        assertEquals(90.0, times.path("queueSeconds").asDouble())
        assertEquals("heavy", tree["routes"][0]["queueCameras"][0].path("trafficLevel").asText())
        assertEquals("heavy", tree["queueBaseline"]["queueCameras"][0].path("trafficLevel").asText())
        assertEquals(90.0, tree["routes"][0]["queueCameras"][0].path("penaltySeconds").asDouble())
        assertEquals(10, tree["queueBaseline"]["queueCameras"][0].path("approachEdgeId").asInt())
        assertFalse(http.contains("time_breakdown"))
        assertFalse(http.contains("traffic_level"))
        assertEquals(2.5, tree["queueBaseline"]["estimatedTimeMinWithoutQueue"].asDouble())
        assertEquals(5, tree["queueBaseline"]["queueCameras"][0]["cycles"][0]["crossedDuringGreen"].asInt())
        assertFalse(http.contains("queue_"))
        assertFalse(http.contains("snapshot_url"))
    }

    @Test
    fun `offline and stale cameras have no snapshot or cycles and do not erase neighbours`() {
        val payload = """
            {"queue_cameras":[
             {"camera_id":"A","state":"offline","snapshot_url":null,"cycles":[]},
             {"camera_id":"B","state":"stale","cycles":[]},$camera]}
        """.trimIndent()
        val item: RouteItem = mapper.readValue(payload)
        assertEquals(listOf("offline", "stale", "congested"), item.queueCameras.map { it.state })
        item.queueCameras.take(2).forEach {
            assertNull(it.snapshotUrl)
            assertNull(it.trafficLevel)
            assertTrue(it.cycles.isEmpty())
        }
        assertEquals(2, item.queueCameras.last().cycles.size)
    }
}
