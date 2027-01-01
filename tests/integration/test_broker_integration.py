"""Real Redis Streams broker integration tests.

Run with:
    TASKIQ_BROKER=redis uv run pytest -m broker_integration
"""

import asyncio
import inspect
import json
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from taskiq_redis import RedisStreamBroker

from app.config import settings
from app.workers.broker import broker
from app.workers.dispatcher import TaskiqJobDispatcher


@pytest.mark.broker_integration
@pytest.mark.asyncio
async def test_app_broker_is_redis_stream_broker_and_dispatches_webhook() -> None:
    """TaskiqJobDispatcher publishes send_webhook messages to Redis Streams."""
    assert settings.taskiq_broker == "redis", (
        "Run broker integration tests with TASKIQ_BROKER=redis"
    )
    assert isinstance(broker, RedisStreamBroker)

    delivery_id = uuid4()
    redis_client = Redis.from_url(settings.redis_broker_url, decode_responses=True)
    added_entry_ids: list[str] = []

    await broker.startup()
    try:
        before = await redis_client.xrevrange(broker.queue_name, count=1)
        raw_last_id = before[0][0] if before else "0-0"
        last_id = (
            raw_last_id.decode("utf-8")
            if isinstance(raw_last_id, bytes)
            else (raw_last_id or "0-0")
        )

        dispatcher = TaskiqJobDispatcher()
        await dispatcher.enqueue_webhook_delivery(delivery_id)

        entries = await redis_client.xrange(
            broker.queue_name,
            min=f"({last_id}",
            max="+",
        )
        matching = [
            (
                entry_id.decode("utf-8") if isinstance(entry_id, bytes) else entry_id,
                fields,
            )
            for entry_id, fields in (entries or [])
            if entry_id is not None and str(delivery_id) in json.dumps(fields)
        ]
        added_entry_ids = [entry_id for entry_id, _ in matching]

        assert len(matching) == 1
        assert "send_webhook" in json.dumps(matching[0][1])
    finally:
        if added_entry_ids:
            await redis_client.xdel(broker.queue_name, *added_entry_ids)
        await broker.shutdown()
        await redis_client.aclose()


@pytest.mark.broker_integration
@pytest.mark.asyncio
async def test_redis_stream_broker_roundtrip_and_ack() -> None:
    """A task enqueued onto RedisStreamBroker is consumed and acknowledged."""
    queue_name = f"taskiq_test_{uuid4().hex}"
    test_broker = RedisStreamBroker(
        url=settings.redis_broker_url,
        queue_name=queue_name,
        consumer_group_name=f"group_{uuid4().hex}",
    )
    redis_client = Redis.from_url(settings.redis_broker_url, decode_responses=True)

    @test_broker.task
    async def ping_task(value: str) -> str:
        return value

    await test_broker.startup()
    try:
        expected = f"hello-{uuid4().hex}"
        await ping_task.kiq(value=expected)

        async def _consume_one() -> bytes:
            async for message in test_broker.listen():
                data = message.data
                ack_result = message.ack()
                if inspect.isawaitable(ack_result):
                    await ack_result
                return data
            raise AssertionError("Broker stream ended without yielding a message.")

        raw_message = await asyncio.wait_for(_consume_one(), timeout=5.0)
        assert expected.encode("utf-8") in raw_message
    finally:
        await test_broker.shutdown()
        await redis_client.delete(queue_name)
        await redis_client.aclose()
