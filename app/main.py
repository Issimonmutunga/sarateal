from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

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


settings = get_settings()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
)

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
