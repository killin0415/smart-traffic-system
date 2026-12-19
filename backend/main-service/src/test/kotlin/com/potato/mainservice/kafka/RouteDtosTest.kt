package com.potato.mainservice.kafka

import com.fasterxml.jackson.module.kotlin.jacksonObjectMapper
import com.fasterxml.jackson.module.kotlin.readValue
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNull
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
    }
}
