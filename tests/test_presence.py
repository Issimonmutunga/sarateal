import pytest
from fastapi.testclient import TestClient

from app.api.presence import PINGS_PER_IP_PER_MINUTE, reset_presence_state
from app.main import app
from app.services.presence import PresenceCounter


client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset():
    reset_presence_state()
    yield
    reset_presence_state()


def test_counter_expires_quiet_visitors():
    counter = PresenceCounter(window_seconds=90)

    counter.ping("a" * 20, now=0)
    counter.ping("b" * 20, now=60)

    assert counter.active(now=60) == 2
    assert counter.active(now=120) == 1
    assert counter.active(now=200) == 0


def test_same_visitor_counts_once():
    counter = PresenceCounter()

    for second in range(5):
        counter.ping("visitor-0123456789", now=second)

    assert counter.active(now=5) == 1


def test_ping_and_read_counts():
    first = client.post("/presence", json={"id": "tab_0123456789abcdef"})
    client.post("/presence", json={"id": "tab_fedcba9876543210"})

    assert first.status_code == 200
    assert client.get("/presence").json() == {"active": 2, "in_community": 0}


def test_leaving_removes_visitor():
    client.post("/presence", json={"id": "tab_0123456789abcdef"})
    client.post("/presence", json={"id": "tab_0123456789abcdef", "leaving": True})

    assert client.get("/presence").json()["active"] == 0


@pytest.mark.parametrize("bad", ["short", "has spaces in it!!", "x" * 80, "<script>alert(1)</script>"])
def test_rejects_malformed_ids(bad):
    assert client.post("/presence", json={"id": bad}).status_code == 422


def test_pings_are_rate_limited_per_ip():
    for index in range(PINGS_PER_IP_PER_MINUTE):
        assert client.post("/presence", json={"id": f"tab_{index:016d}"}).status_code == 200

    assert client.post("/presence", json={"id": "tab_overflow_00000000"}).status_code == 429
