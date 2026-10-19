"""Reproducible traffic generation from weighted network entry roads."""

import random


def generate_traffic(network, scenario):
    if not isinstance(scenario.get("seed"), int) or isinstance(scenario["seed"], bool):
        raise ValueError("Scenario seed must be an integer")
    duration_minutes = scenario.get("duration_minutes")
    vehicles_per_minute = scenario.get("vehicles_per_minute")
    for name, value in (("duration_minutes", duration_minutes), ("vehicles_per_minute", vehicles_per_minute)):
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError(f"{name} must be a positive integer")

    boundary_ids = {point["id"] for point in network.get("boundary_points", [])}
    entry_roads = [
        road for road in network.get("roads", [])
        if road.get("type") == "boundary"
        and road.get("from") in boundary_ids
        and road.get("to") not in boundary_ids
        and road.get("status", "open") != "closed"
    ]
    if not entry_roads:
        raise ValueError("No open entry roads found in the network")

    entry_weights = scenario.get("entry_weights", {})
    entry_ids = {road["id"] for road in entry_roads}
    unknown = set(entry_weights) - entry_ids
    if unknown:
        raise ValueError(f"Unknown or closed entry road IDs: {sorted(unknown)}")
    weights = [entry_weights.get(road["id"], 1) for road in entry_roads]
    if any(not isinstance(weight, (int, float)) or isinstance(weight, bool) or weight < 0 for weight in weights):
        raise ValueError("Entry weights must be non-negative numbers")
    if sum(weights) <= 0:
        raise ValueError("At least one entry weight must be positive")

    rng = random.Random(scenario["seed"])
    count = vehicles_per_minute * duration_minutes
    total_seconds = duration_minutes * 60
    vehicles = []
    for index in range(count):
        road = rng.choices(entry_roads, weights=weights, k=1)[0]
        vehicles.append({
            "id": f"V{index + 1}",
            "road_id": road["id"],
            "spawn_time": rng.randrange(total_seconds),
        })

    return sorted(vehicles, key=lambda vehicle: (vehicle["spawn_time"], vehicle["id"]))
