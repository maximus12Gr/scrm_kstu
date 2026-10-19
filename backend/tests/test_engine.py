import json

import pytest

from app.config import settings
from app.network_loader import NetworkFileError, validate_network
from app.simulation.stub_engine import StubEngine


@pytest.fixture(scope="module")
def network():
    return json.loads(settings.network_file.read_text(encoding="utf-8"))


def test_network_file_is_valid(network):
    validate_network(network)
    kinds = [r["kind"] for r in network["roads"]]
    assert kinds.count("internal") == 24
    assert len(network["gates"]) == 12
    assert sum(1 for n in network["nodes"] if n["type"] == "intersection") == 9


def test_validation_rejects_bad_road(network):
    bad = json.loads(json.dumps(network))
    bad["roads"][0]["to"] = "NOPE"
    with pytest.raises(NetworkFileError):
        validate_network(bad)


def test_same_seed_same_result(network):
    a, b = StubEngine(network, "S1", 123), StubEngine(network, "S1", 123)
    for _ in range(3000):
        a.step(0.1)
        b.step(0.1)
    assert a.get_state() == b.get_state()


def test_different_seed_differs(network):
    a, b = StubEngine(network, "S1", 1), StubEngine(network, "S1", 2)
    for _ in range(3000):
        a.step(0.1)
        b.step(0.1)
    assert a.get_state() != b.get_state()


def test_fixed_cycle(network):
    e = StubEngine(network, "S1", 1)
    expected = {0: ("NS", "green"), 41: ("NS", "yellow"), 44: ("NS", "red"),
                45: ("EW", "green"), 86: ("EW", "yellow"), 89: ("EW", "red")}
    for t, (phase, light) in expected.items():
        e.time = t + 0.01
        s = e.signal("I5")
        assert s["phase"] == phase
        assert (s["ns"] if phase == "NS" else s["ew"]) == light
        assert (s["ew"] if phase == "NS" else s["ns"]) == "red"


def test_scenario_finishes(network):
    e = StubEngine(network, "S1", 5)
    while not e.finished:
        e.step(0.5)
    assert e.time == pytest.approx(3600)
    assert e.summary()["completed_trips"] > 0
