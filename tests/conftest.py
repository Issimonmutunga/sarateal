import pytest

from app.api.deps import reset_weather_rate_limit
from app.services.weather_forecast import reset_weather_cache


@pytest.fixture(autouse=True)
def _fresh_weather_state():
    """Weather answers are cached and rate-limited in memory; isolate tests."""

    reset_weather_cache()
    reset_weather_rate_limit()
    yield
    reset_weather_cache()
    reset_weather_rate_limit()
