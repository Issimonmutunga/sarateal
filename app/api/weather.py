from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.api.deps import weather_rate_limit
from app.services.weather_forecast import get_weather_risk_forecast


router = APIRouter(
    prefix="/weather",
    tags=["weather"],
    dependencies=[Depends(weather_rate_limit)],
)


class WeatherRiskSignalRead(BaseModel):
    latitude: float
    longitude: float
    signal_date: date
    heat_risk: str
    rainfall_signal: str
    summary: str
    source_name: str


@router.get("/forecast", response_model=list[WeatherRiskSignalRead])
def read_weather_risk_forecast(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    forecast_days: int = Query(default=7, ge=1, le=16),
):
    return get_weather_risk_forecast(
        latitude=latitude,
        longitude=longitude,
        forecast_days=forecast_days,
    )