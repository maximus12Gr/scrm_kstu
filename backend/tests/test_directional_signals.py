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
