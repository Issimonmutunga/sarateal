from __future__ import annotations

import logging
from typing import Protocol

import requests

from app.core.config import Settings
from app.core.exceptions import ExternalSourceError
from app.core.security import NotConfiguredError


logger = logging.getLogger(__name__)


class SmsSender(Protocol):
    # True when the code is only logged, never delivered to a phone.
    is_console: bool

    def send(self, phone: str, message: str) -> None: ...


class ConsoleSmsSender:
    is_console = True

    def send(self, phone: str, message: str) -> None:
        logger.warning("[dev sms] to %s: %s", phone, message)


class AfricasTalkingSmsSender:
    is_console = False

    def __init__(
        self,
        username: str,
        api_key: str,
        sender_id: str | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.username = username
        self.api_key = api_key
        self.sender_id = sender_id
        self.timeout_seconds = timeout_seconds

    @property
    def endpoint(self) -> str:
        host = (
            "api.sandbox.africastalking.com"
            if self.username == "sandbox"
            else "api.africastalking.com"
        )
        return f"https://{host}/version1/messaging"

    def send(self, phone: str, message: str) -> None:
        payload = {"username": self.username, "to": phone, "message": message}

        if self.sender_id:
            payload["from"] = self.sender_id

        try:
            response = requests.post(
                self.endpoint,
                data=payload,
                headers={"apiKey": self.api_key, "Accept": "application/json"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
        except requests.RequestException as error:
            raise ExternalSourceError(
                message="We couldn't send the sign-in code. Please try again.",
                context={"provider": "africastalking", "error": type(error).__name__},
            ) from None


def build_sms_sender(settings: Settings) -> SmsSender:
    provider = settings.sms_provider.lower()

    if provider == "africastalking":
        if not settings.africastalking_username or not settings.africastalking_api_key:
            raise NotConfiguredError(
                message="SMS delivery is not configured on this server.",
                context={"missing": "AFRICASTALKING_USERNAME / AFRICASTALKING_API_KEY"},
            )

        return AfricasTalkingSmsSender(
            username=settings.africastalking_username,
            api_key=settings.africastalking_api_key,
            sender_id=settings.africastalking_sender_id,
        )

    if provider == "console" and settings.is_development:
        return ConsoleSmsSender()

    raise NotConfiguredError(
        message="SMS delivery is not configured on this server.",
        context={"sms_provider": settings.sms_provider},
    )
