"""Расчёт простых маршрутов по текущему состоянию направленных дорог."""
import heapq


def calculate_routes(network, state, origin, destination, limit=3):
    nodes = {n["id"] for n in network["nodes"] if n["type"] == "intersection"}
    if origin not in nodes or destination not in nodes or origin == destination:
        raise ValueError("Выберите два разных перекрёстка на карте.")
    live = (state or {}).get("roads", {})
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
        # Estimate, not a promise: free-flow time plus 2 s per queued vehicle.
        travel = length / (speed / 3.6) + queue * 2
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
