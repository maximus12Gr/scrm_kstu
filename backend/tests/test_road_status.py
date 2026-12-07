"""FR-17 (Байас, 80 %): Диспетчер регистрирует перекрытие или замедление дороги,
машины её объезжают, маршруты пересчитываются."""
import json

import pytest

from app.config import settings
from app.routing import calculate_routes
from app.simulation.traffic_engine import TrafficEngine, _Vehicle


@pytest.fixture
def network():
    return json.loads(settings.network_file.read_text(encoding="utf-8"))


@pytest.fixture
def model(network):
    return TrafficEngine(network, "S1", 42, "fixed")


def test_closure_changes_road_status_and_is_logged(model):
    result = model.controls.road_status("I5-I6", "closed", "dispatcher")
    assert result == {"road": "I5-I6", "status": "closed"}
    assert model.roads["I5-I6"].status == "closed"
    assert model.get_state()["roads"]["I5-I6"]["status"] == "closed"
    event = model.controls.events[-1]
    assert event["kind"] == "road_status" and event["details"]["user"] == "dispatcher"
    assert "закрыта" in event["text"]
    model.step(5)  # статус держится, сценарий его не сбрасывает
    assert model.roads["I5-I6"].status == "closed"

    model.controls.road_status("I5-I6", "slow", "dispatcher")
    assert model.roads["I5-I6"].status == "slow"
    model.controls.road_status("I5-I6", "open", "dispatcher")
    assert model.roads["I5-I6"].status == "open"
    assert [e["details"]["status"] for e in model.controls.events if e["kind"] == "road_status"] == [
        "closed", "slow", "open"]


def test_new_route_avoids_the_closed_road(network, model):
    before = calculate_routes(network, model.get_state(), "I4", "I6")
    assert before[0]["nodes"] == ["I4", "I5", "I6"]
    model.controls.road_status("I5-I6", "closed", "dispatcher")
    after = calculate_routes(network, model.get_state(), "I4", "I6")
    assert after and all("I5-I6" not in route["roads"] for route in after)
    assert len(after) == 3


def test_slow_road_makes_the_route_longer_in_time(network, model):
    before = calculate_routes(network, model.get_state(), "I4", "I6")[0]
    model.controls.road_status("I5-I6", "slow", "dispatcher")
    after = calculate_routes(network, model.get_state(), "I4", "I6")
    slowed = next(route for route in after if route["roads"] == before["roads"])
    assert slowed["estimated_s"] > before["estimated_s"]


def test_cars_reroute_around_a_closure(model):
    road = model.roads["I4-I5"]
    car = _Vehicle(1, road.id, pos=road.length - 20, v=10, next_road="I5-I6")
    model.on_road[road.id] = [car]
    model.controls.road_status("I5-I6", "closed", "dispatcher")
    for _ in range(200):
        model.step(0.1)
        assert car.next_road != "I5-I6" and car.road != "I5-I6"
    for _ in range(3000):
        model.step(0.1)
    assert not model.on_road["I5-I6"]  # никто не въехал на закрытую дорогу


def test_invalid_road_and_status_are_rejected(model):
    with pytest.raises(ValueError):
        model.controls.road_status("NOPE", "closed", "dispatcher")
    with pytest.raises(ValueError):
        model.controls.road_status("N1-I1", "closed", "dispatcher")  # въезд в сеть, не дорога между перекрёстками
    with pytest.raises(ValueError):
        model.controls.road_status("I5-I6", "flooded", "dispatcher")


def test_active_corridor_road_cannot_be_closed(model):
    model.controls.start_corridor(["I4", "I5", "I6"], "dispatcher")
    with pytest.raises(ValueError, match="приоритетного проезда"):
        model.controls.road_status("I5-I6", "closed", "dispatcher")
    assert model.controls.road_status("I5-I6", "slow", "dispatcher")["status"] == "slow"


def test_api_roles_log_and_routes(client):
    try:
        client.post("/api/simulation/reset")
        client.post("/api/auth/login", json={"username": "dispatcher", "password": "dispatcher123"})
        run_id = client.post("/api/simulation/start", json={"scenario": "S1"}).json()["run"]["id"]
        url = "/api/roads/I5-I6/status"
        r = client.put(url, json={"run_id": run_id, "status": "closed"})
        assert r.status_code == 200 and r.json() == {"road": "I5-I6", "status": "closed"}
        assert client.get("/api/simulation/state").json()["state"]["roads"]["I5-I6"]["status"] == "closed"
        routes = client.post("/api/routes", json={"origin": "I4", "destination": "I6"}).json()["routes"]
        assert routes and all("I5-I6" not in route["roads"] for route in routes)
        events = client.get(f"/api/traffic-events?run_id={run_id}").json()
        assert any(e["kind"] == "road_status" and e["details"]["road"] == "I5-I6" for e in events)

        assert client.put(url, json={"run_id": run_id, "status": "broken"}).status_code == 422
        assert client.put(url, json={"run_id": run_id + 1, "status": "open"}).status_code == 409
        assert client.put("/api/roads/NOPE/status", json={"run_id": run_id, "status": "closed"}).status_code == 409
        client.post("/api/auth/login", json={"username": "analyst", "password": "analyst123"})
        assert client.put(url, json={"run_id": run_id, "status": "open"}).status_code == 403
        client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert client.put(url, json={"run_id": run_id, "status": "open"}).json()["status"] == "open"
    finally:
        client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        client.post("/api/simulation/reset")
