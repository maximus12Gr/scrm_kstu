"""Расчёт простых маршрутов по текущему состоянию направленных дорог."""
import heapq


def calculate_routes(network, state, origin, destination, limit=3):
    nodes = {n["id"] for n in network["nodes"] if n["type"] == "intersection"}
    if origin not in nodes or destination not in nodes or origin == destination:
        raise ValueError("Выберите два разных перекрёстка на карте.")
    live = (state or {}).get("roads", {})
    signals = (state or {}).get("signals", {})
    coordinates = {node["id"]: (node["x"], node["y"]) for node in network["nodes"]}
    outgoing = {node: [] for node in nodes}
    for road in network["roads"]:
        if road["from"] not in nodes or road["to"] not in nodes:
            continue
        snapshot = live.get(road["id"], {})
        status = snapshot.get("status", road.get("status", "open"))
        if status == "closed":
            continue
        length = road["length_m"]
        speed = road["speed_limit_kmh"] * (0.5 if status == "slow" else 1)
        queue = snapshot.get("stopped", 0)
        measured = snapshot.get("avg_speed_kmh", 0)
        if measured > 0:
            speed = min(speed, max(5, measured))
        # An estimate based on the current snapshot. Only the remaining
        # conflicting phase is known, so future cycles are not extrapolated.
        signal = signals.get(road["to"], {})
        a, b = coordinates[road["from"]], coordinates[road["to"]]
        axis = "ew" if abs(b[0] - a[0]) >= abs(b[1] - a[1]) else "ns"
        red = signal.get(axis) == "red"
        delay = signal.get("remaining_s", 0) if red else 0
        travel = length / (speed / 3.6) + queue * 2 + delay
        outgoing[road["from"]].append((road["to"], road["id"], length, travel))
    for edges in outgoing.values():
        edges.sort()
    candidates = [(0.0, (origin,), (), 0.0)]
    results = []
    while candidates and len(results) < limit:
        cost, path, roads, distance = heapq.heappop(candidates)
        node = path[-1]
        if node == destination:
            results.append({"nodes": list(path), "roads": list(roads),
                            "distance_m": round(distance, 1), "estimated_s": round(cost, 1)})
            continue
        for target, road_id, length, travel in outgoing[node]:
            if target not in path:
                heapq.heappush(candidates, (cost + travel, path + (target,), roads + (road_id,), distance + length))
    return results
