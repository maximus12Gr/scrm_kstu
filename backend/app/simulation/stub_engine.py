"""Упрощённая заглушка модуля симуляции.

Нужна, чтобы серверную часть и интерфейс можно было разрабатывать и
проверять до готовности модуля симуляции. Заглушка реализует тот же
интерфейс (SimulationEngine) и тот же формат состояния. Модель движения
здесь намеренно примитивная: фиксированный цикл светофоров и простое
следование за впереди идущим автомобилем.
"""

import random
from dataclasses import dataclass

GAP_M = 7.0  # длина автомобиля + минимальный зазор
ACCEL = 2.0  # м/с²
COMFORT_DECEL = 4.5  # м/с²

RIGHT = {"N": "E", "E": "S", "S": "W", "W": "N"}
LEFT = {v: k for k, v in RIGHT.items()}


@dataclass
class _Road:
    id: str
    frm: str
    to: str
    length: float
    vmax: float  # м/с
    kind: str
    status: str
    heading: str
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass
class _Vehicle:
    id: int
    road: str
    pos: float = 0.0
    v: float = 0.0
    entered_at: float = 0.0
    stops: int = 0
    stopped: bool = False


def _heading(x0: float, y0: float, x1: float, y1: float) -> str:
    dx, dy = x1 - x0, y1 - y0
    if abs(dx) >= abs(dy):
        return "E" if dx > 0 else "W"
    return "S" if dy > 0 else "N"


class StubEngine:
    def __init__(self, network: dict, scenario: str, seed: int, mode: str = "fixed"):
        if scenario not in network["scenarios"]:
            raise ValueError(f"Неизвестный сценарий {scenario}")
        self.mode = mode
        self.seed = seed
        self.rng = random.Random(seed)
        self.time = 0.0
        self.sc = network["scenarios"][scenario]
        self.duration = float(self.sc.get("duration_s", 3600))
        self.turns = network["turn_probabilities"]
        sig = network["signal_defaults"]
        self.green, self.yellow, self.all_red = sig["green_s"], sig["yellow_s"], sig["all_red_s"]
        self.cycle = 2 * (self.green + self.yellow + self.all_red)

        nodes = {n["id"]: n for n in network["nodes"]}
        self.intersections = [n["id"] for n in network["nodes"] if n["type"] == "intersection"]
        self.roads: dict[str, _Road] = {}
        for r in network["roads"]:
            a, b = nodes[r["from"]], nodes[r["to"]]
            self.roads[r["id"]] = _Road(
                id=r["id"], frm=r["from"], to=r["to"], length=float(r["length_m"]),
                vmax=r["speed_limit_kmh"] / 3.6, kind=r.get("kind", "internal"),
                status=r.get("status", "open"), heading=_heading(a["x"], a["y"], b["x"], b["y"]),
                x0=a["x"], y0=a["y"], x1=b["x"], y1=b["y"],
            )
        # исходящие дороги перекрёстка по направлению движения
        self.out: dict[str, dict[str, str]] = {i: {} for i in self.intersections}
        for r in self.roads.values():
            if r.frm in self.out:
                self.out[r.frm][r.heading] = r.id
        self.entries = {r.frm: r.id for r in self.roads.values() if r.kind == "entry"}
        self.rates = self.sc.get("entry_rates_veh_h", {})

        self.on_road: dict[str, list[_Vehicle]] = {rid: [] for rid in self.roads}  # отсортированы: впереди — первый
        self._next_id = 1
        self.completed = 0
        self.total_travel_s = 0.0
        self.total_stops = 0

    # ---------- светофоры ----------
    def signal(self, intersection: str) -> dict:
        t = self.time % self.cycle
        half = self.green + self.yellow + self.all_red
        phase = "NS" if t < half else "EW"
        tp = t if t < half else t - half
        if tp < self.green:
            light = "green"
        elif tp < self.green + self.yellow:
            light = "yellow"
        else:
            light = "red"
        other = "red"
        ns, ew = (light, other) if phase == "NS" else (other, light)
        return {"phase": phase, "ns": ns, "ew": ew, "mode": self.mode}

    def _light_for(self, intersection: str, heading: str) -> str:
        s = self.signal(intersection)
        return s["ns"] if heading in ("N", "S") else s["ew"]

    # ---------- движение ----------
    def _choose_next(self, road: _Road) -> str:
        options = self.out[road.to]
        u = self.rng.random()
        p = self.turns
        if u < p["straight"]:
            h = road.heading
        elif u < p["straight"] + p["right"]:
            h = RIGHT[road.heading]
        else:
            h = LEFT[road.heading]
        return options.get(h) or options[road.heading]

    def _has_space(self, road_id: str) -> bool:
        q = self.on_road[road_id]
        return self.roads[road_id].status != "closed" and (not q or q[-1].pos > GAP_M)

    def _spawn(self, dt: float) -> None:
        for gate, road_id in self.entries.items():
            rate = self.rates.get(gate, 0)
            if rate and self.rng.random() < rate / 3600.0 * dt and self._has_space(road_id):
                veh = _Vehicle(id=self._next_id, road=road_id, entered_at=self.time, v=self.roads[road_id].vmax * 0.5)
                self._next_id += 1
                self.on_road[road_id].append(veh)

    def step(self, dt: float) -> None:
        self._spawn(dt)
        moves: list[tuple[_Vehicle, str, float]] = []
        for road_id, queue in self.on_road.items():
            road = self.roads[road_id]
            vmax = road.vmax * (0.5 if road.status == "slow" else 1.0)
            leader_pos = None
            for veh in list(queue):
                v_new = min(vmax, veh.v + ACCEL * dt)
                travel = v_new * dt
                if leader_pos is None:
                    dist = road.length - veh.pos
                    if road.kind == "exit":
                        limit = None
                    else:
                        light = self._light_for(road.to, road.heading)
                        can_go = light == "green" or (light == "yellow" and dist < veh.v**2 / (2 * COMFORT_DECEL))
                        nxt = getattr(veh, "_next", None) or self._choose_next(road)
                        veh._next = nxt  # type: ignore[attr-defined]
                        limit = None if (can_go and self._has_space(nxt)) else road.length - 0.5
                else:
                    limit = leader_pos - GAP_M
                new_pos = veh.pos + travel if limit is None else min(veh.pos + travel, max(veh.pos, limit))
                veh.v = (new_pos - veh.pos) / dt
                if veh.v < 0.1 and not veh.stopped:
                    veh.stopped = True
                    veh.stops += 1
                elif veh.v >= 0.1:
                    veh.stopped = False
                veh.pos = new_pos
                if veh.pos >= road.length:
                    moves.append((veh, road_id, veh.pos - road.length))
                    leader_pos = None if veh is queue[0] else leader_pos
                else:
                    leader_pos = veh.pos

        for veh, road_id, overflow in moves:
            self.on_road[road_id].remove(veh)
            road = self.roads[road_id]
            if road.kind == "exit":
                self.completed += 1
                self.total_travel_s += self.time + dt - veh.entered_at
                self.total_stops += veh.stops
                continue
            nxt = veh._next  # type: ignore[attr-defined]
            del veh._next  # type: ignore[attr-defined]
            veh.road, veh.pos = nxt, min(overflow, GAP_M)
            self.on_road[nxt].append(veh)
            self.on_road[nxt].sort(key=lambda v: -v.pos)

        self.time = round(self.time + dt, 6)

    @property
    def finished(self) -> bool:
        return self.time >= self.duration

    # ---------- вывод ----------
    def _vehicles(self) -> list[_Vehicle]:
        return [v for q in self.on_road.values() for v in q]

    def get_state(self) -> dict:
        vehicles = []
        for road_id, queue in self.on_road.items():
            r = self.roads[road_id]
            for v in queue:
                k = min(v.pos / r.length, 1.0)
                vehicles.append({
                    "id": v.id, "road": road_id, "pos_m": round(v.pos, 2),
                    "speed_kmh": round(v.v * 3.6, 1),
                    "x": round(r.x0 + (r.x1 - r.x0) * k, 1), "y": round(r.y0 + (r.y1 - r.y0) * k, 1),
                })
        roads = {
            rid: {"vehicles": len(q), "stopped": sum(1 for v in q if v.stopped), "status": self.roads[rid].status}
            for rid, q in self.on_road.items()
        }
        all_v = self._vehicles()
        return {
            "time_s": round(self.time, 2),
            "signals": {i: self.signal(i) for i in self.intersections},
            "vehicles": vehicles,
            "roads": roads,
            "stats": {
                "vehicles_in_network": len(all_v),
                "stopped": sum(1 for v in all_v if v.stopped),
                "avg_speed_kmh": round(sum(v.v for v in all_v) / len(all_v) * 3.6, 1) if all_v else 0.0,
                "completed_trips": self.completed,
            },
        }

    def summary(self) -> dict:
        hours = max(self.time, 1e-9) / 3600
        return {
            "model_time_s": round(self.time, 1),
            "completed_trips": self.completed,
            "throughput_veh_h": round(self.completed / hours, 1),
            "avg_travel_time_s": round(self.total_travel_s / self.completed, 1) if self.completed else None,
            "avg_stops_per_vehicle": round(self.total_stops / self.completed, 2) if self.completed else None,
            "vehicles_left_in_network": len(self._vehicles()),
        }
