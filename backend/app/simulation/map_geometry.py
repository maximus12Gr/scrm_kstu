"""Road scales and junction geometry shared by the motion and wave models."""

import math

# Match the network projection in simulation-client.js and stop lines in app.js.
MAP_WIDTH, MAP_HEIGHT = 960, 880
MAP_STOP_LINE, MAP_LANE_WIDTH, MAP_PRIORITY_OFFSET, MAP_YIELD_SPACE = 60, 12, 3, 2
MAP_VEHICLE_LENGTH, MAP_VEHICLE_GAP = 10, 2


def road_scales(network: dict) -> dict[str, float]:
    nodes = {node["id"]: node for node in network["nodes"]}
    intersections = [node for node in nodes.values() if node["type"] == "intersection"]
    span_x = max(node["x"] for node in intersections) - min(node["x"] for node in intersections)
    span_y = max(node["y"] for node in intersections) - min(node["y"] for node in intersections)
    scales = {}
    for road in network["roads"]:
        a, b = nodes[road["from"]], nodes[road["to"]]
        drawn = math.hypot((b["x"] - a["x"]) * MAP_WIDTH / (span_x or 1),
                           (b["y"] - a["y"]) * MAP_HEIGHT / (span_y or 1))
        stop_lines = (a["type"] == "intersection") + (b["type"] == "intersection")
        scales[road["id"]] = max(1, drawn - MAP_STOP_LINE * stop_lines) / road["length_m"]
    return scales


def straight_length(before: float, after: float) -> float:
    return 4 * MAP_STOP_LINE / (before + after)
