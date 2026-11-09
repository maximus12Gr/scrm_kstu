"""Available straight corridors and their deterministic signal offsets."""

import math


def resolve_green_wave(network: dict, corridor: list[str] | None = None) -> dict:
    defaults = network.get("green_wave", {})
    selected = list(corridor if corridor is not None else defaults.get("intersections", ["I1", "I2", "I3"]))
    nodes = {node["id"]: node for node in network["nodes"] if node["type"] == "intersection"}
    roads = {(road["from"], road["to"]): road for road in network["roads"]}
    if len(selected) < 2 or len(set(selected)) != len(selected) or any(node not in nodes for node in selected):
        raise ValueError("Выберите не менее двух разных перекрёстков главной улицы.")
    direction = None
    offsets = [0.0]
    for start, end in zip(selected, selected[1:]):
        a, b = nodes[start], nodes[end]
        dx, dy = b["x"] - a["x"], b["y"] - a["y"]
        if (dx == 0) == (dy == 0) or (start, end) not in roads:
            raise ValueError("Главная улица должна состоять из соединённых перекрёстков на одной прямой.")
        heading = ("E" if dx > 0 else "W") if dx else ("S" if dy > 0 else "N")
        if direction is not None and direction != heading:
            raise ValueError("Выберите последовательные перекрёстки в одном направлении.")
        direction = heading
        road = roads[start, end]
        travel = (defaults.get("travel_time_s", 22.5) if corridor is None
                  else road["length_m"] / (road["speed_limit_kmh"] / 3.6))
        if not isinstance(travel, (int, float)) or not math.isfinite(travel) or travel <= 0:
            raise ValueError("Некорректное время проезда между светофорами.")
        offsets.append(round(offsets[-1] + travel, 6))
    return {"intersections": selected, "direction": direction,
            "axis": "NS" if direction in ("N", "S") else "EW", "offsets_s": offsets}


def available_corridors(network: dict) -> list[dict]:
    nodes = [node for node in network["nodes"] if node["type"] == "intersection"]
    corridors = []
    names = {"N": "↑ на север", "E": "→ на восток", "S": "↓ на юг", "W": "← на запад"}
    for constant, changing in (("y", "x"), ("x", "y")):
        for coordinate in sorted({node[constant] for node in nodes}):
            line = sorted((node for node in nodes if node[constant] == coordinate), key=lambda node: node[changing])
            if len(line) < 2:
                continue
            for path in (line, list(reversed(line))):
                try:
                    wave = resolve_green_wave(network, [node["id"] for node in path])
                except ValueError:
                    continue
                corridors.append({**wave, "code": "-".join(wave["intersections"]),
                                  "name": "–".join(wave["intersections"]) + " · " + names[wave["direction"]]})
    return corridors
