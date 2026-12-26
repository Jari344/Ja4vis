"""FastAPI end-to-end API integration tests."""

from fastapi.testclient import TestClient

import main as jarvis_main


def test_health_ui_and_core_endpoints():
    client = TestClient(jarvis_main.app)

    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "J.A.R.V.I.S." in r_home.text

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["tools_count"] >= 15

    r_sys = client.get("/api/system")
    assert r_sys.status_code == 200
    assert "capabilities" in r_sys.json()

    r_settings = client.get("/api/settings")
    assert r_settings.status_code == 200
    # Secrets must never return raw values
    for meta in r_settings.json()["secrets"].values():
        assert "configured" in meta and "masked" in meta and "value" not in meta

    r_chat = client.post("/api/chat", json={"message": "calculate 7 * 9", "conversation_id": "test_api"})
    assert r_chat.status_code == 200
    assert "63" in r_chat.json()["reply"]

    # Clean up test messages
    client.delete("/api/conversations/test_api/messages")


def test_static_assets_and_feature_routes():
    client = TestClient(jarvis_main.app)
    for asset in [
        "/manifest.json",
        "/sw.js",
        "/static/css/jarvis.css",
        "/static/js/core-visual.js",
        "/static/js/voice.js",
        "/static/js/app.js",
    ]:
        resp = client.get(asset)
        assert resp.status_code == 200, f"Asset failed: {asset}"

    assert client.get("/api/voice/voices").status_code == 200
    assert client.get("/api/workflows").status_code == 200
    assert client.get("/api/dev/templates").status_code == 200
    assert client.get("/api/automation/allowlist").status_code == 200
    assert client.get("/api/automation/apps").status_code == 200
    assert client.get("/api/personal/calendar/export.ics").status_code == 200


def test_blocked_command_and_emergency_stop_endpoints():
    client = TestClient(jarvis_main.app)

    blocked = client.post("/api/automation/command", json={"command": "rm -rf /tmp/nope"})
    assert blocked.status_code == 200
    assert blocked.json()["blocked"] is True

    st = client.post("/api/emergency-stop", json={"reason": "API test"})
    assert st.status_code == 200
    assert st.json()["stopped"] is True

    chat_stopped = client.post("/api/chat", json={"message": "hello", "conversation_id": "test_stop"})
    assert chat_stopped.status_code == 200
    assert chat_stopped.json()["error"] == "emergency_stop"

    rs = client.post("/api/emergency-resume")
    assert rs.status_code == 200
    assert rs.json()["stopped"] is False
    client.delete("/api/conversations/test_stop/messages")
