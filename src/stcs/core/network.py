import json
import math
from pathlib import Path
def load_network(path):
    file_path = Path(path)
    content = file_path.read_text(encoding="utf-8")
    data = json.loads(content)
    if "intersections" not in data or "roads" not in data:
        raise ValueError("Invalid network data: missing 'intersections' or 'roads' keys")
    if not isinstance(data["intersections"], list) or not isinstance(data["roads"], list):
        raise ValueError("Invalid network data: 'intersections' and 'roads' must be lists")
    for intersection in data["intersections"]:
        if not isinstance(intersection, dict) or "id" not in intersection :
            raise ValueError("Invalid intersection data: each intersection must be a dict with 'id'")
    intersection_ids = {intersection["id"] for intersection in data["intersections"]}
    for road in data["roads"]:
        if not isinstance(road, dict) or "id" not in road or "from" not in road or "to" not in road or "length_m" not in road or "speed_limit_kmh" not in road:
            raise ValueError("Invalid road data: each road must be a dict with 'id', 'from', 'to', 'length_m', 'speed_limit_kmh'")
        if "turn_probabilities" not in road or not isinstance(road["turn_probabilities"], dict):
            raise ValueError(f"Road {road['id']} has invalid turn probabilities")
        if road["turn_probabilities"].keys() != {"straight", "left", "right"}:
            raise ValueError(f"Road {road['id']} has invalid turn probabilities keys")
        for probability in road["turn_probabilities"].values():
            if not isinstance(probability, (int, float)) or not 0 <= probability <= 1:
                raise ValueError(f"Road {road['id']} has an invalid probability")
        if not math.isclose(road["turn_probabilities"]["straight"] + road["turn_probabilities"]["left"] + road["turn_probabilities"]["right"], 1.0):
            raise ValueError(f"Road {road['id']} has turn probabilities that do not sum to 1")
        if road["from"] not in intersection_ids or road["to"] not in intersection_ids:
            raise ValueError(f"Road {road['id']} references an unknown intersection")
        if not (200 <= road["length_m"] <= 750):
            raise ValueError(f"Road {road['id']} has an invalid length: {road['length_m']}")
        if not (40 <= road["speed_limit_kmh"] <= 60):
            raise ValueError(f"Road {road['id']} has an invalid speed limit: {road['speed_limit_kmh']}")
    return data