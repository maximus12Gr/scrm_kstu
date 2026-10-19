"""Load and validate traffic-scenario configuration."""

import json
from pathlib import Path


def load_scenarios(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("scenarios"), list):
        raise ValueError("Scenarios file must contain a scenarios list")

    ids = set()
    for scenario in data["scenarios"]:
        if not isinstance(scenario, dict):
            raise ValueError("Each scenario must be an object")
        required = {"id", "name", "duration_minutes", "vehicles_per_minute", "seed"}
        if not required.issubset(scenario):
            raise ValueError("Scenario is missing required fields")
        if not isinstance(scenario["id"], str) or not scenario["id"] or scenario["id"] in ids:
            raise ValueError("Scenario IDs must be unique, non-empty strings")
        ids.add(scenario["id"])
        if not isinstance(scenario["name"], str) or not scenario["name"]:
            raise ValueError(f"Scenario {scenario['id']} has an invalid name")
        for field in ("duration_minutes", "vehicles_per_minute"):
            value = scenario[field]
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ValueError(f"Scenario {scenario['id']}: {field} must be a positive integer")
        if not isinstance(scenario["seed"], int) or isinstance(scenario["seed"], bool):
            raise ValueError(f"Scenario {scenario['id']} seed must be an integer")

        entry_weights = scenario.get("entry_weights", {})
        if not isinstance(entry_weights, dict):
            raise ValueError(f"Scenario {scenario['id']} entry_weights must be an object")
        for road_id, weight in entry_weights.items():
            if not isinstance(road_id, str) or not road_id:
                raise ValueError("Entry-weight keys must be non-empty road IDs")
            if not isinstance(weight, (int, float)) or isinstance(weight, bool) or weight < 0:
                raise ValueError(f"Scenario {scenario['id']} has an invalid entry weight")

        events = scenario.get("events", [])
        if not isinstance(events, list):
            raise ValueError(f"Scenario {scenario['id']} events must be a list")
        for event in events:
            if not isinstance(event, dict) or event.get("type") != "road_closure":
                raise ValueError(f"Scenario {scenario['id']} has an unsupported event")
            if not isinstance(event.get("road_id"), str) or not event["road_id"]:
                raise ValueError("Road-closure event must have a road_id")
            for field in ("start_minute", "duration_minutes"):
                value = event.get(field)
                if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                    raise ValueError(f"Road-closure {field} must be a non-negative integer")
            if event["duration_minutes"] == 0:
                raise ValueError("Road-closure duration_minutes must be positive")
            if event["start_minute"] + event["duration_minutes"] > scenario["duration_minutes"]:
                raise ValueError("Road-closure event extends beyond its scenario")

    return data["scenarios"]
