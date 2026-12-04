"""Weather risk signals, with a small in-memory cache in front of Open-Meteo.

Forecasts change slowly and Open-Meteo answers on a ~10 km grid, so nearby
requests share one upstream call for an hour. If Open-Meteo is unreachable a
recent answer is served instead of an error. Like every other piece of state
in this service the cache lives in memory only and is rebuilt after a restart.
"""

from __future__ import annotations

import logging
import threading
import time

import requests

from app.core.exceptions import ExternalSourceError
from app.data_sources.weather import fetch_open_meteo_daily_forecast
from app.services.weather_signals import WeatherRiskSignal, build_weather_risk_signals


logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 60 * 60
STALE_TTL_SECONDS = 12 * 60 * 60
MAX_CACHE_ENTRIES = 2048
# ~1.1 km: far finer than the forecast grid, coarse enough to share answers.
COORDINATE_PRECISION = 2

_CacheKey = tuple[float, float, int]

_cache: dict[_CacheKey, tuple[float, list[WeatherRiskSignal]]] = {}
_lock = threading.Lock()


def _cache_key(latitude: float, longitude: float, forecast_days: int) -> _CacheKey:
    return (
        round(latitude, COORDINATE_PRECISION),
        round(longitude, COORDINATE_PRECISION),
        forecast_days,
    )


def _read_cache(
    key: _CacheKey, max_age_seconds: float, now: float
) -> list[WeatherRiskSignal] | None:
    with _lock:
        entry = _cache.get(key)

    if entry is None or now - entry[0] > max_age_seconds:
        return None

    return entry[1]


def _write_cache(key: _CacheKey, signals: list[WeatherRiskSignal], now: float) -> None:
    with _lock:
        if len(_cache) >= MAX_CACHE_ENTRIES and key not in _cache:
            expired = [
                cached_key
                for cached_key, (stored_at, _) in _cache.items()
                if now - stored_at > CACHE_TTL_SECONDS
            ]

            for cached_key in expired:
                del _cache[cached_key]

            if len(_cache) >= MAX_CACHE_ENTRIES:
                # Still full of fresh entries: drop the oldest one.
                del _cache[min(_cache, key=lambda cached_key: _cache[cached_key][0])]

        _cache[key] = (now, signals)


def reset_weather_cache() -> None:
    with _lock:
        _cache.clear()


def get_weather_risk_forecast(
    latitude: float,
    longitude: float,
    forecast_days: int = 7,
) -> list[WeatherRiskSignal]:
    key = _cache_key(latitude, longitude, forecast_days)
    now = time.monotonic()

    fresh = _read_cache(key, CACHE_TTL_SECONDS, now)

    if fresh is not None:
        return fresh

    try:
        weather_records = fetch_open_meteo_daily_forecast(
            latitude=latitude,
            longitude=longitude,
            forecast_days=forecast_days,
        )
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        logger.warning("Open-Meteo forecast failed: %s", error.__class__.__name__)

        stale = _read_cache(key, STALE_TTL_SECONDS, now)

        if stale is not None:
            return stale

        raise ExternalSourceError(
            message="The weather service is not reachable right now. Try again shortly.",
            context={"source": "Open-Meteo"},
        ) from error

    signals = build_weather_risk_signals(weather_records)
    _write_cache(key, signals, now)

    return signals
