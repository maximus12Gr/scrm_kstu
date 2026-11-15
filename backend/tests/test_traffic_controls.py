import json

import pytest

from app.config import settings
from app.simulation.traffic_engine import TrafficEngine


@pytest.fixture
def model():
    network = json.loads(settings.network_file.read_text(encoding="utf-8"))
    network["scenarios"]["S1"]["entry_rates_veh_h"] = {}
    return TrafficEngine(network, "S1", 42, "fixed")


def test_manual_waits_for_pedestrians_and_returns_through_clearance(model):
    model.step(0.1)
    assert model.pedestrians.crossing["I5-E"]
    model.controls.manual("I5", "EW", "admin")
    assert model.signal("I5")["ns"] == "yellow"
    model.step(3)
    assert model.signal("I5")["phase"] == "ALL_RED"
    model.step(1)
    assert model.signal("I5")["phase"] == "ALL_RED"
    model.step(7)
    assert model.signal("I5")["ew"] == "green"
    assert model.signal("I5")["mode"] == "manual"
    model.step(120)
    assert model.signal("I5")["ew"] == "green"
    model.controls.manual("I5", "auto", "admin")
    assert model.signal("I5")["ew"] == "yellow"
    model.step(3)
    assert model.signal("I5")["phase"] == "ALL_RED"
    model.step(1)
    assert model.signal("I5")["mode"] == "fixed"


def test_priority_vehicle_lives_on_route_and_emits_arrival(model):
    nodes = ["I1", "I2", "I5", "I8", "I9"]
    corridor = model.controls.start_corridor(nodes, "dispatcher")
    observed = set()
    while corridor["status"] == "active" and model.time < 400:
        model.step(1)
        vehicle = next((item for item in model.get_state()["vehicles"] if item.get("emergency")), None)
        if vehicle:
            assert vehicle["road"] in corridor["roads"]
            observed.add(vehicle["road"])
    assert observed == set(corridor["roads"])
    assert corridor["status"] == "completed"
    assert corridor["served"] == nodes[1:-1]
    events = [event for event in model.controls.events if event["kind"] == "corridor_completed"]
    assert len(events) == 1
    assert events[0]["intersectionId"] == "I9"
    assert not model.controls.overrides


def test_corridor_abort_if_road_closes_and_limits_busy_phase(model):
    from app.simulation.controls import Override
    from app.simulation.traffic_engine import _Vehicle

    corridor = model.controls.start_corridor(["I1", "I2", "I3"], "dispatcher")
    model.controls.overrides["I2"] = Override("priority", "EW", None, "hold", 25, "E", "I2-I3")
    model.on_road["N2-I2"] = [_Vehicle(id, "N2-I2", stopped=True) for id in range(26)]
    model.controls.tick_corridor()
    assert model.controls.overrides["I2"].until == 10
    assert model.controls.events[-1]["kind"] == "corridor_limited"
    model._base_status["I2-I3"] = "closed"
    model.step(0.1)
    assert corridor["status"] == "cancelled"
    assert model.signal("I2")["ew"] == "yellow"


def test_commands_require_permissions_confirmation_and_current_run(client):
    try:
        client.post("/api/simulation/reset")
        started = client.post("/api/simulation/start", json={"scenario": "S1"})
        assert started.status_code == 200, started.text
        run_id = started.json()["run"]["id"]
        manual = {"run_id": run_id, "target": "EW"}
        request = {"run_id": run_id, "nodes": ["I1", "I2", "I3"]}
        assert client.post("/api/corridors", json=request).status_code == 422
        assert client.post("/api/corridors", json={**request, "run_id": run_id + 1, "confirmed": True}).status_code == 409
        assert client.put("/api/signals/I5/manual", json=manual).status_code == 200
        client.post("/api/auth/login", json={"username": "dispatcher", "password": "dispatcher123"})
        assert client.put("/api/signals/I5/manual", json=manual).status_code == 403
        assert client.post("/api/corridors", json={**request, "confirmed": True}).status_code == 200
        assert client.delete(f"/api/corridors/current?run_id={run_id}").status_code == 200
        client.post("/api/auth/login", json={"username": "analyst", "password": "analyst123"})
        assert client.post("/api/corridors", json={**request, "confirmed": True}).status_code == 403
        events = client.get(f"/api/traffic-events?run_id={run_id}").json()
        assert {event["kind"] for event in events} >= {"manual", "corridor_confirmed", "corridor_cancelled"}
    finally:
        client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        client.post("/api/simulation/reset")
