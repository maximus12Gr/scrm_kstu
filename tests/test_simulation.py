import json
from pathlib import Path

from stcs.core.network import load_network
from stcs.core.simulation import TrafficSimulation


ROOT = Path(__file__).resolve().parents[1]


def create_simulation(vehicles, duration=60):
    network = load_network(ROOT / "config" / "network.json")
    algorithms = json.loads((ROOT / "config" / "algorithms.json").read_text(encoding="utf-8"))
    return TrafficSimulation(
        network,
        vehicles,
        duration_seconds=duration,
        scenario={"seed": 42, "events": []},
        signal_plan=algorithms["fixed_signal_plan"],
        vehicle_model=algorithms["vehicle_model"],
    )


def test_vehicle_stops_at_red_signal_and_safe_stop_line():
    sim = create_simulation([{"id": "V1", "road_id": "R1", "spawn_time": 0}])
    car = sim.states[0]
    car["position_m"] = sim.roads["R1"]["length_m"] - 15
    car["speed_mps"] = 10

    # R1 approaches I2 from the west. At t=0, I2 gives the green to N/S.
    sim.step()

    assert car["waiting"] is True
    assert car["position_m"] == sim.roads["R1"]["length_m"] - sim.safe_distance
    assert car["speed_mps"] == 0


def test_following_vehicle_keeps_safe_distance():
    sim = create_simulation([
        {"id": "V1", "road_id": "R1", "spawn_time": 0},
        {"id": "V2", "road_id": "R1", "spawn_time": 0},
    ])
    leader, follower = sim.states
    leader["position_m"] = 100
    follower["position_m"] = 90

    sim.step()

    assert leader["position_m"] - follower["position_m"] >= sim.safe_distance


def test_vehicle_does_not_enter_full_next_road():
    vehicles = [{"id": "V0", "road_id": "R1", "spawn_time": 45}]
    vehicles.extend(
        {"id": f"V{i}", "road_id": "R3", "spawn_time": 45}
        for i in range(1, 21)
    )
    sim = create_simulation(vehicles)
    target = next(car for car in sim.states if car["id"] == "V0")
    target["position_m"] = sim.roads["R1"]["length_m"] - 15
    target["speed_mps"] = 10
    target["next_road_id"] = "R3"
    sim.time = 45  # I2 is green for the east-west approach at this point.

    sim.step()

    assert target["road_id"] == "R1"
    assert target["waiting"] is True
    assert target["position_m"] == sim.roads["R1"]["length_m"] - sim.safe_distance


def test_history_is_sampled_every_ten_model_seconds():
    sim = create_simulation([{"id": "V1", "road_id": "R1", "spawn_time": 0}], duration=20)
    while not sim.finished:
        sim.step()

    assert [point["time"] for point in sim.history] == [0, 10, 20]


def test_scenario_closure_has_configured_start_and_end():
    network = load_network(ROOT / "config" / "network.json")
    scenario = {
        "seed": 42,
        "events": [{"type": "road_closure", "road_id": "R17", "start_minute": 20, "duration_minutes": 15}],
    }
    sim = TrafficSimulation(network, [], duration_seconds=3600, scenario=scenario)

    assert "R17" not in sim.closed_roads(1199)
    assert "R17" in sim.closed_roads(1200)
    assert "R17" not in sim.closed_roads(2100)
