from datetime import date

import pytest
import requests
from fastapi.testclient import TestClient

from app.api.deps import WEATHER_REQUESTS_PER_IP_PER_MINUTE
from app.api.live import origin_allowed
from app.core.exceptions import ExternalSourceError
from app.core.middleware import MAX_BODY_BYTES
from app.data_sources.weather import DailyWeatherRecord
from app.main import app
from app.services import weather_forecast
from app.services.weather_forecast import get_weather_risk_forecast


client = TestClient(app)

NAIROBI = {"latitude": -1.286389, "longitude": 36.817223}


class CountingUpstream:
    def __init__(self) -> None:
        self.calls = 0
        self.fail = False

    def __call__(self, latitude: float, longitude: float, forecast_days: int):
        self.calls += 1

        if self.fail:
            raise requests.ConnectionError("upstream down")

        return [
            DailyWeatherRecord(
                latitude=latitude,
                longitude=longitude,
                forecast_date=date(2026, 5, 25),
                max_temperature_c=36,
                min_temperature_c=18,
                precipitation_mm=0,
            )
        ]


@pytest.fixture
def upstream(monkeypatch):
    fake = CountingUpstream()
    monkeypatch.setattr(
        "app.services.weather_forecast.fetch_open_meteo_daily_forecast", fake
    )
    return fake


def test_weather_answers_are_cached_and_shared_by_nearby_points(upstream):
    first = get_weather_risk_forecast(**NAIROBI, forecast_days=3)
    again = get_weather_risk_forecast(**NAIROBI, forecast_days=3)
    nearby = get_weather_risk_forecast(
        latitude=-1.2871, longitude=36.8169, forecast_days=3
    )

    assert first == again == nearby
    assert upstream.calls == 1

    get_weather_risk_forecast(**NAIROBI, forecast_days=5)
    get_weather_risk_forecast(latitude=-4.0435, longitude=39.6682, forecast_days=3)

    assert upstream.calls == 3, "another horizon or another town is its own call"


def test_cached_weather_expires(upstream, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(weather_forecast.time, "monotonic", lambda: clock[0])

    get_weather_risk_forecast(**NAIROBI)
    clock[0] += weather_forecast.CACHE_TTL_SECONDS + 1
    get_weather_risk_forecast(**NAIROBI)

    assert upstream.calls == 2


def test_upstream_failure_serves_a_recent_answer_then_reports_cleanly(
    upstream, monkeypatch
):
    clock = [1000.0]
    monkeypatch.setattr(weather_forecast.time, "monotonic", lambda: clock[0])

    known = get_weather_risk_forecast(**NAIROBI)
    upstream.fail = True
    clock[0] += weather_forecast.CACHE_TTL_SECONDS + 1

    assert get_weather_risk_forecast(**NAIROBI) == known, "stale beats an error"

    clock[0] += weather_forecast.STALE_TTL_SECONDS

    with pytest.raises(ExternalSourceError):
        get_weather_risk_forecast(**NAIROBI)


def test_weather_cache_stays_bounded(upstream, monkeypatch):
    monkeypatch.setattr(weather_forecast, "MAX_CACHE_ENTRIES", 5)

    for step in range(12):
        get_weather_risk_forecast(latitude=float(step), longitude=30.0)

    assert len(weather_forecast._cache) == 5


def test_weather_endpoint_reports_upstream_failure_as_bad_gateway(upstream):
    upstream.fail = True

    response = client.get("/weather/forecast", params=NAIROBI)

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "EXTERNAL_SOURCE_ERROR"
    assert "upstream down" not in response.text


@pytest.mark.parametrize(
    "params",
    [
        {"latitude": 91, "longitude": 36.8},
        {"latitude": -1.28, "longitude": 181},
        {"latitude": -1.28, "longitude": 36.8, "forecast_days": 0},
        {"latitude": -1.28, "longitude": 36.8, "forecast_days": 400},
        {"latitude": "nan", "longitude": 36.8},
    ],
)
def test_weather_endpoint_rejects_out_of_range_input(upstream, params):
    response = client.get("/weather/forecast", params=params)

    assert response.status_code == 422
    assert upstream.calls == 0, "bad input never reaches the upstream service"


def test_weather_endpoints_are_rate_limited_per_address(upstream):
    for _ in range(WEATHER_REQUESTS_PER_IP_PER_MINUTE):
        assert client.get("/weather/forecast", params=NAIROBI).status_code == 200

    assert client.get("/weather/forecast", params=NAIROBI).status_code == 429
    assert (
        client.get("/county-weather/forecast", params={"county": "Nairobi"}).status_code
        == 429
    ), "the three weather routes share one budget"
    assert client.get("/health").status_code == 200, "other routes are unaffected"


def test_every_response_carries_baseline_security_headers():
    for path in ("/health", "/counties", "/no-such-route"):
        headers = client.get(path).headers

        assert headers["x-content-type-options"] == "nosniff"
        assert headers["x-frame-options"] == "DENY"
        assert headers["referrer-policy"] == "no-referrer"


@pytest.mark.parametrize(
    "origin",
    [
        "https://sarateal.simonmapper.co.ke",
        "https://sarateal-frontend.vercel.app",
        "https://sarateal-frontend-git-main-team.vercel.app",
        "http://localhost:5173",
    ],
)
def test_the_site_and_its_previews_may_call_the_api(origin):
    response = client.get("/health", headers={"Origin": origin})

    assert response.headers["access-control-allow-origin"] == origin
    assert origin_allowed(origin), "the live socket follows the same list"


@pytest.mark.parametrize(
    "origin",
    [
        "http://sarateal.simonmapper.co.ke",
        "https://sarateal.simonmapper.co.ke.evil.example",
        "https://evil-sarateal-frontend.vercel.app",
        "https://evil.example",
    ],
)
def test_look_alike_sites_may_not_call_the_api(origin):
    response = client.get("/health", headers={"Origin": origin})

    assert "access-control-allow-origin" not in response.headers
    assert not origin_allowed(origin)


def test_reference_data_is_cacheable_and_everything_else_is_not():
    for path in ("/counties", "/products", "/markets"):
        assert "max-age=3600" in client.get(path).headers["cache-control"]

    assert client.get("/health").headers["cache-control"] == "no-store"
    assert client.get("/receipts/keys").headers["cache-control"] == "no-store"
    assert client.get("/no-such-route").headers["cache-control"] == "no-store"


def test_large_reference_responses_are_compressed():
    response = client.get("/counties", headers={"Accept-Encoding": "gzip"})

    assert response.headers.get("content-encoding") == "gzip"
    assert len(response.json()) == 47


def test_oversized_request_bodies_are_refused_before_processing():
    response = client.post(
        "/receipts/verify",
        content=b"x" * (MAX_BODY_BYTES + 1),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json()["error"]["message"] == "Request body is too large."


def test_oversized_chunked_bodies_are_refused_too():
    def chunks():
        for _ in range(MAX_BODY_BYTES // 65536 + 2):
            yield b"x" * 65536

    response = client.post(
        "/receipts/verify",
        content=chunks(),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413


def test_unexpected_errors_are_logged_but_not_leaked(monkeypatch, caplog):
    def explode(*args, **kwargs):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr("app.api.weather.get_weather_risk_forecast", explode)
    quiet_client = TestClient(app, raise_server_exceptions=False)

    with caplog.at_level("ERROR"):
        response = quiet_client.get("/weather/forecast", params=NAIROBI)

    assert response.status_code == 500
    assert "secret internal detail" not in response.text
    assert any(
        "Unhandled error on GET /weather/forecast" in record.getMessage()
        for record in caplog.records
    )
