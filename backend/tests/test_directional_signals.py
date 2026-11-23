"""Independent opposing lights and route-specific arrows drive real vehicles."""

import json

import pytest

from app.config import settings
from app.simulation.traffic_engine import TrafficEngine, _Vehicle


@pytest.fixture
def engine():
    network = json.loads(settings.network_file.read_text(encoding="utf-8"))
    network["pedestrian_defaults"] = {"enabled": False}
    network["scenarios"]["S1"]["entry_rates_veh_h"] = {}
    return TrafficEngine(network, "S1", 42, "adaptive")


def congest_south(engine):
    road = engine.roads["I5-I8"]
    road.capacity = 1
    engine.on_road[road.id] = [_Vehicle(99, road.id, pos=200, stopped=True)]


def test_blocked_destination_splits_opposite_lights_and_increases_cross_green(engine):
    before = engine.signal("I5")
    congest_south(engine)
    engine._plan_adaptive_signals("I5", engine._signal_clocks["I5"])
    signal = engine.signal("I5")
    south = signal["directions"]["S"]["movements"]
    assert south["straight"]["color"] == "red" and south["straight"]["green_s"] == 0
    assert south["left"]["color"] == south["right"]["color"] == "green"
    assert south["left"]["green_s"] > before["directions"]["S"]["movements"]["left"]["green_s"]
    assert signal["directions"]["N"]["color"] == "green"
    assert signal["ew_green_s"] > before["ew_green_s"]
    # Clearing a road must not turn its red arrow green midway through a phase.
    engine.on_road["I5-I8"].clear()
    engine._advance_signal_clocks(1)
    assert engine.signal("I5")["directions"]["S"]["color"] == "red"


@pytest.mark.parametrize("destination,allowed", [("I5-I8", False), ("I5-I4", True), ("I5-I6", True)])
def test_actual_vehicle_obeys_its_movement_arrow(engine, destination, allowed):
    congest_south(engine)
    engine._plan_adaptive_signals("I5", engine._signal_clocks["I5"])
    road = engine.roads["I2-I5"]
    if not allowed:
        road.turns = {"straight": 1, "left": 0, "right": 0}
    car = _Vehicle(1, road.id, pos=road.length - 0.5, v=10, next_road=destination)
    engine.on_road[road.id] = [car]
    engine.step(0.1)
    assert bool(engine.junction_transits("I5")) is allowed
    if allowed:
        assert [t.to_road for t in engine.junction_transits("I5")] == [destination]
    else:
        assert car in engine.on_road[road.id] and car.pos < road.length


def test_free_opposite_direction_really_drives_while_south_waits(engine):
    congest_south(engine)
    engine._plan_adaptive_signals("I5", engine._signal_clocks["I5"])
    engine.roads["I2-I5"].turns = {"straight": 1, "left": 0, "right": 0}
    for number, incoming, outgoing in ((1, "I2-I5", "I5-I8"), (2, "I8-I5", "I5-I2")):
        road = engine.roads[incoming]
        engine.on_road[incoming] = [_Vehicle(number, incoming, pos=road.length - 0.5, v=10, next_road=outgoing)]
    engine.step(0.1)
    assert [t.vehicle.id for t in engine.junction_transits("I5")] == [2]
    assert engine.on_road["I2-I5"][0].id == 1


@pytest.mark.parametrize("at", [5, 20])
def test_new_congestion_ends_only_its_arrow_via_yellow_and_respects_minimum(engine, at):
    clock = engine._signal_clocks["I5"]
    clock.elapsed = at
    congest_south(engine)
    engine._advance_signal_clocks(0)
    deadline = max(at, engine.min_green_s)
    engine._advance_signal_clocks(deadline - at)
    signature = engine.signal_signature()
    assert engine.signal("I5")["directions"]["S"]["color"] == "yellow"
    assert engine.signal("I5")["directions"]["N"]["color"] == "green"
    engine._advance_signal_clocks(2.9)
    assert engine.signal("I5")["directions"]["S"]["color"] == "yellow"
    engine._advance_signal_clocks(0.1)
    assert engine.signal("I5")["directions"]["S"]["color"] == "red"
    assert engine.signal_signature() != signature
    engine.set_green_bounds(30, 60)
    assert engine.signal("I5")["directions"]["S"]["color"] == "red"


def test_populated_phase_still_has_yellow_and_all_red_before_cross_axis(engine):
    duration = engine.signal("I5")["green_s"]
    engine._advance_signal_clocks(duration)
    assert engine.signal("I5")["ns"] == "yellow"
    engine._advance_signal_clocks(3)
    assert all(d["color"] == "red" for d in engine.signal("I5")["directions"].values())
    engine._advance_signal_clocks(1)
    assert engine.signal("I5")["directions"]["E"]["color"] == "green"
    assert engine.signal("I5")["directions"]["N"]["color"] == "red"


@pytest.mark.parametrize("heading,incoming,straight,turns", [
    ("S", "I2-I5", "I5-I8", {"I5-I4", "I5-I6"}),
    ("N", "I8-I5", "I5-I2", {"I5-I4", "I5-I6"}),
    ("E", "I4-I5", "I5-I6", {"I5-I2", "I5-I8"}),
    ("W", "I6-I5", "I5-I4", {"I5-I2", "I5-I8"}),
])
def test_existing_straight_route_changes_to_green_turn(engine, heading, incoming, straight, turns):
    destination = engine.roads[straight]
    destination.capacity = 1
    engine.on_road[straight] = [_Vehicle(99, straight, pos=150, stopped=True)]
    clock = engine._signal_clocks["I5"]
    clock.phase = 0 if heading in ("N", "S") else 3
    engine._plan_adaptive_signals("I5", clock)
    road = engine.roads[incoming]
    car = _Vehicle(1, incoming, pos=road.length - 0.5, v=10, next_road=straight)
    engine.on_road[incoming] = [car]
    assert engine._light_for("I5", heading, straight) == "red"
    engine.step(0.1)
    assert car.lane_from == "straight"
    assert not engine.junction_transits("I5")
    engine.step(0.5)
    lane_position = engine._lane_state(car, road)["lane_position"]
    assert 0 < lane_position < 2 and lane_position != 1
    assert not engine.junction_transits("I5")
    engine.step(1.5)
    [transit] = engine.junction_transits("I5")
    assert transit.vehicle is car
    assert transit.to_road in turns


def test_green_turn_with_space_wins_over_other_green_but_full_turn(engine):
    congest_south(engine)
    full_turn = engine.roads["I5-I6"]
    full_turn.capacity = 1
    engine.on_road[full_turn.id] = [_Vehicle(100, full_turn.id, pos=150)]
    engine._plan_adaptive_signals("I5", engine._signal_clocks["I5"])
    road = engine.roads["I2-I5"]
    car = _Vehicle(1, road.id, pos=road.length - 0.5, v=10, next_road="I5-I8")
    engine.on_road[road.id] = [car]
    engine.step(2)
    assert [t.to_road for t in engine.junction_transits("I5")] == ["I5-I4"]


def test_no_green_alternative_means_waiting_instead_of_crossing_red(engine):
    congest_south(engine)
    for road_id in ("I5-I4", "I5-I6"):
        engine.roads[road_id].status = "closed"
    engine._plan_adaptive_signals("I5", engine._signal_clocks["I5"])
    road = engine.roads["I2-I5"]
    car = _Vehicle(1, road.id, pos=road.length - 0.5, v=10, next_road="I5-I8")
    engine.on_road[road.id] = [car]
    engine.step(0.1)
    assert not engine.junction_transits("I5")
    assert car in engine.on_road[road.id]
    assert car.next_road == "I5-I8"


def test_permitted_existing_route_is_kept(engine):
    road = engine.roads["I2-I5"]
    car = _Vehicle(1, road.id, pos=road.length - 0.5, v=10, next_road="I5-I8")
    engine.on_road[road.id] = [car]
    engine.step(0.1)
    assert [t.to_road for t in engine.junction_transits("I5")] == ["I5-I8"]


def test_yellow_arrows_are_not_selected_as_green_alternatives(engine):
    congest_south(engine)
    clock = engine._signal_clocks["I5"]
    engine._plan_adaptive_signals("I5", clock)
    clock.phase = 1
    road = engine.roads["I2-I5"]
    car = _Vehicle(1, road.id, pos=road.length - 0.5, v=10, next_road="I5-I8")
    engine.on_road[road.id] = [car]
    assert engine._choose_next(road, green_only=True) is None
    engine.step(0.1)
    assert not engine.junction_transits("I5")


def test_turn_choice_avoids_an_occupied_pedestrian_crossing(engine):
    congest_south(engine)
    engine._plan_adaptive_signals("I5", engine._signal_clocks["I5"])
    road = engine.roads["I2-I5"]
    engine.pedestrians.crossing["I5-E"] = [object()]
    assert engine._choose_next(road, green_only=True) == "I5-I4"


def test_three_lanes_let_turning_cars_pass_a_red_straight_lane(engine):
    congest_south(engine)
    engine._plan_adaptive_signals("I5", engine._signal_clocks["I5"])
    road = engine.roads["I2-I5"]
    destinations = ("I5-I6", "I5-I8", "I5-I4")
    cars = [
        _Vehicle(i, road.id, pos=road.length - 0.5, v=10, next_road=destination)
        for i, destination in enumerate(destinations, start=1)
    ]
    engine.on_road[road.id] = cars.copy()
    engine.step(0.1)
    assert [car.lane for car in cars] == ["left", "straight", "right"]
    assert engine.on_road[road.id] == [cars[1]]
    assert cars[1].next_road == destinations[1]  # No safe space to change lane.
    assert {t.to_road for t in engine.junction_transits("I5")} == {destinations[0], destinations[2]}


def test_opposing_turns_can_enter_different_lanes_of_the_same_road(engine):
    destination = "I5-I4"
    for index, approach in enumerate(("I2-I5", "I8-I5"), start=1):
        road = engine.roads[approach]
        engine.on_road[approach] = [
            _Vehicle(index, road.id, pos=road.length - 0.5, v=10, next_road=destination)
        ]
    engine.step(0.1)
    transits = engine.junction_transits("I5")
    assert {transit.vehicle.lane for transit in transits} == {"left", "right"}
    assert all(transit.to_road == destination for transit in transits)
    assert not engine._junction_free("I5", "S", "I5-I8")
