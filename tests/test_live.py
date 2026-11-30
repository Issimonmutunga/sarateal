import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import app
from app.services.auth import issue_session
from app.services.live import clean_handle, clean_text, hub


client = TestClient(app)

KEY = {
    "kty": "EC",
    "crv": "P-256",
    "x": "f83OJ3D2xF1Bg8vub9tLe1gHMzV76e8Tus9uPHvRVEU",
    "y": "x_FEzRu9m36HLN_tue659LNpXW6pCyStikYjKIWI5a0",
}


@pytest.fixture(autouse=True)
def _reset_hub():
    hub.reset()
    yield
    hub.reset()


def hello(ws, member_id, name="Wanjiku"):
    token = issue_session(member_id).token
    ws.send_json({"type": "hello", "token": token, "name": name, "key": KEY})
    welcome = ws.receive_json()
    assert welcome["type"] == "welcome"
    return welcome


def receive_until(ws, kind):
    for _ in range(20):
        message = ws.receive_json()

        if message["type"] == kind:
            return message

    raise AssertionError(f"never received {kind}")


def test_clean_text_hides_phone_numbers():
    assert "0712" not in clean_text("call me on 0712 345 678 today")
    assert "+254712345678" not in clean_text("+254712345678")
    assert clean_text("Maize is 50 bob per kg, 90kg bags") == "Maize is 50 bob per kg, 90kg bags"
    assert clean_text("") is None
    assert clean_text("x" * 501) is None


def test_clean_handle():
    assert clean_handle("  Mama   Mboga ") == "Mama Mboga"
    assert clean_handle("a") is None
    assert clean_handle("<script>") is None
    assert clean_handle("0712345678") is None


def test_rejects_connection_without_valid_token():
    with client.websocket_connect("/live") as ws:
        ws.send_json({"type": "hello", "token": "forged.token", "name": "Eve", "key": KEY})
        error = ws.receive_json()

        assert error["code"] == "unauthorized"

        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_rejects_foreign_origin():
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/live", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_json()


def test_room_messages_reach_only_people_online_now():
    with client.websocket_connect("/live") as alice, client.websocket_connect("/live") as bob:
        hello(alice, "m_ALICE0000001", "Alice")
        hello(bob, "m_BOB000000001", "Bob")

        alice.send_json({"type": "join", "room": "county:032"})
        presence = receive_until(alice, "presence")
        assert presence["members"] == []

        bob.send_json({"type": "join", "room": "county:032"})
        presence = receive_until(bob, "presence")
        assert [m["name"] for m in presence["members"]] == ["Alice#0001"]
        assert presence["members"][0]["key"] == KEY

        bob.send_json({"type": "say", "room": "county:032", "text": "Selling maize, call 0712345678"})
        message = receive_until(alice, "message")

        assert message["from"]["name"] == "Bob#0001"
        assert "0712345678" not in message["text"]
        assert "private message" in message["text"]

    # Nothing is retained once everyone leaves.
    assert hub.members == {}
    assert hub.rooms == {}


def test_cannot_post_without_joining_or_to_unknown_room():
    with client.websocket_connect("/live") as alice:
        hello(alice, "m_ALICE0000001")

        alice.send_json({"type": "say", "room": "general", "text": "hi"})
        assert receive_until(alice, "error")["code"] == "not-in-room"

        alice.send_json({"type": "join", "room": "county:999"})
        assert receive_until(alice, "error")["code"] == "unknown-room"


def test_dm_is_relayed_as_opaque_ciphertext_and_blocks_are_silent():
    with client.websocket_connect("/live") as alice, client.websocket_connect("/live") as bob:
        hello(alice, "m_ALICE0000001", "Alice")
        hello(bob, "m_BOB000000001", "Bob")

        alice.send_json({"type": "dm", "to": "m_BOB000000001", "iv": "AAAAAAAAAAAAAAAA", "ct": "c2VjcmV0", "ref": "r1"})
        dm = receive_until(bob, "dm")

        assert dm["ct"] == "c2VjcmV0"
        assert dm["from"]["id"] == "m_ALICE0000001"
        assert receive_until(alice, "dm-sent")["ref"] == "r1"

        bob.send_json({"type": "block", "member": "m_ALICE0000001"})
        bob.send_json({"type": "ping"})
        receive_until(bob, "pong")

        alice.send_json({"type": "dm", "to": "m_BOB000000001", "iv": "AAAAAAAAAAAAAAAA", "ct": "c2VjcmV0"})
        assert receive_until(alice, "error")["code"] == "offline"


def test_dm_to_offline_member_fails():
    with client.websocket_connect("/live") as alice:
        hello(alice, "m_ALICE0000001")
        alice.send_json({"type": "dm", "to": "m_GONE00000001", "iv": "AAAAAAAAAAAAAAAA", "ct": "eA"})

        assert receive_until(alice, "error")["code"] == "offline"


def test_reports_from_members_mute_an_abuser():
    with (
        client.websocket_connect("/live") as spam,
        client.websocket_connect("/live") as a,
        client.websocket_connect("/live") as b,
    ):
        hello(spam, "m_SPAM00000001", "Spammer")
        hello(a, "m_AAAA00000001", "Ann")
        hello(b, "m_BBBB00000001", "Ben")

        for ws in (spam, a, b):
            ws.send_json({"type": "join", "room": "general"})
            receive_until(ws, "presence")

        a.send_json({"type": "report", "room": "general", "member": "m_SPAM00000001"})
        b.send_json({"type": "report", "room": "general", "member": "m_SPAM00000001"})

        notice = receive_until(spam, "notice")
        assert "muted" in notice["text"]

        spam.send_json({"type": "say", "room": "general", "text": "buy now"})
        assert receive_until(spam, "error")["code"] == "muted"


def test_second_connection_replaces_the_first():
    with client.websocket_connect("/live") as first:
        hello(first, "m_ALICE0000001")

        with client.websocket_connect("/live") as second:
            hello(second, "m_ALICE0000001")
            assert receive_until(first, "replaced")["type"] == "replaced"
            assert len(hub.members) == 1
