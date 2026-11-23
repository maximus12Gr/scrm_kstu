"""Pedestrians and cars share model time and actually respect one another."""

import copy
import json

import pytest

from app.config import settings
from app.simulation.traffic_engine import TrafficEngine, _Vehicle


@pytest.fixture
def network():
    return json.loads(settings.network_file.read_text(encoding="utf-8"))


def isolated_engine(network, *, initial_waiting=0):
    network = copy.deepcopy(network)
    network["scenarios"]["S1"]["entry_rates_veh_h"] = {}
    network["pedestrian_defaults"] = {
        **network["pedestrian_defaults"], "initial_waiting": initial_waiting, "arrival_rate_ped_h": 0,
    }
    # Shared pedestrian conflict rules also apply to the coordinated axis plan.
    engine = TrafficEngine(network, "S1", 42, "coordinated")
    for clock in engine._signal_clocks.values():
        engine._set_clock_cycle_position(clock, 0)
    return engine


def set_engine_time(engine, time_s):
    engine.time = time_s
    elapsed = time_s % engine.cycle
    durations = (engine.green, engine.yellow, engine.all_red) * 2
    phase = 0
    while phase < len(durations) - 1 and elapsed >= durations[phase] - 1e-9:
        elapsed -= durations[phase]
        phase += 1
    for clock in engine._signal_clocks.values():
        clock.phase = phase
        clock.elapsed = elapsed


def add_car(engine, *, outgoing="I1-I2", incoming="N1-I1", number=1):
    road = engine.roads[incoming]
    car = _Vehicle(number, incoming, pos=road.length - 0.6, v=10, next_road=outgoing)
    engine.on_road[incoming].append(car)
    return car


def test_initial_state_has_real_waiting_people_on_both_pavements(network):
    engine = TrafficEngine(network, "S1", 42)
    state = engine.get_state()
    assert len(state["crosswalks"]) == 36
    assert len(state["pedestrians"]) == 72
    for crossing in state["crosswalks"]:
        people = [person for person in state["pedestrians"] if person["crosswalk_id"] == crossing["id"]]
        assert crossing["waiting"] == 2 and crossing["crossing"] == 0
        assert {person["direction"] for person in people} == {-1, 1}
        assert all(person["status"] == "waiting" and person["progress"] == 0 for person in people)


@pytest.mark.parametrize("time_s,ns,ew,remaining", [
    (0, "green", "red", 41), (41, "yellow", "red", 3), (44, "red", "red", 1),
    (45, "red", "green", 41), (86, "red", "yellow", 3), (89, "red", "red", 1),
])
def test_signal_countdown_matches_the_actual_90_second_plan(network, time_s, ns, ew, remaining):
    engine = isolated_engine(network)
    set_engine_time(engine, time_s)
    signal = engine.get_state()["signals"]["I5"]
    assert signal["ns"] == ns and signal["ew"] == ew
    assert signal["lights"] == {"NS": ns, "EW": ew}
    assert signal["remaining_s"] == remaining


def test_parallel_crossings_walk_while_perpendicular_crossings_really_wait(network):
    engine = isolated_engine(network, initial_waiting=2)
    engine.step(5)
    state = engine.get_state()
    for crossing in state["crosswalks"]:
        people = [person for person in state["pedestrians"] if person["crosswalk_id"] == crossing["id"]]
        if crossing["side"] in ("E", "W"):
            assert crossing["axis"] == "NS" and crossing["signal"] == "walk"
            assert crossing["crossing"] == 2 and crossing["waiting"] == 0
            assert all(person["status"] == "crossing" and person["progress"] == 0.5 for person in people)
        else:
            assert crossing["axis"] == "EW" and crossing["signal"] == "stop"
            assert crossing["waiting"] == 2 and crossing["crossing"] == 0
            assert all(person["status"] == "waiting" and person["wait_s"] == 5 for person in people)


def test_people_on_red_wait_until_the_other_direction_gets_green(network):
    engine = isolated_engine(network, initial_waiting=2)
    engine.step(45)
    state = engine.get_state()
    assert all(person["status"] == "waiting" and person["wait_s"] == 45 for person in state["pedestrians"])
    assert {person["side"] for person in state["pedestrians"]} == {"N", "S"}
    engine.step(0.1)
    assert all(person["status"] == "crossing" and person["wait_s"] == 45 for person in engine.get_state()["pedestrians"])


def test_late_arrival_does_not_start_without_time_to_finish(network):
    engine = isolated_engine(network)
    set_engine_time(engine, 30)
    person = engine.pedestrians._arrive("I5-E", 30)
    engine.step(11)
    state = engine.get_state()
    assert state["signals"]["I5"]["ns"] == "yellow"
    assert not engine.pedestrians.crossing["I5-E"]
    assert engine.pedestrians.waiting["I5-E"] == [person]
    assert state["pedestrians"][0]["wait_s"] == 11


def test_last_safe_start_finishes_two_seconds_before_yellow(network):
    engine = isolated_engine(network)
    set_engine_time(engine, 29)
    engine.pedestrians._arrive("I5-E", 29)
    engine.step(0.1)
    state = engine.get_state()
    assert state["pedestrians"][0]["status"] == "crossing"
    crossing = next(item for item in state["crosswalks"] if item["id"] == "I5-E")
    assert crossing["signal"] == "clearance"
    engine.step(9.9)
    assert engine.time == 39
    assert not engine.get_state()["pedestrians"]
    assert engine.get_state()["signals"]["I5"]["remaining_s"] == 2
    assert engine.get_state()["stats"]["pedestrians_completed"] == 1


def test_turning_car_yields_to_the_person_on_its_outgoing_arm(network):
    engine = isolated_engine(network)
    engine.pedestrians._arrive("I1-E", 0)
    car = add_car(engine)
    engine.step(5)
    assert car.road == "N1-I1" and car.v == 0
    assert not engine.junction_transits("I1")
    assert engine.pedestrians.crossing["I1-E"]
    engine.step(6)
    assert not engine.pedestrians.crossing["I1-E"]
    assert [transit.vehicle for transit in engine.junction_transits("I1")] == [car]


def test_parallel_pedestrians_do_not_block_straight_traffic(network):
    engine = isolated_engine(network)
    engine.pedestrians._arrive("I1-E", 0)
    car = add_car(engine, outgoing="I1-I4")
    engine.step(0.1)
    assert engine.pedestrians.crossing["I1-E"]
    assert [transit.vehicle for transit in engine.junction_transits("I1")] == [car]


def test_person_waits_for_a_turning_car_already_in_the_intersection(network):
    engine = isolated_engine(network)
    add_car(engine)
    engine.step(0.1)
    [transit] = engine.junction_transits("I1")
    person = engine.pedestrians._arrive("I1-E", engine.time)
    engine.step(0.5)
    assert engine.pedestrians.waiting["I1-E"] == [person]
    assert not engine.pedestrians.crossing["I1-E"]
    engine.step(transit.duration - 0.5)
    assert not engine.junction_transits("I1")
    engine.step(0.1)
    assert engine.pedestrians.crossing["I1-E"] == [person]
    assert not engine.pedestrians.waiting["I1-E"]


def test_opposing_movements_use_the_intersection_one_at_a_time(network):
    engine = isolated_engine(network)
    add_car(engine, outgoing="I1-I4")
    add_car(engine, incoming="I4-I1", outgoing="I1-W1", number=2)
    engine.step(0.1)
    # Левый поворот (I4-I1 → I1-W1) пересекает встречный прямой поток.
    [transit] = engine.junction_transits("I1")
    assert len(engine.transits) == 1
    assert sum(len(engine.on_road[road]) for road in ("N1-I1", "I4-I1")) == 1
    engine.step(1)
    assert [t.vehicle.id for t in engine.junction_transits("I1")] == [transit.vehicle.id]
    assert len(engine._vehicles()) == 2


def test_seeded_pedestrian_streams_repeat_and_do_not_consume_vehicle_arrival_rng(network):
    a, b = TrafficEngine(network, "S2", 7), TrafficEngine(network, "S2", 7)
    disabled = copy.deepcopy(network)
    disabled["pedestrian_defaults"]["enabled"] = False
    no_people = TrafficEngine(disabled, "S2", 7)
    a.step(100)
    b.step(100)
    no_people.step(100)
    assert a.get_state() == b.get_state()
    assert a.summary() == b.summary()
    assert a.total_arrivals == no_people.total_arrivals
    assert a._next_arrival == no_people._next_arrival
    assert {gate: rng.getstate() for gate, rng in a._arrival_rng.items()} == {
        gate: rng.getstate() for gate, rng in no_people._arrival_rng.items()
    }


def test_pedestrian_conservation_and_no_vehicle_conflicts_across_two_cycles(network):
    engine = TrafficEngine(network, "S2", 12)
    for _ in range(1800):
        engine.step(0.1)
        stats = engine.pedestrians.stats()
        assert engine.pedestrians.total_arrived == sum(stats.values())
        for key, people in engine.pedestrians.crossing.items():
            if people:
                crosswalk = engine.pedestrians.crosswalks[key]
                assert engine.signal(crosswalk["intersection"])[crosswalk["axis"].lower()] == "green"
        for transit in engine.transits.values():
            incoming, outgoing = engine.roads[transit.from_road], engine.roads[transit.to_road]
            if incoming.heading != outgoing.heading:
                assert not engine.pedestrians.blocks_turn(transit.intersection, outgoing.heading)
            assert len(engine.on_road[transit.to_road]) + 1 <= outgoing.capacity
    assert engine.pedestrians.completed > 0
    assert engine.summary()["pedestrian_avg_wait_s"] is not None


@pytest.mark.parametrize("setting,value", [
    ("initial_waiting", -1), ("walking_speed_m_s", 0), ("crossing_length_m", 0),
    ("arrival_rate_ped_h", -1), ("clearance_buffer_s", -1),
])
def test_invalid_pedestrian_configuration_is_rejected(network, setting, value):
    network["pedestrian_defaults"][setting] = value
    with pytest.raises(ValueError):
        TrafficEngine(network, "S1", 42)
