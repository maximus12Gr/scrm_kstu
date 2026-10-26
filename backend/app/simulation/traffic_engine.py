"""Deterministic single-lane traffic model for the first project milestone.

Cars accelerate up to road limits and reserve room before entering the next
road. Wall-clock speed belongs to the manager, outside this model.
"""

import math
import random
from collections import deque
from dataclasses import dataclass, field

GAP_M = 7.0  # Car length plus the minimum following distance.
ACCEL = 2.0  # m/s²
COMFORT_DECEL = 4.5  # m/s²
STOP_LINE_M = 0.5
MAX_STEP_S = 0.1

RIGHT = {"N": "E", "E": "S", "S": "W", "W": "N"}
LEFT = {value: key for key, value in RIGHT.items()}


@dataclass
class _Road:
    id: str
    frm: str
    to: str
    length: float
    vmax: float
    capacity: int
    kind: str
    status: str
    heading: str
    x0: float
    y0: float
    x1: float
    y1: float
    turns: dict = field(default_factory=dict)


@dataclass
class _Vehicle:
    id: int
    road: str
    pos: float = 0.0
    v: float = 0.0
    entered_at: float = 0.0
    stops: int = 0
    stopped: bool = False
    next_road: str | None = None


def _heading(x0: float, y0: float, x1: float, y1: float) -> str:
    dx, dy = x1 - x0, y1 - y0
    if abs(dx) >= abs(dy):
        return "E" if dx > 0 else "W"
    return "S" if dy > 0 else "N"


class TrafficEngine:
    def __init__(self, network: dict, scenario: str, seed: int, mode: str = "fixed"):
        if mode != "fixed":
            raise ValueError("На этапе 20 % доступен только фиксированный режим")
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
        self.green = float(sig["green_s"])
        self.yellow = float(sig["yellow_s"])
        self.all_red = float(sig["all_red_s"])
        self.cycle = 2 * (self.green + self.yellow + self.all_red)

        nodes = {node["id"]: node for node in network["nodes"]}
        self.intersections = [node["id"] for node in network["nodes"] if node["type"] == "intersection"]
        self.roads: dict[str, _Road] = {}
        for data in network["roads"]:
            a, b = nodes[data["from"]], nodes[data["to"]]
            self.roads[data["id"]] = _Road(
                id=data["id"], frm=data["from"], to=data["to"],
                length=float(data["length_m"]), vmax=float(data["speed_limit_kmh"]) / 3.6,
                capacity=int(data.get("capacity_veh", data["length_m"] // GAP_M)),
                kind=data.get("kind", "internal"), status=data.get("status", "open"),
                heading=_heading(a["x"], a["y"], b["x"], b["y"]),
                x0=a["x"], y0=a["y"], x1=b["x"], y1=b["y"],
                turns=data.get("turn_probabilities", self.turns),
            )
        self.out: dict[str, dict[str, str]] = {node: {} for node in self.intersections}
        for road in self.roads.values():
            if road.frm in self.out:
                self.out[road.frm][road.heading] = road.id
        self.entries = {road.frm: road.id for road in self.roads.values() if road.kind == "entry"}
        self.rates = self.sc.get("entry_rates_veh_h", {})
        self._base_status = {road.id: road.status for road in self.roads.values()}
        self._events = self.sc.get("events", [])
        self._event_boundaries = sorted({
            float(event["at_s"]) + offset
            for event in self._events for offset in (0.0, float(event["duration_s"]))
        })
        self._arrival_rng = {gate: random.Random(f"{seed}:arrivals:{gate}") for gate in self.entries}
        self._arrivals = {gate: deque() for gate in self.entries}
        self._next_arrival = {
            gate: self._arrival_rng[gate].expovariate(self.rates[gate] / 3600.0)
            if self.rates.get(gate, 0) > 0 else math.inf
            for gate in self.entries
        }
        self.on_road: dict[str, list[_Vehicle]] = {road_id: [] for road_id in self.roads}
        self._next_id = 1
        self.completed = 0
        self.total_arrivals = 0
        self.total_travel_s = 0.0
        self.total_stops = 0
        self._apply_events()

    def signal(self, intersection: str) -> dict:
        t = self.time % self.cycle
        half = self.green + self.yellow + self.all_red
        phase = "NS" if t < half else "EW"
        tp = t if t < half else t - half
        light = "green" if tp < self.green else "yellow" if tp < self.green + self.yellow else "red"
        ns, ew = (light, "red") if phase == "NS" else ("red", light)
        return {"phase": phase, "ns": ns, "ew": ew, "mode": self.mode}

    def _light_for(self, intersection: str, heading: str) -> str:
        signal = self.signal(intersection)
        return signal["ns"] if heading in ("N", "S") else signal["ew"]

    def _apply_events(self) -> None:
        for road_id, status in self._base_status.items():
            self.roads[road_id].status = status
        for event in self._events:
            start = float(event["at_s"])
            if start <= self.time < start + float(event["duration_s"]):
                self.roads[event["road"]].status = event["status"]

    def _choose_next(self, road: _Road) -> str | None:
        options = self.out.get(road.to, {})
        choices = []
        for turn, heading in (("straight", road.heading), ("right", RIGHT[road.heading]), ("left", LEFT[road.heading])):
            road_id = options.get(heading)
            weight = float(road.turns.get(turn, 0))
            if road_id is not None and self.roads[road_id].status != "closed" and weight > 0:
                choices.append((road_id, weight))
        if not choices:
            return None
        value = self.rng.random() * sum(weight for _, weight in choices)
        for road_id, weight in choices:
            value -= weight
            if value < 0:
                return road_id
        return choices[-1][0]

    def _has_space(self, road_id: str, position: float = 0.0) -> bool:
        road = self.roads[road_id]
        queue = self.on_road[road_id]
        return (
            road.status != "closed" and len(queue) < road.capacity
            and (not queue or min(vehicle.pos for vehicle in queue) - position >= GAP_M - 1e-9)
        )

    def _spawn(self) -> None:
        for gate, road_id in self.entries.items():
            rate = float(self.rates.get(gate, 0)) / 3600.0
            if rate <= 0:
                continue
            while self._next_arrival[gate] <= self.time + 1e-9:
                self._arrivals[gate].append(self._next_arrival[gate])
                self.total_arrivals += 1
                self._next_arrival[gate] += self._arrival_rng[gate].expovariate(rate)
            if self._arrivals[gate] and self._has_space(road_id):
                vehicle = _Vehicle(
                    id=self._next_id, road=road_id, entered_at=self._arrivals[gate].popleft(),
                )
                self._next_id += 1
                self.on_road[road_id].append(vehicle)

    def _advance(self, dt: float) -> None:
        self._apply_events()
        self._spawn()
        # Incoming cars reserve capacity immediately. Only cars present in the
        # snapshot may move, so a transfer never moves a car twice in one tick.
        initial = {road_id: sorted(queue, key=lambda vehicle: (-vehicle.pos, vehicle.id))
                   for road_id, queue in self.on_road.items()}
        for road_id, queue in initial.items():
            road = self.roads[road_id]
            vmax = road.vmax * (0.5 if road.status == "slow" else 1.0)
            leader_pos = None
            for vehicle in queue:
                limit = leader_pos - GAP_M if leader_pos is not None else None
                next_road = None
                can_cross = road.kind == "exit"
                if road.kind != "exit":
                    if vehicle.next_road is None or self.roads[vehicle.next_road].status == "closed":
                        vehicle.next_road = self._choose_next(road)
                    next_road = vehicle.next_road
                    can_cross = (
                        self._light_for(road.to, road.heading) == "green"
                        and next_road is not None and self._has_space(next_road)
                    )
                    if not can_cross:
                        stop_line = road.length - STOP_LINE_M
                        limit = stop_line if limit is None else min(limit, stop_line)

                speed = min(vmax, vehicle.v + ACCEL * dt)
                if limit is not None:
                    speed = min(speed, math.sqrt(2 * COMFORT_DECEL * max(0.0, limit - vehicle.pos)))
                position = vehicle.pos + speed * dt
                if limit is not None:
                    position = min(position, max(vehicle.pos, limit))

                if position >= road.length and road.kind != "exit":
                    overflow = position - road.length
                    if not can_cross or not self._has_space(next_road, overflow):
                        position = min(position, max(vehicle.pos, road.length - STOP_LINE_M))
                        speed = 0.0

                speed = min(speed, max(0.0, (position - vehicle.pos) / dt))
                vehicle.pos = position
                vehicle.v = speed
                if speed < 0.1 and not vehicle.stopped:
                    vehicle.stopped = True
                    vehicle.stops += 1
                elif speed >= 0.1:
                    vehicle.stopped = False

                leader_pos = vehicle.pos
                if vehicle.pos >= road.length:
                    self.on_road[road_id].remove(vehicle)
                    if road.kind == "exit":
                        self.completed += 1
                        self.total_travel_s += self.time + dt - vehicle.entered_at
                        self.total_stops += vehicle.stops
                    else:
                        vehicle.road = next_road
                        vehicle.pos -= road.length
                        vehicle.next_road = None
                        destination = self.roads[next_road]
                        vehicle.v = min(vehicle.v, destination.vmax * (0.5 if destination.status == "slow" else 1.0))
                        self.on_road[next_road].append(vehicle)

        for queue in self.on_road.values():
            queue.sort(key=lambda vehicle: (-vehicle.pos, vehicle.id))
        self.time = round(self.time + dt, 9)
        self._apply_events()

    def step(self, dt: float) -> None:
        if not isinstance(dt, (int, float)) or isinstance(dt, bool) or not math.isfinite(dt) or dt <= 0:
            raise ValueError("Шаг моделирования должен быть положительным конечным числом")
        target = round(min(self.duration, self.time + dt), 9)
        while self.time < target - 1e-9:
            # Split at signal and event boundaries to preserve clearance times.
            phase_times = (self.green, self.green + self.yellow,
                           self.green + self.yellow + self.all_red,
                           self.cycle - self.yellow - self.all_red,
                           self.cycle - self.all_red, self.cycle)
            cycle_start = self.time - self.time % self.cycle
            boundaries = [cycle_start + point for point in phase_times if cycle_start + point > self.time + 1e-9]
            boundaries += [point for point in self._event_boundaries if point > self.time + 1e-9]
            delta = min(MAX_STEP_S, target - self.time, min(boundaries, default=target) - self.time)
            self._advance(delta)

    @property
    def finished(self) -> bool:
        return self.time >= self.duration - 1e-9

    def _vehicles(self) -> list[_Vehicle]:
        return [vehicle for queue in self.on_road.values() for vehicle in queue]

    def get_state(self) -> dict:
        vehicles = []
        for road_id, queue in self.on_road.items():
            road = self.roads[road_id]
            for vehicle in queue:
                progress = min(vehicle.pos / road.length, 1.0)
                vehicles.append({
                    "id": vehicle.id, "road": road_id, "pos_m": round(vehicle.pos, 2),
                    "speed_kmh": round(vehicle.v * 3.6, 1),
                    "x": round(road.x0 + (road.x1 - road.x0) * progress, 1),
                    "y": round(road.y0 + (road.y1 - road.y0) * progress, 1),
                })
        roads = {
            road_id: {
                "vehicles": len(queue), "stopped": sum(vehicle.stopped for vehicle in queue),
                "status": self.roads[road_id].status,
                "avg_speed_kmh": round(sum(vehicle.v for vehicle in queue) / len(queue) * 3.6, 1) if queue else 0.0,
            }
            for road_id, queue in self.on_road.items()
        }
        all_vehicles = self._vehicles()
        return {
            "time_s": round(self.time, 2),
            "signals": {intersection: self.signal(intersection) for intersection in self.intersections},
            "vehicles": vehicles,
            "roads": roads,
            "stats": {
                "vehicles_in_network": len(all_vehicles),
                "stopped": sum(vehicle.stopped for vehicle in all_vehicles),
                "avg_speed_kmh": round(sum(vehicle.v for vehicle in all_vehicles) / len(all_vehicles) * 3.6, 1) if all_vehicles else 0.0,
                "completed_trips": self.completed,
                "waiting_to_enter": sum(len(queue) for queue in self._arrivals.values()),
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
            "waiting_to_enter": sum(len(queue) for queue in self._arrivals.values()),
            "arrived_vehicles": self.total_arrivals,
        }
