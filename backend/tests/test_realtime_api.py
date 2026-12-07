import time

from app.simulation.manager import manager


def _wait_for_time(client, target):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        message = client.get("/api/simulation/state").json()
        if message["state"] and message["state"]["time_s"] >= target:
            return message
        time.sleep(0.02)
    raise AssertionError(f"Model did not reach {target} seconds")


def _wait_for_subscribers(client, expected):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        client.get("/api/simulation/status")
        if len(manager._subscribers) == expected:
            return
        time.sleep(0.01)
    assert len(manager._subscribers) == expected


def test_pedestrians_signals_and_paused_snapshot_are_persisted(client):
    client.post("/api/simulation/reset")
    started = client.post("/api/simulation/start", json={"scenario": "S1", "seed": 19, "speed": 10})
    assert started.status_code == 200
    run_id = started.json()["run"]["id"]
    _wait_for_time(client, 2)
    assert client.post("/api/simulation/pause").status_code == 200
    paused = client.get("/api/simulation/state").json()["state"]
    assert len(paused["crosswalks"]) == 36
    assert paused["pedestrians"]
    assert all(walk["signal"] in {"walk", "clearance", "stop"} for walk in paused["crosswalks"])
    assert all(ped["status"] in {"waiting", "crossing"} for ped in paused["pedestrians"])
    for signal in paused["signals"].values():
        assert signal["lights"] == {"NS": signal["ns"], "EW": signal["ew"]}
        assert signal["remaining_s"] >= 0
    time.sleep(0.2)
    assert client.get("/api/simulation/state").json()["state"] == paused
    assert client.post("/api/simulation/reset").status_code == 200
    saved = client.get(f"/api/runs/{run_id}/states").json()
    assert saved[-1]["state"] == paused
    assert "pedestrians_completed" in client.get(f"/api/runs/{run_id}").json()["summary"]
    network = client.get(f"/api/runs/{run_id}/network").json()
    assert network["pedestrian_defaults"]["enabled"] is True
    assert client.get("/api/runs/999999/network").status_code == 404


def test_websocket_disconnect_and_reconnect_while_idle_and_paused(client):
    client.post("/api/simulation/reset")
    baseline = len(manager._subscribers)
    with client.websocket_connect("/ws/state") as websocket:
        initial = websocket.receive_json()
        assert initial["status"] == "idle"
        assert websocket.receive_json() == initial
        assert len(manager._subscribers) == baseline + 1
    _wait_for_subscribers(client, baseline)

    client.post("/api/simulation/start", json={"speed": 10})
    _wait_for_time(client, 1)
    client.post("/api/simulation/pause")
    expected = client.get("/api/simulation/state").json()
    for attempt in range(2):
        with client.websocket_connect("/ws/state") as websocket:
            assert websocket.receive_json() == expected
            if attempt == 0:
                assert websocket.receive_json() == expected
        _wait_for_subscribers(client, baseline)
    client.post("/api/simulation/reset")


def test_websocket_keeps_yellow_and_all_red_phases_at_ten_times_speed(client):
    """Фиксированный план (повороты 15 с, прямо 30 с, повороты 15 с на ось): при ×10 жёлтый
    и «все красные» длятся доли секунды, но всё равно доходят до интерфейса."""
    client.post("/api/simulation/reset")
    frames = []
    with client.websocket_connect("/ws/state") as websocket:
        assert websocket.receive_json()["status"] == "idle"
        started = client.post("/api/simulation/start", json={"scenario": "S2", "seed": 42, "speed": 10})
        assert started.status_code == 200
        for _ in range(400):
            message = websocket.receive_json()
            state = message["state"]
            if state:
                frames.append(state)
                if state["time_s"] >= 73:
                    break
    client.post("/api/simulation/reset")
    assert frames[-1]["time_s"] >= 73
    assert len(frames) >= 50
    signal = lambda frame: frame["signals"]["I5"]
    assert any(15 <= f["time_s"] < 18 and signal(f)["ns"] == "yellow" for f in frames)
    assert any(18 <= f["time_s"] < 19 and signal(f)["ns"] == signal(f)["ew"] == "red" for f in frames)
    assert any(19 <= f["time_s"] < 20 and signal(f)["ns"] == "green" for f in frames)
    assert any(72 <= f["time_s"] < 73 and signal(f)["ew"] == "green" for f in frames)
