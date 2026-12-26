"""Shared-state tests against a real Redis: the query cache and the fleet-wide trace
store, as two API replicas would use them.

Skipped unless GEOGLOBE_TEST_REDIS_URL is set (CI starts one):

    docker run -d --rm -p 56379:6379 redis:7-alpine
    GEOGLOBE_TEST_REDIS_URL=redis://localhost:56379/15 pytest tests/test_redis_integration.py
"""

import os
import time

import pytest

URL = os.environ.get("GEOGLOBE_TEST_REDIS_URL")
pytestmark = pytest.mark.skipif(not URL, reason="GEOGLOBE_TEST_REDIS_URL not set")


@pytest.fixture()
def flushed():
    import redis

    client = redis.Redis.from_url(URL)  # type: ignore[arg-type]
    client.flushdb()
    yield
    client.flushdb()


def test_query_cache_is_shared_and_expires(flushed):
    from geoglobe_api.cache import RedisCache

    replica_a, replica_b = RedisCache(URL), RedisCache(URL)  # type: ignore[arg-type]
    replica_a.set("geo:k", '{"count": 1}', ttl_s=1)
    assert replica_b.get("geo:k") == '{"count": 1}'
    time.sleep(1.2)
    assert replica_b.get("geo:k") is None


def test_trace_store_is_shared_and_bounded(flushed):
    from geoglobe_api.tracing import RedisTraceStore, TraceRecorder

    replica_a = RedisTraceStore.from_url(URL, capacity=3)  # type: ignore[arg-type]
    replica_b = RedisTraceStore.from_url(URL, capacity=3)  # type: ignore[arg-type]
    ids = []
    for i, store in enumerate([replica_a, replica_b, replica_a, replica_b]):
        rec = TraceRecorder(f"q{i}")
        rec.record_tool("fly_to", "scene", {}, False)
        ids.append(rec.trace.id)
        store.add(rec.finish())

    listed = replica_a.list()
    assert [t["query"] for t in listed] == ["q3", "q2", "q1"]  # newest first, bounded
    assert replica_b.get(ids[0]) is None  # evicted
    assert replica_b.get(ids[3])["tool_calls"][0]["name"] == "fly_to"


def test_question_quota_is_shared_across_replicas(flushed):
    from geoglobe_api.quota import RedisQuota

    now = [1_000_040.0]
    replica_a = RedisQuota(URL, clock=lambda: now[0])  # type: ignore[arg-type]
    replica_b = RedisQuota(URL, clock=lambda: now[0])  # type: ignore[arg-type]
    assert replica_a.hit("agent:alice", 2, 60).allowed
    assert replica_b.hit("agent:alice", 2, 60).allowed
    refused = replica_a.hit("agent:alice", 2, 60)
    assert not refused.allowed and refused.retry_after_s == 40
    assert replica_b.hit("agent:bob", 2, 60).allowed
    now[0] += 41
    assert replica_b.hit("agent:alice", 2, 60).allowed
