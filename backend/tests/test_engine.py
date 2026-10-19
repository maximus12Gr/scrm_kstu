import pytest

from app.network_loader import NetworkFileError, layout, read_config
from app.simulation.bayaman_engine import BayamanEngine
from stcs.core.simulation import simulate_traffic
from stcs.core.traffic import generate_traffic


@pytest.fixture(scope="module")
def config():
    return read_config()[0]


def run(engine, seconds, dt=0.1):
    for _ in range(round(seconds / dt)):
        engine.step(dt)
    return engine


def test_config_is_valid(config):
    net = config["network"]
    assert len(net["intersections"]) == 9
    assert len(net["boundary_points"]) == 12
    assert sum(r["type"] == "internal" for r in net["roads"]) == 24
    assert set(config["scenarios"]) == {"S1", "S2", "S3"}


def test_bad_config_rejected(tmp_path, config):
    import json

    for name in ("scenarios.json", "algorithms.json"):
        (tmp_path / name).write_text(
            json.dumps({"scenarios": list(config["scenarios"].values())} if name == "scenarios.json"
                       else config["algorithms"]), encoding="utf-8")
    bad = json.loads(json.dumps(config["network"]))
    bad["roads"][0]["to"] = "NOPE"
    (tmp_path / "network.json").write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(NetworkFileError):
        read_config(tmp_path)


def test_layout_is_grid(config):
    coords = layout(config["network"])
    assert coords["I1"][:2] == (0, 0) and coords["I9"][:2] == (600, 600)
    assert len(coords) == 21


def test_same_seed_same_result(config):
    a = run(BayamanEngine(config, "S1", 123), 300)
    b = run(BayamanEngine(config, "S1", 123), 300)
    assert a.get_state() == b.get_state()


def test_different_seed_differs(config):
    a = run(BayamanEngine(config, "S1", 1), 300)
    b = run(BayamanEngine(config, "S1", 2), 300)
    assert a.get_state() != b.get_state()


def test_matches_batch_simulation(config):
    """Пошаговый запуск на сервере даёт тот же итог, что и simulate_traffic Баямана."""
    sc = config["scenarios"]["S3"]
    net, alg = config["network"], config["algorithms"]
    batch = simulate_traffic(net, generate_traffic(net, sc), sc["duration_minutes"] * 60, scenario=sc,
                             signal_plan=alg["fixed_signal_plan"], vehicle_model=alg["vehicle_model"])
    e = BayamanEngine(config, "S3", sc["seed"])
    while not e.finished:
        e.step(0.5)
    assert e.time == pytest.approx(3600)
    assert e.summary()["history"] == batch["history"]
    assert e.summary()["completed_trips"] == batch["vehicles_finished"] > 0


def test_signals_follow_plan(config):
    e = BayamanEngine(config, "S1", 1)
    plan = config["algorithms"]["fixed_signal_plan"]
    g, y = plan["green_seconds"], plan["yellow_seconds"]
    assert e.get_state()["signals"]["I5"]["phase"] == "NS_GREEN"
    run(e, g + 1, dt=1)
    assert e.get_state()["signals"]["I5"]["phase"] == "NS_YELLOW"
    run(e, y + 1, dt=1)
    assert e.get_state()["signals"]["I5"]["phase"] == "EW_GREEN"


def test_road_closure_in_state(config):
    e = BayamanEngine(config, "S3", 42)
    ev = config["scenarios"]["S3"]["events"][0]
    run(e, ev["start_minute"] * 60 + 2, dt=1)
    assert e.get_state()["roads"][ev["road_id"]]["status"] == "closed"


def test_state_shape(config):
    s = run(BayamanEngine(config, "S2", 42), 120, dt=1).get_state()
    assert s["vehicles"] and set(s["signals"]) == {f"I{i}" for i in range(1, 10)}
    car = s["vehicles"][0]
    assert {"id", "road", "pos_m", "speed_kmh", "x", "y", "waiting"} <= car.keys()
    assert s["stats"]["vehicles_in_network"] == len(s["vehicles"])
