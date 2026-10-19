
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from stcs.core.network import load_network
from stcs.core.scenarios import load_scenarios
from stcs.core.simulation import simulate_traffic
from stcs.core.traffic import generate_traffic


app = FastAPI(
    title="Smart Traffic Control System",
    description="API для моделирования дорожного движения",
    version="1.0.0"
)

# Путь к папке проекта
BASE_DIR = Path(__file__).resolve().parents[2]
CONFIG_DIR = BASE_DIR / "config"


@app.get("/")
def home():
    return {
        "message": "Smart Traffic Control System API",
        "status": "running"
    }


@app.get("/network")
def get_network():
    try:
        return load_network(CONFIG_DIR / "network.json")
    except (ValueError, FileNotFoundError) as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.get("/scenarios")
def get_scenarios():
    try:
        return load_scenarios(CONFIG_DIR / "scenarios.json")
    except (ValueError, FileNotFoundError) as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.post("/simulate/{scenario_id}")
def simulate(scenario_id: str):
    try:
        network = load_network(CONFIG_DIR / "network.json")
        scenarios = load_scenarios(CONFIG_DIR / "scenarios.json")
        simulation_config = json.loads(
            (CONFIG_DIR / "algorithms.json").read_text(encoding="utf-8")
        )
    except (ValueError, FileNotFoundError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=400, detail=str(error))

    scenario = next(
        (item for item in scenarios if item["id"] == scenario_id),
        None
    )

    if scenario is None:
        raise HTTPException(
            status_code=404,
            detail=f"Scenario '{scenario_id}' not found"
        )

    try:
        vehicles = generate_traffic(network, scenario)
        result = simulate_traffic(
            network,
            vehicles,
            duration_seconds=scenario["duration_minutes"] * 60,
            scenario=scenario,
            signal_plan=simulation_config["fixed_signal_plan"],
            vehicle_model=simulation_config["vehicle_model"],
        )
    except (ValueError, KeyError, TypeError) as error:
        raise HTTPException(status_code=400, detail=str(error))

    return {
        "scenario_id": scenario["id"],
        "scenario_name": scenario["name"],
        "vehicles_count": result["vehicles_total"],
        "vehicles_finished": result["vehicles_finished"],
        "history": result["history"],
        "vehicles": result["vehicles"],
    }
