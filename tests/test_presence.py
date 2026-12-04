import pytest
from fastapi.testclient import TestClient

from app.api.presence import PINGS_PER_IP_PER_MINUTE, reset_presence_state
from app.main import app
from app.services.presence import CELL_MIN_PEOPLE, PresenceCounter, roll_up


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


# ---------- People on the map: coarse cells only ----------

FINE = "3" * 13
SIBLING = "3" * 12 + "2"


def test_dense_cell_is_published_as_it_is():
    assert roll_up({FINE: CELL_MIN_PEOPLE}) == {FINE: CELL_MIN_PEOPLE}


def test_sparse_cell_merges_upward_and_never_shows_a_small_number():
    merged = roll_up({FINE: 1})

    assert merged == {"3" * 8: 0}


def test_a_sparse_sibling_takes_the_dense_one_up_with_it():
    # Publishing the dense cell beside the merged parent would let anyone
    # subtract it and find the single person next door.
    merged = roll_up({FINE: CELL_MIN_PEOPLE, SIBLING: 1})

    assert FINE not in merged
    assert merged == {"3" * 12: CELL_MIN_PEOPLE + 1}


def test_merging_keeps_everyone_counted():
    counts = {FINE: 2, SIBLING: 2, "3" * 11 + "00": 1, "0" * 13: 7, "1" * 9: 1}
    merged = roll_up(counts)

    assert merged["0" * 13] == 7
    assert merged["3" * 11] == 5
    assert merged["1" * 8] == 0
    assert all(count == 0 or count >= CELL_MIN_PEOPLE for count in merged.values())


def test_counter_tracks_cells_and_forgets_them():
    counter = PresenceCounter(window_seconds=90)

    for index in range(CELL_MIN_PEOPLE):
        counter.ping(f"visitor-{index:016d}", cell=FINE, now=0)

    counter.ping("visitor-not-on-the-map", now=0)

    assert counter.cells(now=1) == [(FINE, CELL_MIN_PEOPLE)]

    # Pinging without a cell takes that person off the map straight away.
    counter.ping(f"visitor-{0:016d}", now=2)
    assert counter.cells(now=3) == [("3" * 8, 0)]

    assert counter.cells(now=500) == []


def test_ping_returns_cells_only_when_asked():
    plain = client.post("/presence", json={"id": "tab_0123456789abcdef", "cell": FINE}).json()

    assert "cells" not in plain

    asked = client.post("/presence", json={"id": "tab_fedcba9876543210", "want_cells": True}).json()

    assert asked["cells"] == [["3" * 8, 0]]
    assert asked["min_people"] == CELL_MIN_PEOPLE


@pytest.mark.parametrize("bad", ["123", "4" * 13, "0" * 14, "-1.2921,36.8219", "abc"])
def test_rejects_anything_that_is_not_a_cell(bad):
    response = client.post("/presence", json={"id": "tab_0123456789abcdef", "cell": bad})

    assert response.status_code == 422
