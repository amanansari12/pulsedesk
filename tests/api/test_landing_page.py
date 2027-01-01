"""Tests for the root landing page served by FastAPI."""

from fastapi.testclient import TestClient

from app.main import app


def test_landing_page_returns_html_and_key_links() -> None:
    client = TestClient(app)
    response = client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "X-Request-ID" in response.headers
    assert 'href="/docs" target="_blank" rel="noopener noreferrer"' in response.text
    assert "/health/ready" in response.text
    assert "https://github.com/amanansari12/pulsedesk" in response.text
    assert (
        "https://drive.google.com/file/d/12fcWgS9nRzK6pidfBG6bcr1XWVZWlTHT/view?usp=sharing"
        in response.text
    )


def test_landing_page_is_excluded_from_openapi_schema() -> None:
    schema = app.openapi()
    assert "/" not in schema["paths"]
