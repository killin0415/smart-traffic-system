"""
Kafka producer utility for agent-service.
Used to publish processed results (e.g., route recommendations, alerts) back to Kafka.

The confluent-kafka Producer is thread-safe; consumer worker threads share
one instance. Each publish waits for delivery at most FLUSH_TIMEOUT_SECONDS
so a slow or unreachable broker can't stall a worker indefinitely.
"""
import json
import logging
import os

from confluent_kafka import Producer

logger = logging.getLogger(__name__)

FLUSH_TIMEOUT_SECONDS = float(os.getenv("KAFKA_PRODUCER_FLUSH_TIMEOUT_SECONDS", "5"))

_producer: Producer | None = None


def _build_config() -> dict:
    return {
        "bootstrap.servers": os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"),
    }


def get_producer() -> Producer:
    """Get or create the Kafka producer singleton."""
    global _producer
    if _producer is None:
        _producer = Producer(_build_config())
        logger.info("[Kafka Producer] Initialized")
    return _producer


def _delivery_report(err, msg):
    if err is not None:
        logger.error("[Kafka Producer] Delivery failed: %s", err)
    else:
        logger.debug("[Kafka Producer] Delivered to %s[%s]", msg.topic(), msg.partition())


def publish_message(topic: str, key: str, value: dict):
    """
    Publish a message to a Kafka topic and wait (bounded) for delivery.

    Args:
        topic: Kafka topic name
        key: Message key (e.g., session_id or node_id)
        value: Message payload as a dictionary
    """
    producer = get_producer()
    kwargs = dict(
        topic=topic,
        key=key.encode("utf-8"),
        value=json.dumps(value).encode("utf-8"),
        callback=_delivery_report,
    )
    try:
        producer.produce(**kwargs)
    except BufferError:
        # Local queue full: serve delivery callbacks to make room, retry once.
        producer.poll(1.0)
        producer.produce(**kwargs)
    remaining = producer.flush(FLUSH_TIMEOUT_SECONDS)
    if isinstance(remaining, int) and remaining > 0:
        logger.warning(
            "[Kafka Producer] %d message(s) still queued after %.1fs flush (topic=%s)",
            remaining, FLUSH_TIMEOUT_SECONDS, topic,
        )
