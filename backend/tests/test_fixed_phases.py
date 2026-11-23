"""Protected turns, straight traffic and pedestrian windows in the fixed plan."""

import json

import pytest

from app.config import settings
from app.simulation.traffic_engine import TrafficEngine, _Vehicle


@pytest.fixture
def engine():
    network = json.loads(settings.network_file.read_text(encoding="utf-8"))
    network["scenarios"]["S1"]["entry_rates_veh_h"] = {}
    network["pedestrian_defaults"].update(initial_waiting=2, arrival_rate_ped_h=0)
    return TrafficEngine(network, "S1", 42, "fixed")


def test_full_cycle_has_protected_movements_and_yellow_between_every_group(engine):
    assert engine.cycle == 144
    for axis in ("NS", "EW"):
        for turns, duration in (({"left", "right"}, 15), ({"straight"}, 30), ({"left", "right"}, 15)):
            for color, seconds in (("green", duration), ("yellow", 3), ("red", 1)):
                signal = engine.signal("I5")
                assert signal["remaining_s"] == seconds
                for heading, direction in signal["directions"].items():
                    active = heading in ("N", "S") if axis == "NS" else heading in ("E", "W")
                    for turn, movement in direction["movements"].items():
                        expected = color if active and turn in turns else "red"
                        assert movement["color"] == expected
                        assert engine._light_for("I5", heading, movement["to_road"]) == expected
                assert signal["pedestrian_hold"] == (turns != {"straight"} or color != "green")
                engine.step(seconds)
    assert engine.time == 144
    assert engine.signal("I5")["movement_phase"] == "turns"
    assert engine.signal("I5")["ns"] == "green"


@pytest.mark.parametrize("start,allowed", [(0, {"left", "right"}), (19, {"straight"}), (53, {"left", "right"})])
@pytest.mark.parametrize("axis,offset", [("NS", 0), ("EW", 72)])
def test_only_cars_with_green_arrows_enter_from_both_sides(engine, start, allowed, axis, offset):
    engine.pedestrians.enabled = False
    if start + offset:
        engine.step(start + offset)
    incoming = ("I2-I5", "I8-I5") if axis == "NS" else ("I4-I5", "I6-I5")
    number = 1
    for road_id in incoming:
        road = engine.roads[road_id]
        for turn, target in engine._movement_roads("I5", road.heading).items():
            engine.on_road[road_id].append(_Vehicle(
                number, road_id, pos=road.length - 0.6, v=10, next_road=target, lane=turn,
            ))
            number += 1
    engine.step(0.1)
    transits = engine.junction_transits("I5")
    assert len(transits) == 2 * len(allowed)
    assert {transit.vehicle.lane for transit in transits} == allowed
    assert all(car.lane not in allowed for road_id in incoming for car in engine.on_road[road_id])


def test_people_wait_during_turns_and_cross_only_parallel_to_straight_traffic(engine):
    engine.step(19)
    assert not any(engine.pedestrians.crossing.values())
    assert all(len(people) == 2 for people in engine.pedestrians.waiting.values())
    engine.step(0.1)
    for key, crossing in engine.pedestrians.crosswalks.items():
        assert bool(engine.pedestrians.crossing[key]) == (crossing["axis"] == "NS")
    engine.step(33.9)
    assert engine.time == 53
    assert not any(engine.pedestrians.crossing.values())
    assert all(crossing["signal"] == "stop" for crossing in engine.get_state()["crosswalks"])
    engine.step(38.1)
    for key, crossing in engine.pedestrians.crosswalks.items():
        assert bool(engine.pedestrians.crossing[key]) == (crossing["axis"] == "EW")


def test_east_west_demo_starts_with_its_turning_phase(engine):
    network = json.loads(settings.network_file.read_text(encoding="utf-8"))
    demo = TrafficEngine(network, "D_EW", 42, "fixed")
    signal = demo.signal("I5")
    assert signal["movement_phase"] == "turns"
    assert signal["ew"] == "green" and signal["ns"] == "red"
    assert signal["directions"]["E"]["movements"]["straight"]["color"] == "red"
