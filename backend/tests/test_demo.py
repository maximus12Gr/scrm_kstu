"""Prepared traffic is frozen, reproducible, and continues in the real engine."""

import copy
import json
import time

import pytest

from app.config import settings
from app.network_loader import NetworkFileError, validate_network
from app.simulation.manager import manager
from app.simulation.traffic_engine import GAP_M, LANES, TrafficEngine


@pytest.fixture
def network():
    return json.loads(settings.network_file.read_text(encoding="utf-8"))


@pytest.fixture
def demo_client(client):
    client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    client.post("/api/simulation/reset")
    yield client
    client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    client.post("/api/simulation/reset")


@pytest.mark.parametrize("scenario,total", [("D_NS", 216), ("D_EW", 224), ("D_BLOCK", 282), ("D_BALANCED", 216)])
def test_demo_is_repeatable_and_uses_identical_vehicles_in_both_modes(network, scenario, total):
    fixed = TrafficEngine(network, scenario, 42, "fixed")
    adaptive = TrafficEngine(network, scenario, 42, "adaptive")
    assert fixed.get_state()["vehicles"] == adaptive.get_state()["vehicles"]
    assert len(adaptive.get_state()["vehicles"]) == total
    # Every prepared queue spans at least half of its actual road length.
    for road_id, queue in adaptive.on_road.items():
        if queue:
            assert {car.lane for car in queue} == set(LANES)
            assert all(car.lane == adaptive._turn(adaptive.roads[road_id].heading, car.next_road)
                       for car in queue)
            assert max(car.pos for car in queue) - min(car.pos for car in queue) >= adaptive.roads[road_id].length / 2
    assert set(adaptive.rates) == set(adaptive.entries)
    assert all(rate > 0 for rate in adaptive.rates.values())
    for step in (0, 5, 25):
        if step:
            adaptive.step(step)
        for road_id, queue in adaptive.on_road.items():
            positions = sorted(car.pos for car in queue)
            assert len(positions) <= adaptive.roads[road_id].capacity
            assert all(0 <= pos <= adaptive.roads[road_id].length for pos in positions)
            for lane in LANES:
                following = sorted(car.pos for car in queue if lane in adaptive._occupied_lanes(car, adaptive.roads[road_id]))
                gap = adaptive.roads[road_id].gap
                assert all(b - a >= gap - 1e-6 for a, b in zip(following, following[1:]))
                assert gap * adaptive.map_road_scale[road_id] >= 12 - 1e-6
    repeated = TrafficEngine(network, scenario, 42, "adaptive")
    repeated.step(30)
    assert adaptive.get_state() == repeated.get_state()
    assert adaptive.total_arrivals > total
    assert any(car.id > total for road_id in adaptive.entries.values() for car in adaptive.on_road[road_id])


@pytest.mark.parametrize("scenario", ["D_NS", "D_EW", "D_BLOCK", "D_BALANCED"])
def test_demo_receives_new_vehicles_at_every_external_entry(network, scenario):
    engine = TrafficEngine(network, scenario, 42, "adaptive")
    first_new_id = engine._next_id
    seen_entries = set()
    for _ in range(60):
        engine.step(1)
        seen_entries.update(
            gate for gate, road_id in engine.entries.items()
            if any(car.id >= first_new_id for car in engine.on_road[road_id])
        )
    assert seen_entries == set(engine.entries)


def test_demo_exposes_each_adaptive_effect_and_configurable_bounds(network):
    ns = TrafficEngine(network, "D_NS", 42, "adaptive")
    ew = TrafficEngine(network, "D_EW", 42, "adaptive")
    balanced = TrafficEngine(network, "D_BALANCED", 42, "adaptive")
    blocked = TrafficEngine(network, "D_BLOCK", 42, "adaptive")
    assert ns.signal("I5")["ns_green_s"] > ns.signal("I5")["ew_green_s"]
    assert ew.signal("I5")["ew"] == "green"
    assert ew.signal("I5")["ew_green_s"] > ew.signal("I5")["ns_green_s"]
    assert balanced.signal("I5")["ns_green_s"] == balanced.signal("I5")["ew_green_s"]
    assert ns.get_state()["intersections"]["I5"]["NS"]["avg_wait_s"] == 60
    assert blocked.get_state()["intersections"]["I5"]["NS"]["downstream_occupancy"] > 0.8
    directions = blocked.signal("I5")["directions"]
    assert directions["S"]["color"] == "red"
    assert directions["N"]["color"] == "green"
    assert directions["S"]["movements"]["right"]["color"] == "green"
    assert blocked.signal("I5")["ew_green_s"] > ns.signal("I5")["ew_green_s"]
    assert blocked.get_state()["signals"]["I5"]["decision"]["NS"]["downstream_limited"]
    network["signal_defaults"].update(min_green_s=20, max_green_s=25)
    limited = TrafficEngine(network, "D_BLOCK", 42, "adaptive")
    assert all(20 <= limited._green_duration(node, axis) <= 25
               for node in limited.intersections for axis in ("NS", "EW"))
    ns.set_green_bounds(20, 25)
    assert all(20 <= ns.signal(node)[key] <= 25
               for node in ns.intersections for key in ("ns_green_s", "ew_green_s"))


def test_prepare_freezes_and_start_keeps_exact_engine_and_initial_snapshot(demo_client):
    c = demo_client
    params = {"scenario": "D_NS", "seed": 42, "mode": "adaptive", "speed": 1}
    runs_before = c.get("/api/runs").json()
    assert c.post("/api/simulation/prepare", json=params).status_code == 200
    prepared = c.get("/api/simulation/state").json()
    engine = manager.engine
    assert prepared["status"] == "prepared" and prepared["run"] is None
    assert prepared["state"]["time_s"] == 0
    time.sleep(0.25)
    assert c.get("/api/simulation/state").json() == prepared
    assert c.get("/api/runs").json() == runs_before
    with c.websocket_connect("/ws/state") as ws:
        assert ws.receive_json()["state"] == prepared["state"]
    # A changed request must never silently replace the displayed preparation.
    assert c.post("/api/simulation/start", json={**params, "seed": 43}).status_code == 409
    assert manager.engine is engine
    started = c.post("/api/simulation/start", json=params)
    assert started.status_code == 200
    assert manager.engine is engine
    run_id = started.json()["run"]["id"]
    initial = c.get(f"/api/runs/{run_id}/states").json()[0]
    assert initial["model_time_s"] == 0
    assert initial["state"] == prepared["state"]
    time.sleep(0.25)
    assert c.get("/api/simulation/state").json()["state"]["time_s"] > 0
    assert c.post("/api/simulation/prepare", json=params).status_code == 409
    c.post("/api/simulation/pause")
    assert c.post("/api/simulation/prepare", json=params).status_code == 409


def test_reloading_reset_roles_and_invalid_requests(demo_client):
    c = demo_client
    params = {"scenario": "D_NS", "seed": 42, "mode": "adaptive"}
    for role in ("analyst", "dispatcher"):
        c.post("/api/auth/login", json={"username": role, "password": f"{role}123"})
        assert c.post("/api/simulation/prepare", json=params).status_code == (403 if role == "analyst" else 200)
    first = c.get("/api/simulation/state").json()
    c.post("/api/simulation/prepare", json={**params, "scenario": "D_BLOCK"})
    assert len(c.get("/api/simulation/state").json()["state"]["vehicles"]) == 282
    c.post("/api/simulation/prepare", json=params)
    assert c.get("/api/simulation/state").json() == first
    for invalid in ({"scenario": "missing"}, {"mode": "bad"}, {"speed": 3}, {"seed": -1}):
        assert c.post("/api/simulation/prepare", json={**params, **invalid}).status_code in (400, 422)
        assert c.get("/api/simulation/state").json() == first
    c.post("/api/simulation/reset")
    reset = c.get("/api/simulation/state").json()
    assert reset["status"] == "idle" and reset["state"] is None and reset["prepared"] is None


@pytest.mark.parametrize("mutation", [
    {"count": 1000}, {"count": -1}, {"count": True}, {"road": "missing"}, {"wait_s": -1},
])
def test_invalid_initial_queues_are_rejected(network, mutation):
    data = copy.deepcopy(network)
    data["scenarios"]["D_NS"]["initial_queues"][0].update(mutation)
    with pytest.raises(NetworkFileError):
        validate_network(data)
