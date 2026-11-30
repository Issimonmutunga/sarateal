import pytest

from app.core.config import Settings
from app.core.security import NotConfiguredError
from app.services.sms import ConsoleSmsSender, build_sms_sender


def test_render_is_never_development(monkeypatch):
    monkeypatch.setenv("RENDER", "true")

    assert Settings(environment="development").is_development is False


def test_console_sms_refused_outside_development(monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)

    with pytest.raises(NotConfiguredError):
        build_sms_sender(Settings(environment="production", sms_provider="console"))


def test_console_sms_allowed_in_development(monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)

    sender = build_sms_sender(Settings(environment="development", sms_provider="console"))

    assert isinstance(sender, ConsoleSmsSender)


def test_africastalking_requires_credentials(monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)

    with pytest.raises(NotConfiguredError):
        build_sms_sender(Settings(environment="production", sms_provider="africastalking"))
