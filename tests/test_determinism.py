import json
from pathlib import Path

from stcs.core.network import load_network
from stcs.core.simulation import simulate_traffic
from stcs.core.traffic import generate_traffic


ROOT = Path(__file__).resolve().parents[1]


def run_scenario(seed):
    network = load_network(ROOT / "config" / "network.json")
    scenario = {
        "duration_minutes": 2,
        "vehicles_per_minute": 8,
        "seed": seed,
        "entry_weights": {},
        "events": [],
    }
    algorithms = json.loads((ROOT / "config" / "algorithms.json").read_text(encoding="utf-8"))
    vehicles = generate_traffic(network, scenario)
    return simulate_traffic(
        network,
        vehicles,
        duration_seconds=120,
        scenario=scenario,
        signal_plan=algorithms["fixed_signal_plan"],
        vehicle_model=algorithms["vehicle_model"],
    )


def test_same_seed_reproduces_traffic_and_simulation():
    assert run_scenario(42) == run_scenario(42)


def test_different_seed_changes_generated_traffic():
    a = run_scenario(42)
    b = run_scenario(43)
    assert a["vehicles"] != b["vehicles"]
