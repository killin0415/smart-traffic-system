package com.potato.mainservice.controller

import org.springframework.http.HttpStatus
import org.springframework.http.MediaType
import org.springframework.http.ResponseEntity

internal val JSON_UTF8: MediaType = MediaType.parseMediaType("application/json;charset=UTF-8")

internal fun errorResponse(status: HttpStatus, message: String): ResponseEntity<Any> =
    ResponseEntity.status(status).contentType(JSON_UTF8).body(mapOf("error" to message))

internal fun gatewayTimeout(): ResponseEntity<Any> =
    errorResponse(HttpStatus.GATEWAY_TIMEOUT, "Multiagent service did not respond within 30 seconds")

internal fun brokerUnavailable(): ResponseEntity<Any> =
    errorResponse(HttpStatus.SERVICE_UNAVAILABLE, "Message broker unavailable — request was not sent")
