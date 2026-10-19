"""Load and validate the road-network configuration."""

import json
import math
from pathlib import Path


_VALID_SIDES = {"north", "east", "south", "west"}
_VALID_ROAD_TYPES = {"internal", "boundary"}
_VALID_ROAD_STATUSES = {"open", "slow", "closed"}


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def load_network(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    required = {"intersections", "boundary_points", "roads"}
    if not isinstance(data, dict) or not required.issubset(data):
        raise ValueError("Network must contain intersections, boundary_points and roads")

    intersections = data["intersections"]
    boundary_points = data["boundary_points"]
    roads = data["roads"]
    if not all(isinstance(items, list) for items in (intersections, boundary_points, roads)):
        raise ValueError("intersections, boundary_points and roads must be lists")
    if not intersections or not roads:
        raise ValueError("Network must contain intersections and roads")

    for item in intersections:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            raise ValueError("Each intersection must have a non-empty string id")
    intersection_ids = [item["id"] for item in intersections]
    if len(intersection_ids) != len(set(intersection_ids)):
        raise ValueError("Duplicate intersection IDs")

    for item in boundary_points:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("id"), str)
            or not item["id"]
            or item.get("side") not in _VALID_SIDES
        ):
            raise ValueError("Each boundary point must have an id and a valid side")
    boundary_ids = [item["id"] for item in boundary_points]
    if len(boundary_ids) != len(set(boundary_ids)):
        raise ValueError("Duplicate boundary point IDs")

    all_point_ids = set(intersection_ids) | set(boundary_ids)
    if len(all_point_ids) != len(intersection_ids) + len(boundary_ids):
        raise ValueError("Intersection and boundary point IDs must be unique")

    road_ids = set()
    for road in roads:
        if not isinstance(road, dict):
            raise ValueError("Each road must be an object")
        required_road = {
            "id", "from", "to", "type", "length_m", "speed_limit_kmh",
            "capacity_vehicles", "status", "turn_probabilities",
        }
        if not required_road.issubset(road):
            raise ValueError("Road is missing one or more required fields")
        if not isinstance(road["id"], str) or not road["id"]:
            raise ValueError("Road ID must be a non-empty string")
        if road["id"] in road_ids:
            raise ValueError(f"Duplicate road ID: {road['id']}")
        road_ids.add(road["id"])

        if not isinstance(road["from"], str) or not isinstance(road["to"], str):
            raise ValueError(f"Road {road['id']} endpoints must be point IDs")
        if road["from"] not in all_point_ids or road["to"] not in all_point_ids:
            raise ValueError(f"Road {road['id']} references an unknown point")
        if road["from"] == road["to"]:
            raise ValueError(f"Road {road['id']} cannot connect a point to itself")
        if not isinstance(road["type"], str) or road["type"] not in _VALID_ROAD_TYPES:
            raise ValueError(f"Road {road['id']} has an invalid type")
        from_boundary = road["from"] in boundary_ids
        to_boundary = road["to"] in boundary_ids
        if road["type"] == "internal" and (from_boundary or to_boundary):
            raise ValueError(f"Internal road {road['id']} must connect intersections")
        if road["type"] == "boundary" and from_boundary == to_boundary:
            raise ValueError(f"Boundary road {road['id']} must connect one boundary point and one intersection")

        length = road["length_m"]
        if not _is_number(length) or not 200 <= length <= 400:
            raise ValueError(f"Road {road['id']} length must be between 200 and 400 m")
        speed = road["speed_limit_kmh"]
        if not _is_number(speed) or not 40 <= speed <= 60:
            raise ValueError(f"Road {road['id']} speed limit must be between 40 and 60 km/h")
        capacity = road["capacity_vehicles"]
        if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity <= 0:
            raise ValueError(f"Road {road['id']} capacity_vehicles must be a positive integer")
        if not isinstance(road["status"], str) or road["status"] not in _VALID_ROAD_STATUSES:
            raise ValueError(f"Road {road['id']} status must be open, slow or closed")

        probabilities = road["turn_probabilities"]
        if not isinstance(probabilities, dict) or set(probabilities) != {"straight", "left", "right"}:
            raise ValueError(f"Road {road['id']} must define straight, left and right probabilities")
        if any(not _is_number(value) or not 0 <= value <= 1 for value in probabilities.values()):
            raise ValueError(f"Road {road['id']} has an invalid turn probability")
        if not math.isclose(sum(probabilities.values()), 1.0, abs_tol=1e-9):
            raise ValueError(f"Road {road['id']} turn probabilities must sum to 1")

    return data
