import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.api import (
    auth_router,
    counties_router,
    county_weather_router,
    health_router,
    live_router,
    market_weather_router,
    markets_router,
    presence_router,
    products_router,
    receipts_router,
    weather_router,
)
from app.core.config import get_settings
from app.core.exception_handlers import register_exception_handlers
from app.core.middleware import BodyLimitMiddleware, ResponseHeadersMiddleware


settings = get_settings()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
)

# Added first so they sit inside CORS: every response, errors included,
# gets its headers, and oversized bodies are refused before they are read.
app.add_middleware(ResponseHeadersMiddleware, hsts=not settings.is_development)
app.add_middleware(BodyLimitMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=1024)

# Auth uses bearer tokens, never cookies, so credentialed CORS is not needed.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_origin_regex=settings.cors_origin_regex or None,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

register_exception_handlers(app)


app.include_router(health_router)
app.include_router(counties_router)
app.include_router(products_router)
app.include_router(markets_router)
app.include_router(weather_router)
app.include_router(county_weather_router)
app.include_router(market_weather_router)
app.include_router(auth_router)
app.include_router(receipts_router)
app.include_router(live_router)
app.include_router(presence_router)
