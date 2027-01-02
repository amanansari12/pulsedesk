"""Tests for the root landing page and readiness topology metadata."""

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import _describe_redis_topology, app


def test_landing_page_returns_html_and_key_links() -> None:
    client = TestClient(app)
    response = client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "X-Request-ID" in response.headers
    assert 'href="/docs" target="_blank" rel="noopener noreferrer"' in response.text
    assert "/health/ready" in response.text
    assert 'id="role-redis"' in response.text
    assert 'id="role-broker"' in response.text
    assert "https://github.com/amanansari12/pulsedesk" in response.text
    assert (
        "https://drive.google.com/file/d/12fcWgS9nRzK6pidfBG6bcr1XWVZWlTHT/view?usp=sharing"
        in response.text
    )


def test_landing_page_is_excluded_from_openapi_schema() -> None:
    schema = app.openapi()
    assert "/" not in schema["paths"]


@pytest.mark.parametrize(
    ("cache_url", "broker_url", "expected"),
    [
        (
            "rediss://default:secret@example-redis.local:6379",
            "rediss://default:secret@example-redis.local:6379/0",
            (
                True,
                "Shared Redis · Cache & limits",
                "Shared Redis · Taskiq streams",
            ),
        ),
        (
            "redis://redis:6379/0",
            "redis://redis:6379/1",
            (
                False,
                "DB 0 · Cache & limits",
                "DB 1 · Taskiq streams",
            ),
        ),
        (
            "rediss://default:secret@cache.example:6379/0",
            "rediss://default:secret@broker.example:6379/0",
            (
                False,
                "Dedicated Redis · Cache & limits",
                "Dedicated Redis · Taskiq streams",
            ),
        ),
    ],
)
def test_describe_redis_topology_hides_secrets(
    monkeypatch: pytest.MonkeyPatch,
    cache_url: str,
    broker_url: str,
    expected: tuple[bool, str, str],
) -> None:
    monkeypatch.setattr(settings, "redis_cache_url", cache_url)
    monkeypatch.setattr(settings, "redis_broker_url", broker_url)

    result = _describe_redis_topology()
    assert result == expected

    joined = " ".join(str(part) for part in result)
    assert "secret" not in joined
    assert "example" not in joined
    assert "redis://" not in joined
    assert "rediss://" not in joined
