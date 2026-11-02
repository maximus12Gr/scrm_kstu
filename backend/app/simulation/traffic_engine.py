"""Deterministic single-lane traffic model for the first project milestone.

Cars accelerate up to road limits and reserve room before entering the next
road. Each junction conservatively admits one car for a two-second passage;
turns and pedestrian crossings yield to movements already in progress.
Wall-clock speed belongs to the manager, outside this model.
"""

import heapq
import math
import random
from collections import deque
from dataclasses import dataclass, field

from app.simulation.pedestrians import PedestrianModel

GAP_M = 7.0  # Car length plus the minimum following distance.
ACCEL = 2.0  # m/s²
COMFORT_DECEL = 4.5  # m/s²
STOP_LINE_M = 0.5
MAX_STEP_S = 0.1
JUNCTION_TRANSIT_S = 2.0  # One car reserves a junction while clearing it.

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
    stopped_since: float | None = None
    wait_s: float = 0.0
    next_road: str | None = None


@dataclass
class _SignalClock:
    phase: int = 0
    elapsed: float = 0.0
    green_s: float = 41.0
    ns_green_s: float = 41.0
    ew_green_s: float = 41.0


@dataclass
class _Transit:
    vehicle: _Vehicle
    intersection: str
    from_road: str
    to_road: str
    started_at: float
    duration: float = JUNCTION_TRANSIT_S

    def progress(self, time: float) -> float:
        return min(1.0, max(0.0, (time - self.started_at) / self.duration))


def _heading(x0: float, y0: float, x1: float, y1: float) -> str:
    dx, dy = x1 - x0, y1 - y0
    if abs(dx) >= abs(dy):
        return "E" if dx > 0 else "W"
    return "S" if dy > 0 else "N"


class TrafficEngine:
    def __init__(self, network: dict, scenario: str, seed: int, mode: str = "fixed"):
        if mode not in ("fixed", "adaptive", "coordinated"):
            raise ValueError("Доступные режимы светофора: fixed, adaptive, coordinated")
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
        self.min_green_s = float(sig.get("min_green_s", 15))
        self.max_green_s = float(sig.get("max_green_s", 60))
        if not 0 < self.min_green_s <= self.max_green_s:
            raise ValueError("Некорректные пределы длительности зелёного сигнала")

        nodes = {node["id"]: node for node in network["nodes"]}
        self.intersections = [node["id"] for node in network["nodes"] if node["type"] == "intersection"]
        self._signal_clocks = {
            intersection: _SignalClock(
                green_s=self.green, ns_green_s=self.green, ew_green_s=self.green
            ) for intersection in self.intersections
        }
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
        if mode == "coordinated":
            self._initialize_coordinated_offsets(nodes)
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
        self.transits: dict[str, _Transit] = {}
        self._next_id = 1
        self.completed = 0
        self.total_arrivals = 0
        self.total_travel_s = 0.0
        self.total_stops = 0
        self.pedestrians = PedestrianModel(self.intersections, seed, network.get("pedestrian_defaults"))
        self._apply_events()
        if mode == "adaptive":
            for intersection, clock in self._signal_clocks.items():
                clock.green_s = self._green_duration(intersection, "NS")
                clock.ns_green_s = clock.green_s

    def _initialize_coordinated_offsets(self, nodes: dict) -> None:
        adjacency = {intersection: [] for intersection in self.intersections}
        for road in self.roads.values():
            if road.frm in adjacency and road.to in adjacency and road.vmax > 0:
                travel_s = road.length / road.vmax
                adjacency[road.frm].append((road.to, travel_s))
                adjacency[road.to].append((road.frm, travel_s))

        anchor = min(self.intersections, key=lambda node: (nodes[node]["y"], nodes[node]["x"], node))
        distances = {intersection: math.inf for intersection in self.intersections}
        distances[anchor] = 0.0
        pending = [(0.0, anchor)]
        while pending:
            distance, intersection = heapq.heappop(pending)
            if distance != distances[intersection]:
                continue
            for neighbor, travel_s in adjacency[intersection]:
                candidate = distance + travel_s
                if candidate < distances[neighbor]:
                    distances[neighbor] = candidate
                    heapq.heappush(pending, (candidate, neighbor))

        phase_lengths = (self.green, self.yellow, self.all_red,
                         self.green, self.yellow, self.all_red)
        for intersection, distance in distances.items():
            if not math.isfinite(distance):
                continue
            elapsed = (-distance) % self.cycle
            clock = self._signal_clocks[intersection]
            for phase, duration in enumerate(phase_lengths):
                if elapsed < duration:
                    clock.phase = phase
                    clock.elapsed = elapsed
                    break
                elapsed -= duration

    def signal(self, intersection: str) -> dict:
        clock = self._signal_clocks[intersection]
        phase = clock.phase
        if phase in (0, 3):
            light, duration = "green", clock.green_s
        elif phase in (1, 4):
            light, duration = "yellow", self.yellow
        else:
            light, duration = "red", self.all_red
        if phase in (0, 1, 2):
            ns, ew = light, "red"
            direction = "NS"
        elif phase in (3, 4, 5):
            ns, ew = "red", light
            direction = "EW"
        return {
            "phase": direction if light != "red" else "ALL_RED",
            "ns": ns, "ew": ew, "mode": self.mode,
            "remaining_s": round(max(0.0, duration - clock.elapsed), 6),
            "green_s": round(clock.green_s, 1),
            "ns_green_s": round(clock.ns_green_s, 1),
            "ew_green_s": round(clock.ew_green_s, 1),
            "lights": {"NS": ns, "EW": ew},
        }

    def signal_signature(self) -> tuple[tuple[str, str, str], ...]:
        return tuple(
            (intersection, state["ns"], state["ew"])
            for intersection in self.intersections
            for state in (self.signal(intersection),)
        )

    def _phase_duration(self, clock: _SignalClock) -> float:
        if clock.phase in (0, 3):
            return clock.green_s
        return self.yellow if clock.phase in (1, 4) else self.all_red

    def _direction_metrics(self, intersection: str, axis: str) -> tuple[int, float, float]:
        approaches = [
            road for road in self.roads.values()
            if road.to == intersection and road.heading in (("N", "S") if axis == "NS" else ("E", "W"))
        ]
        stopped = [vehicle for road in approaches for vehicle in self.on_road[road.id] if vehicle.stopped]
        total_wait = sum(
            self.time - vehicle.stopped_since if vehicle.stopped_since is not None else vehicle.wait_s
            for vehicle in stopped
        )
        demand = len(stopped) + total_wait / 30.0
        return len(stopped), total_wait, demand

    def _downstream_occupancy(self, intersection: str, axis: str) -> float:
        downstream = [
            road for road in self.roads.values()
            if road.frm == intersection and road.heading in (("N", "S") if axis == "NS" else ("E", "W"))
        ]
        if not downstream:
            return 0.0
        return max(
            (len(self.on_road[road.id]) + sum(t.to_road == road.id for t in self.transits.values()))
            / road.capacity
            for road in downstream if road.capacity > 0
        ) if any(road.capacity > 0 for road in downstream) else 0.0

    def _green_duration(self, intersection: str, axis: str) -> float:
        if self.mode != "adaptive":
            return self.green
        _, _, own_demand = self._direction_metrics(intersection, axis)
        other_axis = "EW" if axis == "NS" else "NS"
        _, _, other_demand = self._direction_metrics(intersection, other_axis)
        total_demand = own_demand + other_demand
        share = own_demand / total_demand if total_demand else 0.5
        duration = self.min_green_s + (self.max_green_s - self.min_green_s) * share
        if self._downstream_occupancy(intersection, axis) > 0.8:
            duration = max(self.min_green_s, duration * 0.5)
        return round(min(self.max_green_s, max(self.min_green_s, duration)), 1)

    def _transition_signal(self, intersection: str, clock: _SignalClock) -> None:
        clock.phase = (clock.phase + 1) % 6
        if clock.phase in (0, 3):
            axis = "NS" if clock.phase == 0 else "EW"
            clock.green_s = self._green_duration(intersection, axis)
            if axis == "NS":
                clock.ns_green_s = clock.green_s
            else:
                clock.ew_green_s = clock.green_s

    def _advance_signal_clocks(self, dt: float) -> None:
        for intersection, clock in self._signal_clocks.items():
            clock.elapsed += dt
            while clock.elapsed >= self._phase_duration(clock) - 1e-9:
                clock.elapsed = max(0.0, clock.elapsed - self._phase_duration(clock))
                self._transition_signal(intersection, clock)

    def set_green_bounds(self, minimum: float, maximum: float) -> None:
        if not 0 < minimum <= maximum:
            raise ValueError("Минимальное время зелёного должно быть положительным и не больше максимального.")
        self.min_green_s, self.max_green_s = minimum, maximum
        if self.mode == "adaptive":
            for intersection, clock in self._signal_clocks.items():
                if clock.phase in (0, 3):
                    axis = "NS" if clock.phase == 0 else "EW"
                    clock.green_s = self._green_duration(intersection, axis)
                    if axis == "NS":
                        clock.ns_green_s = clock.green_s
                    else:
                        clock.ew_green_s = clock.green_s
                    if clock.elapsed >= clock.green_s - 1e-9:
                        clock.elapsed = 0.0
                        self._transition_signal(intersection, clock)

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
        reserved = any(transit.to_road == road_id for transit in self.transits.values())
        return (
            road.status != "closed" and not reserved and len(queue) < road.capacity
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
        blocked_crosswalks = {
            f"{transit.intersection}-{self.roads[transit.to_road].heading}"
            for transit in self.transits.values()
            if self.roads[transit.from_road].heading != self.roads[transit.to_road].heading
        }
        self.pedestrians.begin_step(
            self.time, {node: self.signal(node) for node in self.intersections}, blocked_crosswalks,
        )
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
                        and road.to not in self.transits
                        and next_road is not None and self._has_space(next_road)
                        and not (
                            self.roads[next_road].heading != road.heading
                            and self.pedestrians.blocks_turn(road.to, self.roads[next_road].heading)
                        )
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
                if speed < 0.1:
                    if not vehicle.stopped:
                        vehicle.stops += 1
                        vehicle.stopped_since = self.time
                    vehicle.wait_s += dt
                    vehicle.stopped = True
                else:
                    vehicle.stopped = False
                    vehicle.stopped_since = None

                leader_pos = vehicle.pos
                if vehicle.pos >= road.length:
                    self.on_road[road_id].remove(vehicle)
                    if road.kind == "exit":
                        self.completed += 1
                        self.total_travel_s += self.time + dt - vehicle.entered_at
                        self.total_stops += vehicle.stops
                    else:
                        vehicle.pos = road.length
                        vehicle.next_road = None
                        self.transits[road.to] = _Transit(
                            vehicle, road.to, road_id, next_road, round(self.time + dt, 9),
                        )

        for queue in self.on_road.values():
            queue.sort(key=lambda vehicle: (-vehicle.pos, vehicle.id))
        self.time = round(self.time + dt, 9)
        for intersection, transit in list(self.transits.items()):
            if transit.progress(self.time) >= 1 - 1e-9:
                vehicle, destination = transit.vehicle, self.roads[transit.to_road]
                vehicle.road = transit.to_road
                vehicle.pos = 0.0
                vehicle.v = min(vehicle.v, destination.vmax * (0.5 if destination.status == "slow" else 1.0))
                self.on_road[transit.to_road].append(vehicle)
                self.on_road[transit.to_road].sort(key=lambda car: (-car.pos, car.id))
                del self.transits[intersection]
        self.pedestrians.finish_step(self.time)
        self._apply_events()
        self._advance_signal_clocks(dt)

    def step(self, dt: float) -> None:
        if not isinstance(dt, (int, float)) or isinstance(dt, bool) or not math.isfinite(dt) or dt <= 0:
            raise ValueError("Шаг моделирования должен быть положительным конечным числом")
        target = round(min(self.duration, self.time + dt), 9)
        while self.time < target - 1e-9:
            phase_remaining = min(
                self._phase_duration(clock) - clock.elapsed for clock in self._signal_clocks.values()
            )
            event_remaining = min(
                (point - self.time for point in self._event_boundaries if point > self.time + 1e-9),
                default=target - self.time,
            )
            delta = round(min(MAX_STEP_S, target - self.time, phase_remaining, event_remaining), 9)
            if delta <= 0:
                raise RuntimeError("Сигнальная фаза не может продвинуться")
            self._advance(delta)

    @property
    def finished(self) -> bool:
        return self.time >= self.duration - 1e-9

    def _vehicles(self) -> list[_Vehicle]:
        return ([vehicle for queue in self.on_road.values() for vehicle in queue]
                + [transit.vehicle for transit in self.transits.values()])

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
        for transit in self.transits.values():
            vehicle, road = transit.vehicle, self.roads[transit.from_road]
            vehicles.append({
                "id": vehicle.id, "road": transit.from_road, "pos_m": road.length,
                "speed_kmh": round(vehicle.v * 3.6, 1), "x": road.x1, "y": road.y1,
                "junction": {
                    "intersection": transit.intersection, "from_road": transit.from_road,
                    "to_road": transit.to_road, "progress": round(transit.progress(self.time), 4),
                },
            })
        roads = {
            road_id: {
                "vehicles": len(queue), "stopped": sum(vehicle.stopped for vehicle in queue),
                "status": self.roads[road_id].status,
                "reserved": sum(transit.to_road == road_id for transit in self.transits.values()),
                "avg_speed_kmh": round(sum(vehicle.v for vehicle in queue) / len(queue) * 3.6, 1) if queue else 0.0,
            }
            for road_id, queue in self.on_road.items()
        }
        intersection_metrics = {}
        for intersection in self.intersections:
            directions = {}
            for axis in ("NS", "EW"):
                headings = ("N", "S") if axis == "NS" else ("E", "W")
                approaches = [
                    road for road in self.roads.values()
                    if road.to == intersection and road.heading in headings
                ]
                vehicles_on_approach = [
                    vehicle for road in approaches for vehicle in self.on_road[road.id]
                ]
                waiting = [vehicle for vehicle in vehicles_on_approach if vehicle.stopped]
                wait_seconds = [
                    self.time - vehicle.stopped_since if vehicle.stopped_since is not None else vehicle.wait_s
                    for vehicle in waiting
                ]
                directions[axis] = {
                    "queue": len(waiting),
                    "vehicles": len(vehicles_on_approach),
                    "avg_wait_s": round(sum(wait_seconds) / len(wait_seconds), 1) if wait_seconds else 0.0,
                    "avg_speed_kmh": round(
                        sum(vehicle.v for vehicle in vehicles_on_approach) / len(vehicles_on_approach) * 3.6, 1
                    ) if vehicles_on_approach else 0.0,
                    "downstream_occupancy": round(self._downstream_occupancy(intersection, axis), 3),
                }
            intersection_metrics[intersection] = directions
        all_vehicles = self._vehicles()
        signals = {intersection: self.signal(intersection) for intersection in self.intersections}
        return {
            "time_s": round(self.time, 2),
            "signals": signals,
            "intersections": intersection_metrics,
            **self.pedestrians.state(signals, self.time),
            "vehicles": vehicles,
            "roads": roads,
            "stats": {
                "vehicles_in_network": len(all_vehicles),
                "stopped": sum(vehicle.stopped for vehicle in all_vehicles),
                "avg_speed_kmh": round(sum(vehicle.v for vehicle in all_vehicles) / len(all_vehicles) * 3.6, 1) if all_vehicles else 0.0,
                "completed_trips": self.completed,
                "waiting_to_enter": sum(len(queue) for queue in self._arrivals.values()),
                **self.pedestrians.stats(),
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
            **self.pedestrians.summary(),
        }
