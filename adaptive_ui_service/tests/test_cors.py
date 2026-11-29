from fastapi.testclient import TestClient

from adaptive_ui_service.app.main import app

client = TestClient(app)


def test_openproject_origin_is_allowed_for_post_preflight() -> None:
    response = client.options(
        "/intent",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "content-type" in response.headers["access-control-allow-headers"].lower()


def test_unconfigured_origin_is_not_allowed() -> None:
    response = client.options(
        "/intent",
        headers={
            "Origin": "http://evil.example",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert "access-control-allow-origin" not in response.headers
