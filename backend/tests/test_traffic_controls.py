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
    model.step(19.1)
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
    assert model.roads[corridor["roads"][0]].kind == "entry"
    assert model.roads[corridor["roads"][-1]].kind == "exit"
    assert corridor["nodes"] == nodes
    assert corridor["roads"][1:-1] == [f"{a}-{b}" for a, b in zip(nodes, nodes[1:])]
    observed = set()
    while corridor["status"] == "active" and model.time < 400:
        model.step(1)
        vehicle = next((item for item in model.get_state()["vehicles"] if item.get("emergency")), None)
        if vehicle:
            assert vehicle["road"] in corridor["roads"]
            observed.add(vehicle["road"])
    assert observed == set(corridor["roads"])
    assert corridor["status"] == "completed"
    assert corridor["served"] == nodes
    events = [event for event in model.controls.events if event["kind"] == "corridor_completed"]
    assert len(events) == 1
    assert events[0]["intersectionId"] == "I9"
    assert not model.controls.overrides


@pytest.mark.parametrize("nodes", [["I5", "I6"], ["I4", "I5"]])
def test_priority_route_reaches_the_map_boundary_from_interior_endpoints(model, nodes):
    corridor = model.controls.start_corridor(nodes, "dispatcher")
    roads = [model.roads[road_id] for road_id in corridor["roads"]]
    assert roads[0].kind == "entry" and roads[-1].kind == "exit"
    assert all(a.to == b.frm and a.frm != b.to for a, b in zip(roads, roads[1:]))
    assert any((road.frm, road.to) == tuple(nodes) for road in roads)
    model.step(180)
    assert corridor["status"] == "completed"
    assert set(nodes) <= set(corridor["served"])


def test_corner_access_varies_and_avoids_closed_gates(model):
    entries, exits = set(), set()
    for _ in range(12):
        corridor = model.controls.start_corridor(["I1", "I2", "I3"], "dispatcher")
        entries.add(corridor["entry_gate"])
        exits.add(corridor["exit_gate"])
        model.controls.end_corridor("cancelled", "Отмена до выезда.")
    assert entries == {"N1", "W1"}
    assert exits == {"N3", "E1"}

    model.roads["N1-I1"].status = model.roads["I3-E1"].status = "closed"
    corridor = model.controls.start_corridor(["I1", "I2", "I3"], "dispatcher")
    assert corridor["roads"] == ["W1-I1", "I1-I2", "I2-I3", "I3-N3"]


def test_priority_prepares_passage_before_arrival_without_interrupting_pedestrians(model):
    from app.simulation.traffic_engine import _Vehicle

    # Pedestrians cross during the straight phase when an ambulance approaches.
    model.step(19.1)
    assert model.pedestrians.crossing["I2-E"]
    corridor = model.controls.start_corridor(["I1", "I2", "I5"], "dispatcher")
    approach = model.roads["I1-I2"]
    distance = approach.vmax * (model.pedestrians.crossing_time + 1.8)
    ambulance = _Vehicle(model._next_id, approach.id, pos=approach.length - distance, v=approach.vmax,
                         emergency_route=tuple(corridor["roads"]),
                         emergency_leg=corridor["roads"].index(approach.id), emergency=True)
    corridor["vehicle_id"] = ambulance.id
    model.priority_vehicle = ambulance

    model.step(0.1)
    assert model.signal("I2")["ns"] == "yellow"
    assert ambulance.v == pytest.approx(approach.vmax)
    model.step(model.yellow + model.all_red)
    assert model.signal("I2")["phase"] == "ALL_RED"
    assert model.pedestrians.crossing["I2-E"]

    while "I2:E" not in model.transits and model.time < 50:
        model.step(0.1)
    assert model.transits["I2:E"].vehicle is ambulance
    assert model.transits["I2:E"].to_road == "I2-I5"
    assert not model.pedestrians.crossing["I2-E"]
    assert ambulance.wait_s == 0
    signal = model.signal("I2")
    assert signal["priority_passage"]
    assert signal["priority_signal"]["color"] == "green"
    assert signal["priority_signal"]["heading"] == "E"
    assert signal["priority_signal"]["to_road"] == "I2-I5"
    assert set(signal["lights"].values()) == {"red"}
    assert signal["directions"]["E"]["movements"]["right"]["color"] == "red"
    passage = next(event for event in model.controls.events if event["kind"] == "corridor_open")
    assert passage["time_s"] < model.transits["I2:E"].started_at


def test_emergency_bypasses_a_full_approach_and_full_exit_lane(model):
    from app.simulation.traffic_engine import _Vehicle

    approach, outgoing = model.roads["I1-I2"], model.roads["I2-I3"]
    approach.capacity = outgoing.capacity = 1
    # I2 normally serves north–south initially. Its eastbound leader needs a
    # different turn than the ambulance and used to block it indefinitely.
    leader = _Vehicle(100, approach.id, pos=approach.length - 0.5, next_road="I2-I5")
    model.on_road[approach.id].append(leader)
    model.on_road[outgoing.id].append(_Vehicle(101, outgoing.id, pos=0))
    assert not model._has_space(approach.id)
    assert not model._has_space(outgoing.id)
    corridor = model.controls.start_corridor(["I1", "I2", "I3"], "dispatcher")
    model.step(0.1)
    ambulance = model.priority_vehicle
    assert ambulance.id == corridor["vehicle_id"]
    assert ambulance not in model.on_road[approach.id]
    while "I2:E" not in model.transits and model.time < 90:
        model.step(0.1)

    assert model.transits["I2:E"].vehicle is ambulance
    assert model.transits["I2:E"].to_road == outgoing.id
    assert ambulance.wait_s == 0
    assert leader.pos == pytest.approx(approach.length - 0.5)
    assert leader.yield_offset > 0
    assert model.signal("I2")["priority_passage"]

    # Cancel while the ambulance is already committed across the intersection.
    model.controls.end_corridor("cancelled", "Отменено диспетчером.")
    model.step(1.1)
    assert model.transits["I2:E"].vehicle is ambulance
    assert model.signal("I2")["phase"] == "ALL_RED"
    assert model.signal("I2")["priority_signal"]["color"] == "yellow"
    model.step(max(model.transits["I2:E"].duration, model.yellow + model.all_red) - 1.1 + 0.1)
    assert not model.junction_transits("I2")
    assert model.priority_vehicle is None
    assert ambulance not in model._vehicles()
    assert model.withdrawn_emergency == 1
    assert model.signal("I2")["mode"] == "fixed"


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
    assert model.signal("I2")["phase"] == "ALL_RED"


@pytest.mark.parametrize("cross_queue,expected_green", [(0, 25), (26, 10)])
def test_priority_green_deadline_and_full_cycle_after_recovery(model, cross_queue, expected_green):
    from app.simulation.traffic_engine import _Vehicle

    nodes = ["I1", "I2", "I3"]
    corridor = model.controls.start_corridor(nodes, "dispatcher", "fire_engine")
    model.controls.change("I2", "EW", "priority", "E", "I2-I3")
    model.on_road["N2-I2"] = [_Vehicle(id, "N2-I2", stopped=True) for id in range(cross_queue)]
    # Drive just the controller here so the full green window elapses before passage.
    opened = model.yellow + model.all_red
    for now in (model.yellow, opened):
        model.time = now
        model.controls.update_signals()
    signal = model.signal("I2")["priority_signal"]
    assert signal == {"heading": "E", "to_road": "I2-I3", "color": "green", "remaining_s": expected_green}
    assert corridor["vehicle_kind"] == "fire_engine"

    model.time += expected_green
    model.controls.tick_corridor()
    assert model.signal("I2")["priority_signal"]["color"] == "yellow"
    model.time += model.yellow
    model.controls.update_signals()
    assert model.signal("I2")["priority_signal"]["color"] == "red"
    model.time += model.all_red
    model.controls.update_signals()
    assert model.signal("I2")["mode"] == "fixed"
    assert model.controls.cooldowns["I2"] == model.time + model.cycle
    model.controls.end_corridor("completed", "Спецтранспорт прибыл.")
    model.time += model.cycle - 0.1
    with pytest.raises(ValueError, match="пауза"):
        model.controls.start_corridor(nodes, "dispatcher")
    model.time += 0.1
    assert model.controls.start_corridor(nodes, "dispatcher")["status"] == "active"


def test_cancelled_ambulance_on_road_is_removed_without_another_tick(model):
    model.controls.start_corridor(["I1", "I2", "I3"], "dispatcher")
    model.step(0.1)
    assert model.priority_vehicle is not None

    model.controls.end_corridor("cancelled", "Отменено диспетчером.")

    assert model.priority_vehicle is None
    assert model.withdrawn_emergency == 1
    assert not any(vehicle.get("emergency") for vehicle in model.get_state()["vehicles"])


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
        assert client.post("/api/corridors", json={**request, "confirmed": True, "vehicle_kind": "taxi"}).status_code == 422
        dispatched = client.post("/api/corridors", json={**request, "confirmed": True, "vehicle_kind": "fire_engine"})
        assert dispatched.status_code == 200
        assert dispatched.json()["vehicle_kind"] == "fire_engine"
        assert client.delete(f"/api/corridors/current?run_id={run_id}").status_code == 200
        client.post("/api/auth/login", json={"username": "analyst", "password": "analyst123"})
        assert client.post("/api/corridors", json={**request, "confirmed": True}).status_code == 403
        events = client.get(f"/api/traffic-events?run_id={run_id}").json()
        assert {event["kind"] for event in events} >= {"manual", "corridor_confirmed", "corridor_cancelled"}
    finally:
        client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        client.post("/api/simulation/reset")
