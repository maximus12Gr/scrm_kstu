"""Safety and reproducibility checks for the connected fixed-plan model."""

import copy
import json

import pytest

from app.config import settings
from app.simulation import create_engine
from app.simulation.traffic_engine import GAP_M, LANES, TrafficEngine, _Vehicle


@pytest.fixture
def network():
    return json.loads(settings.network_file.read_text(encoding="utf-8"))


def empty_engine(network, scenario="S1"):
    network = copy.deepcopy(network)
    network["scenarios"][scenario]["entry_rates_veh_h"] = {}
    network["pedestrian_defaults"] = {"enabled": False}
    return TrafficEngine(network, scenario, 42)


def set_engine_time(engine, time_s):
    engine.time = time_s
    for clock in engine._signal_clocks.values():
        engine._set_clock_cycle_position(clock, time_s % engine.cycle)


@pytest.mark.parametrize("time_s", [0, 15, 18, 49, 52, 53, 68, 71, 72, 91, 143])
def test_car_cannot_cross_on_yellow_or_red(network, time_s):
    engine = empty_engine(network)
    set_engine_time(engine, time_s)
    road = engine.roads["N1-I1"]
    car = _Vehicle(1, road.id, pos=road.length - 1, v=road.vmax, next_road="I1-I4")
    engine.on_road[road.id] = [car]
    engine.step(0.2)
    assert car.road == road.id
    assert car.pos < road.length
    assert not engine.on_road["I1-I4"]


def test_car_enters_junction_on_green_then_exits_after_clearance_time(network):
    engine = empty_engine(network)
    set_engine_time(engine, 25)
    road = engine.roads["N1-I1"]
    car = _Vehicle(1, road.id, pos=road.length - 1, v=10, next_road="I1-I4")
    engine.on_road[road.id] = [car]
    engine.step(0.1)
    assert car.road == road.id
    assert not engine.on_road[road.id]
    state = engine.get_state()
    assert state["vehicles"][0]["junction"] == {
        "intersection": "I1", "from_road": road.id, "to_road": "I1-I4", "progress": 0,
    }
    assert not engine._has_space("I1-I4")
    assert engine.get_state()["stats"]["vehicles_in_network"] == 1
    [transit] = engine.junction_transits("I1")
    first_speed = car.v
    engine.step(1)
    assert 0 < engine.get_state()["vehicles"][0]["junction"]["progress"] < 0.5
    assert first_speed <= car.v <= first_speed + 2
    engine.step(transit.duration - 1)
    assert car.road == "I1-I4" and car.pos == 0
    assert "junction" not in engine.get_state()["vehicles"][0]


def test_full_destination_blocks_intersection_even_if_entrance_is_clear(network):
    engine = empty_engine(network)
    set_engine_time(engine, 25)
    destination = engine.roads["I1-I4"]
    destination.capacity = 1
    engine.on_road[destination.id] = [_Vehicle(2, destination.id, pos=100)]
    road = engine.roads["N1-I1"]
    car = _Vehicle(1, road.id, pos=road.length - 1, v=road.vmax, next_road=destination.id)
    engine.on_road[road.id] = [car]
    engine.step(0.2)
    assert car.road == road.id
    assert car.pos < road.length
    assert len(engine.on_road[destination.id]) == 1


def test_simultaneous_turns_reserve_destination_capacity(network):
    engine = empty_engine(network)
    set_engine_time(engine, 10)
    destination = "I1-I2"
    engine.roads[destination].capacity = 1
    for number, road_id in enumerate(("N1-I1", "I4-I1"), 1):
        road = engine.roads[road_id]
        engine.on_road[road_id] = [
            _Vehicle(number, road_id, pos=road.length - 0.6, v=10, next_road=destination)
        ]
    engine.step(0.1)
    assert not engine.on_road[destination]
    assert len(engine.transits) == 1
    assert [t.to_road for t in engine.junction_transits("I1")] == [destination]
    assert len(engine._vehicles()) == 2
    assert sum(bool(engine.on_road[road_id]) for road_id in ("N1-I1", "I4-I1")) == 1


def test_car_already_near_stop_line_never_moves_backwards_when_merge_is_blocked(network):
    engine = empty_engine(network)
    set_engine_time(engine, 25)
    road = engine.roads["N1-I1"]
    car = _Vehicle(1, road.id, pos=road.length - 0.1, v=10, next_road="I1-I4")
    engine.on_road[road.id] = [car]
    engine.on_road["I1-I4"] = [_Vehicle(2, "I1-I4", pos=GAP_M + 0.1)]
    previous = car.pos
    engine.step(0.1)
    assert car.road == road.id
    assert car.pos >= previous


def test_following_gap_capacity_and_vehicle_conservation_during_rush_hour(network):
    engine = TrafficEngine(network, "S2", 7)
    for _ in range(1800):
        engine.step(0.1)
        for road_id, cars in engine.on_road.items():
            assert len(cars) <= engine.roads[road_id].capacity
            assert all(0 <= car.pos < engine.roads[road_id].length for car in cars)
            assert all(car.v <= engine.roads[road_id].vmax + 1e-8 for car in cars)
            for lane in LANES:
                following = [car for car in cars if lane in engine._occupied_lanes(car, engine.roads[road_id])]
                assert all(front.pos - rear.pos >= GAP_M - 1e-8 for front, rear in zip(following, following[1:]))
        assert engine.total_arrivals == (
            len(engine._vehicles()) + engine.completed + sum(len(queue) for queue in engine._arrivals.values())
        )
    assert engine.completed > 0


@pytest.mark.parametrize("incoming,turn,expected", [
    ("I2-I5", "straight", "I5-I8"), ("I2-I5", "right", "I5-I4"), ("I2-I5", "left", "I5-I6"),
    ("I8-I5", "straight", "I5-I2"), ("I8-I5", "right", "I5-I6"), ("I8-I5", "left", "I5-I4"),
    ("I4-I5", "straight", "I5-I6"), ("I4-I5", "right", "I5-I8"), ("I4-I5", "left", "I5-I2"),
    ("I6-I5", "straight", "I5-I4"), ("I6-I5", "right", "I5-I2"), ("I6-I5", "left", "I5-I8"),
])
def test_turn_probabilities_use_the_direction_of_travel(network, incoming, turn, expected):
    network["turn_probabilities"] = {name: float(name == turn) for name in ("straight", "right", "left")}
    engine = empty_engine(network)
    assert engine._choose_next(engine.roads[incoming]) == expected


def test_scenario_closure_starts_and_ends_at_configured_model_time(network):
    network["scenarios"]["S3"]["events"] = [
        {"road": "I5-I6", "at_s": 1, "duration_s": 1, "status": "closed"}
    ]
    engine = empty_engine(network, "S3")
    engine.step(1)
    assert engine.get_state()["roads"]["I5-I6"]["status"] == "closed"
    assert not engine._has_space("I5-I6")
    engine.step(1)
    assert engine.get_state()["roads"]["I5-I6"]["status"] == "open"


def test_speed_chunking_does_not_change_fixed_step_results(network):
    a, b = TrafficEngine(network, "S2", 123), TrafficEngine(network, "S2", 123)
    a.step(100)
    for _ in range(1000):
        b.step(0.1)
    assert a.get_state() == b.get_state()
    assert a.summary() == b.summary()


def test_completion_clamps_time_and_further_steps_do_nothing(network):
    network["scenarios"]["S1"]["duration_s"] = 1.05
    engine = TrafficEngine(network, "S1", 42)
    engine.step(10)
    assert engine.time == 1.05
    assert engine.finished
    state = engine.get_state()
    engine.step(5)
    assert engine.get_state() == state


@pytest.mark.parametrize("step", [0, -1, True, float("nan"), float("inf")])
def test_reject_invalid_step(network, step):
    with pytest.raises(ValueError):
        TrafficEngine(network, "S1", 42).step(step)


def test_factory_connects_the_traffic_model(network):
    assert isinstance(create_engine(network, "S1", 42, "fixed"), TrafficEngine)


def test_adaptive_signal_bounds_and_demand_adjustment(network):
    network = copy.deepcopy(network)
    network["scenarios"]["S1"]["entry_rates_veh_h"] = {}
    network["pedestrian_defaults"] = {"enabled": False}
    engine = TrafficEngine(network, "S1", 42, "adaptive")
    assert engine.signal("I5")["mode"] == "adaptive"
    assert 15 <= engine.signal("I5")["green_s"] <= 60

    north_road = engine.roads["I2-I5"]
    south_road = engine.roads["I8-I5"]
    engine.on_road[north_road.id] = [
        _Vehicle(i, north_road.id, stopped=True, stopped_since=0.0) for i in range(1, 5)
    ]
    engine.on_road[south_road.id] = [_Vehicle(5, south_road.id, stopped=True, stopped_since=0.0)]
    engine.time = 30
    engine._signal_clocks["I5"].phase = 5
    engine._signal_clocks["I5"].elapsed = 1
    engine._advance_signal_clocks(0)
    assert engine.signal("I5")["phase"] == "NS"
    assert engine.signal("I5")["green_s"] > 37.5

    engine.set_green_bounds(20, 30)
    assert 20 <= engine.signal("I5")["green_s"] <= 30
    assert engine.signal("I5")["ns_green_s"] <= 30


def test_coordinated_signals_use_repeatable_configured_offsets(network):
    network = copy.deepcopy(network)
    network["scenarios"]["S1"]["entry_rates_veh_h"] = {}
    network["pedestrian_defaults"] = {"enabled": False}
    first = TrafficEngine(network, "S1", 42, "coordinated")
    second = TrafficEngine(network, "S1", 42, "coordinated")
    assert first.signal("I1")["mode"] == "coordinated"
    phase_lengths = (first.green, first.yellow, first.all_red) * 2
    for index, intersection in enumerate(network["green_wave"]["intersections"]):
        clock = first._signal_clocks[intersection]
        position = sum(phase_lengths[:clock.phase]) + clock.elapsed
        expected = (-index * network["green_wave"]["travel_time_s"]) % first.cycle
        assert position == pytest.approx(expected)
        assert clock.green_s == first.green
    assert {node: first.signal(node) for node in first.intersections} == {
        node: second.signal(node) for node in second.intersections
    }

    first.step(30)
    second.step(30)
    assert first.get_state() == second.get_state()


def test_state_contains_per_intersection_queue_wait_speed_and_spillback_metrics(network):
    network = copy.deepcopy(network)
    network["scenarios"]["S1"]["entry_rates_veh_h"] = {}
    network["pedestrian_defaults"] = {"enabled": False}
    engine = TrafficEngine(network, "S1", 42, "adaptive")
    road = engine.roads["I2-I5"]
    engine.on_road[road.id] = [
        _Vehicle(1, road.id, v=0, stopped=True, stopped_since=0.0, wait_s=10)
    ]
    engine.time = 12
    metrics = engine.get_state()["intersections"]["I5"]["NS"]
    assert metrics == {
        "queue": 1, "vehicles": 1, "avg_wait_s": 12.0, "avg_speed_kmh": 0.0,
        "downstream_occupancy": 0.0,
    }


def test_spillback_reduces_green_without_violating_minimum(network):
    network = copy.deepcopy(network)
    network["scenarios"]["S1"]["entry_rates_veh_h"] = {}
    network["pedestrian_defaults"] = {"enabled": False}
    clear = TrafficEngine(network, "S1", 42, "adaptive")
    blocked = TrafficEngine(network, "S1", 42, "adaptive")
    for engine in (clear, blocked):
        north = engine.roads["I2-I5"]
        east = engine.roads["I4-I5"]
        engine.on_road[north.id] = [
            _Vehicle(i, north.id, stopped=True, stopped_since=0.0) for i in range(1, 11)
        ]
        engine.on_road[east.id] = [_Vehicle(11, east.id, stopped=True, stopped_since=0.0)]
    downstream = blocked.roads["I5-I8"]
    downstream.capacity = 1
    blocked.on_road[downstream.id] = [_Vehicle(12, downstream.id)]
    regular_green = clear._green_duration("I5", "NS")
    spillback_green = blocked._green_duration("I5", "NS")
    assert blocked._downstream_occupancy("I5", "NS") > 0.8
    assert 15 <= spillback_green < regular_green <= 60


def test_opposing_straight_flows_cross_together_but_not_the_cross_axis(network):
    """Встречные потоки одной оси едут одновременно; поперечная ось ждёт."""
    engine = empty_engine(network)
    set_engine_time(engine, 25)
    cars = {
        "N1-I1": _Vehicle(1, "N1-I1", next_road="I1-I4"),   # на юг, прямо
        "I4-I1": _Vehicle(2, "I4-I1", next_road="I1-N1"),   # на север, прямо
    }
    for road_id, car in cars.items():
        car.pos, car.v = engine.roads[road_id].length - 0.6, 10
        engine.on_road[road_id] = [car]
    clock = engine._signal_clocks["I1"]
    clock.phase, clock.elapsed = 3, 0.0  # прямо Север–Юг
    engine.step(0.1)
    assert sorted(t.vehicle.id for t in engine.junction_transits("I1")) == [1, 2]
    assert not engine._junction_free("I1", "E", "I1-I2")  # поперечный поток ждёт


def test_adaptive_mode_reduces_rush_hour_waiting_by_ten_percent(network):
    """Гипотеза ТЗ 7.3: в «Часе пик» адаптивный режим снижает ожидание не менее чем на 10 %."""
    results = {}
    for mode in ("fixed", "adaptive"):
        engine = TrafficEngine(network, "S2", 42, mode)
        while engine.time < 1200 - 1e-9:
            engine.step(10)
        results[mode] = engine.summary()
    assert results["adaptive"]["avg_trip_wait_s"] <= 0.9 * results["fixed"]["avg_trip_wait_s"]
    assert results["adaptive"]["completed_trips"] >= results["fixed"]["completed_trips"]
