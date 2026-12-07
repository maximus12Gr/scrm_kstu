"""Детерминированная модель движения по трём полосам в каждом направлении.

Машины ускоряются до ограничений дороги и оставляют место перед въездом на
следующую дорогу. Перекрёсток пропускает машины с разных полос, если
их траектории совместимы. Встречные потоки одной оси могут ехать одновременно, а
поперечная ось ждёт, пока перекрёсток освободится. Повороты и пешеходные
переходы уступают движениям, которые уже происходят. Реальное время зависит от менеджера, это за пределами
этой модели.
"""

import math
import random
from collections import deque
from dataclasses import dataclass, field

from app.simulation.pedestrians import PedestrianModel
from app.simulation.green_wave import resolve_green_wave
from app.simulation.controls import TrafficControls
from app.simulation.map_geometry import (
    MAP_STOP_LINE, MAP_LANE_WIDTH, MAP_PRIORITY_OFFSET, MAP_YIELD_SPACE, road_scales, straight_length,
    MAP_VEHICLE_LENGTH, MAP_VEHICLE_GAP,
)

GAP_M = 7.0  # Car length plus the minimum following distance.
ACCEL = 2.0  # m/s²
COMFORT_DECEL = 4.5  # m/s²
STOP_LINE_M = 0.5
MAX_STEP_S = 0.1
DETECTOR_M = 40.0  # Adaptive mode: detector zone before the stop line.
ROUTE_DECISION_M = 30.0
LANE_CHANGE_S = 1.0
YIELD_AHEAD_M = 75.0
YIELD_BEHIND_M = 15.0
YIELD_SPEED_M_S = 5 / 3.6

RIGHT = {"N": "E", "E": "S", "S": "W", "W": "N"}
LEFT = {value: key for key, value in RIGHT.items()}
AXES = {"NS": ("N", "S"), "EW": ("E", "W")}
AXIS_NAMES = {"NS": "Север–Юг", "EW": "Восток–Запад"}
LANES = ("left", "straight", "right")
FIXED_MOVEMENTS = (("left", "right"), ("straight",), ("left", "right"))
FIXED_GREEN_SECONDS = (15.0, 30.0, 15.0)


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
    gap: float = GAP_M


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
    lane: str | None = None
    lane_from: str | None = None
    lane_change_s: float = 0.0
    emergency_route: tuple[str, ...] = ()
    emergency_leg: int = 0
    emergency: bool = False
    emergency_kind: str = "ambulance"
    yield_offset: float = 0.0


@dataclass
class _SignalClock:
    phase: int = 0
    elapsed: float = 0.0
    green_s: float = 41.0
    ns_green_s: float = 41.0
    ew_green_s: float = 41.0
    movement_green_s: dict[str, dict[str, float]] = field(default_factory=dict)


@dataclass
class _Transit:
    vehicle: _Vehicle
    intersection: str
    from_road: str
    to_road: str
    started_at: float
    length_m: float
    initial_speed: float
    cruise_speed: float

    def progress(self, time: float) -> float:
        elapsed = max(0.0, time - self.started_at)
        accelerating = min(elapsed, (self.cruise_speed - self.initial_speed) / ACCEL)
        distance = ((self.initial_speed + ACCEL * accelerating / 2) * accelerating
                    + self.cruise_speed * (elapsed - accelerating))
        return min(1.0, distance / self.length_m)

    def speed(self, time: float) -> float:
        return min(self.cruise_speed, self.initial_speed + ACCEL * max(0.0, time - self.started_at))

    @property
    def duration(self) -> float:
        acceleration_distance = (self.cruise_speed ** 2 - self.initial_speed ** 2) / (2 * ACCEL)
        if self.length_m <= acceleration_distance:
            end_speed = math.sqrt(self.initial_speed ** 2 + 2 * ACCEL * self.length_m)
            return (end_speed - self.initial_speed) / ACCEL
        return ((self.cruise_speed - self.initial_speed) / ACCEL
                + (self.length_m - acceleration_distance) / self.cruise_speed)


def _axis(heading: str) -> str:
    return "NS" if heading in AXES["NS"] else "EW"


def _heading(x0: float, y0: float, x1: float, y1: float) -> str:
    dx, dy = x1 - x0, y1 - y0
    if abs(dx) >= abs(dy):
        return "E" if dx > 0 else "W"
    return "S" if dy > 0 else "N"


class TrafficEngine:
    def __init__(self, network: dict, scenario: str, seed: int, mode: str = "fixed",
                 green_wave_corridor: list[str] | None = None):
        if mode not in ("fixed", "adaptive", "coordinated"):
            raise ValueError("Доступные режимы светофора: fixed, adaptive, coordinated")
        if scenario not in network["scenarios"]:
            raise ValueError(f"Неизвестный сценарий {scenario}")
        self.mode = mode
        # Решения алгоритма управления для журнала (FR-23); менеджер забирает их в БД.
        self.decisions: list[dict] = []
        self.green_wave = resolve_green_wave(network, green_wave_corridor) if mode == "coordinated" else None
        self.seed = seed
        self.rng = random.Random(seed)
        self.controls = TrafficControls(self)
        self.time = 0.0
        self.sc = network["scenarios"][scenario]
        self.duration = float(self.sc.get("duration_s", 3600))
        self.turns = network["turn_probabilities"]
        sig = network["signal_defaults"]
        self.green = float(sig["green_s"])
        self.yellow = float(sig["yellow_s"])
        self.all_red = float(sig["all_red_s"])
        self.cycle = 2 * (self.green + self.yellow + self.all_red)
        # Фиксированный план: на каждую ось повороты, прямо, повороты; длительности
        # зелёного стадий можно задать в сети (fixed_stage_green_s), иначе 15/30/15 с.
        self.fixed_greens = tuple(float(value) for value in sig.get("fixed_stage_green_s", FIXED_GREEN_SECONDS))
        if len(self.fixed_greens) != len(FIXED_MOVEMENTS) or min(self.fixed_greens) <= 0:
            raise ValueError("fixed_stage_green_s: нужны три положительные длительности зелёного")
        if mode == "fixed":
            self.cycle = 2 * (sum(self.fixed_greens) + 3 * (self.yellow + self.all_red))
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
        if mode == "coordinated":
            for intersection, offset in zip(self.green_wave["intersections"], self.green_wave["offsets_s"]):
                self._set_clock_cycle_position(self._signal_clocks[intersection], (-offset) % self.cycle)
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
        self.map_road_scale = road_scales(network)
        for road in self.roads.values():
            road.gap = max(GAP_M, (MAP_VEHICLE_LENGTH + MAP_VEHICLE_GAP) / self.map_road_scale[road.id])
            road.capacity = min(road.capacity, 3 * int(road.length / road.gap))
        self.out: dict[str, dict[str, str]] = {node: {} for node in self.intersections}
        for road in self.roads.values():
            if road.frm in self.out:
                self.out[road.frm][road.heading] = road.id
        self.entries = {road.frm: road.id for road in self.roads.values() if road.kind == "entry"}
        self.rates = self.sc.get("entry_rates_veh_h", {})
        self._base_status = {road.id: road.status for road in self.roads.values()}
        # Перекрытия и замедления, зарегистрированные Диспетчером (FR-17); действуют поверх сценария.
        self._dispatcher_status: dict[str, str] = {}
        self._events = self.sc.get("events", [])
        self._event_boundaries = sorted({
            float(event["at_s"]) + offset
            for event in self._events for offset in (0.0, float(event["duration_s"]))
        })
        self._arrival_rng = {gate: random.Random(f"{seed}:arrivals:{gate}") for gate in self.entries}
        self._arrivals = {gate: deque() for gate in self.entries}
        self._entry_turns: dict[str, str | None] = {}
        self._next_arrival = {
            gate: self._arrival_rng[gate].expovariate(self.rates[gate] / 3600.0)
            if self.rates.get(gate, 0) > 0 else math.inf
            for gate in self.entries
        }
        self.on_road: dict[str, list[_Vehicle]] = {road_id: [] for road_id in self.roads}
        self.priority_vehicle: _Vehicle | None = None
        self.withdrawn_emergency = 0
        self.transits: dict[str, _Transit] = {}
        self._next_id = 1
        self.completed = 0
        self.total_arrivals = 0
        self.total_travel_s = 0.0
        self.total_stops = 0
        self.total_wait_s = 0.0  # Суммарное время стоянки завершивших поездку (ТЗ 7.1).
        self.pedestrians = PedestrianModel(self.intersections, seed, network.get("pedestrian_defaults"))
        self._apply_events()
        self._load_initial_queues()
        for intersection, axis in self.sc.get("initial_signal_axes", {}).items():
            if mode == "coordinated" and intersection in self.green_wave["intersections"]:
                continue
            self._signal_clocks[intersection].phase = 0 if axis == "NS" else (9 if mode == "fixed" else 3)
            self._signal_clocks[intersection].elapsed = 0.0
        if mode == "adaptive":
            for intersection, clock in self._signal_clocks.items():
                self._plan_adaptive_signals(intersection, clock)

    def _outgoing_occupancy(self, road_id: str | None) -> float:
        if road_id is None:
            return 1.0
        road = self.roads[road_id]
        if road.status == "closed":
            return 1.0
        return (len(self.on_road[road_id]) + sum(t.to_road == road_id for t in self.transits.values())) / road.capacity

    def _movement_roads(self, intersection: str, heading: str) -> dict[str, str | None]:
        outgoing = self.out[intersection]
        return {"left": outgoing.get(LEFT[heading]), "straight": outgoing.get(heading),
                "right": outgoing.get(RIGHT[heading])}

    def _plan_adaptive_signals(self, intersection: str, clock: _SignalClock, axis: str | None = None) -> None:
        """Plan once at green entry, so a red arrow never turns green mid-phase."""
        for planned_axis in ((axis,) if axis else AXES):
            base = self._base_green_duration(intersection, planned_axis)
            # A congested opposite direction must not shorten the free direction.
            available = max(base, self._green_duration(intersection, planned_axis))
            for heading in AXES[planned_axis]:
                destinations = self._movement_roads(intersection, heading)
                straight_blocked = self._outgoing_occupancy(destinations["straight"]) > 0.8
                clock.movement_green_s[heading] = {
                    turn: (0.0 if self._outgoing_occupancy(road_id) > 0.8 else round(min(
                        self.max_green_s, available + (base * 0.3 if straight_blocked and turn != "straight" else 0)
                    ), 1))
                    for turn, road_id in destinations.items()
                }
            duration = max(self.min_green_s, *(value for heading in AXES[planned_axis]
                                              for value in clock.movement_green_s[heading].values()))
            if planned_axis == "NS":
                clock.ns_green_s = duration
            else:
                clock.ew_green_s = duration
            own, _, _ = self._direction_metrics(intersection, planned_axis)
            other, _, _ = self._direction_metrics(intersection, "EW" if planned_axis == "NS" else "NS")
            self._decide("adaptive_green", intersection,
                         f"{intersection}: зелёный {AXIS_NAMES[planned_axis]} {duration:.0f} с — "
                         f"стоят {own} авто против {other} на поперечном направлении.",
                         axis=planned_axis, green_s=round(duration, 1), queue=own, cross_queue=other)
        clock.green_s = clock.ns_green_s if clock.phase < 3 else clock.ew_green_s

    def _movement_signal(self, intersection: str, heading: str, turn: str) -> tuple[str, float]:
        clock = self._signal_clocks[intersection]
        axis = "NS" if heading in AXES["NS"] else "EW"
        active_axis = "NS" if clock.phase < 3 else "EW"
        if axis != active_axis or clock.phase in (2, 5):
            return "red", 0.0
        duration = clock.movement_green_s[heading][turn]
        if duration <= 0:
            return "red", 0.0
        elapsed = clock.elapsed + (clock.green_s if clock.phase in (1, 4) else 0)
        if elapsed < duration - 1e-8:
            return "green", round(duration - elapsed, 6)
        if elapsed < duration + self.yellow - 1e-8:
            return "yellow", round(duration + self.yellow - elapsed, 6)
        return "red", 0.0

    def _load_initial_queues(self) -> None:
        """Real vehicles at t=0; negative arrival times describe the demo's prehistory."""
        for initial in self.sc.get("initial_queues", []):
            road = self.roads[initial["road"]]
            count, wait = initial["count"], float(initial.get("wait_s", 0))
            lane_capacity = int(road.length / road.gap)
            if count > min(road.capacity, len(LANES) * lane_capacity):
                raise ValueError(f"Начальная очередь не помещается на дороге {road.id}")
            lane_counts = dict.fromkeys(LANES, 0)
            options = [
                (lane, self.out.get(road.to, {}).get(heading))
                for lane, heading in (("straight", road.heading), ("right", RIGHT[road.heading]),
                                      ("left", LEFT[road.heading]))
            ]
            options = [(lane, target) for lane, target in options
                       if target and self.roads[target].status != "closed" and road.turns.get(lane, 0) > 0]
            for _ in range(count):
                available = [(lane, target) for lane, target in options if lane_counts[lane] < lane_capacity]
                if not available:
                    raise ValueError(f"Начальная очередь не помещается на доступных полосах дороги {road.id}")
                lane, next_road = self.rng.choices(available, weights=[road.turns[lane] for lane, _ in available])[0]
                index = lane_counts[lane]
                lane_counts[lane] += 1
                self.on_road[road.id].append(_Vehicle(
                    self._next_id, road.id, pos=road.length - STOP_LINE_M - index * road.gap,
                    entered_at=-wait, stopped=True, stopped_since=-wait, wait_s=wait,
                    stops=1, next_road=next_road, lane=lane,
                ))
                self._next_id += 1
                self.total_arrivals += 1

    def _set_clock_cycle_position(self, clock: _SignalClock, position: float) -> None:
        durations = (tuple(value for green in self.fixed_greens
                           for value in (green, self.yellow, self.all_red)) * 2
                     if self.mode == "fixed" else (self.green, self.yellow, self.all_red) * 2)
        phase = 0
        elapsed = position
        for index, duration in enumerate(durations):
            if elapsed < duration:
                phase = index
                break
            elapsed -= duration
        clock.phase = phase
        clock.elapsed = elapsed

    def _phase_signal(self, intersection: str) -> dict:
        clock = self._signal_clocks[intersection]
        if self.mode == "fixed":
            axis = "NS" if clock.phase < 9 else "EW"
            group = (clock.phase % 9) // 3
            color = ("green", "yellow", "red")[clock.phase % 3]
            ns, ew = (color, "red") if axis == "NS" else ("red", color)
            base = {
                "phase": axis if color != "red" else "ALL_RED", "ns": ns, "ew": ew,
                "mode": self.mode, "lights": {"NS": ns, "EW": ew},
                "remaining_s": round(max(0.0, self._phase_duration(clock) - clock.elapsed), 6),
                "green_s": self.fixed_greens[group],
                "ns_green_s": sum(self.fixed_greens), "ew_green_s": sum(self.fixed_greens),
                "movement_phase": "straight" if group == 1 else "turns",
                "pedestrian_hold": group != 1 or color != "green",
                "cycle_s": self.cycle,
            }
            return self.controls.phase(intersection, base) if self.controls.overrides else base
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
        base = {
            "phase": direction if light != "red" else "ALL_RED",
            "ns": ns, "ew": ew, "mode": self.mode,
            "remaining_s": round(max(0.0, duration - clock.elapsed), 6),
            "green_s": round(clock.green_s, 1),
            "ns_green_s": round(clock.ns_green_s, 1),
            "ew_green_s": round(clock.ew_green_s, 1),
            "lights": {"NS": ns, "EW": ew},
        }
        return self.controls.phase(intersection, base) if self.controls.overrides else base

    def signal(self, intersection: str) -> dict:
        clock = self._signal_clocks[intersection]
        signal = self._phase_signal(intersection)
        directions = {}
        for heading in ("N", "E", "S", "W"):
            movements = {}
            for turn, road_id in self._movement_roads(intersection, heading).items():
                if intersection in self.controls.overrides:
                    color = self.controls.movement(intersection, heading, road_id)
                    remaining = signal["remaining_s"] if color != "red" else 0
                    green = remaining if color == "green" else 0
                elif self.mode == "adaptive":
                    color, remaining = self._movement_signal(intersection, heading, turn)
                    green = clock.movement_green_s[heading][turn]
                elif self.mode == "fixed":
                    color, remaining = self._fixed_movement_signal(intersection, heading, turn)
                    green = 30.0 if turn == "straight" else 15.0
                else:
                    color = signal["ns"] if heading in AXES["NS"] else signal["ew"]
                    remaining = signal["remaining_s"] if color != "red" else 0.0
                    green = self.green
                occupancy = self._outgoing_occupancy(road_id)
                movements[turn] = {"color": color, "remaining_s": remaining, "green_s": green,
                                   "to_road": road_id, "occupancy": round(occupancy, 3),
                                   "blocked": occupancy > 0.8}
            directions[heading] = {"color": movements["straight"]["color"],
                                   "remaining_s": movements["straight"]["remaining_s"], "movements": movements}
        signal["directions"] = directions
        return signal

    def signal_signature(self) -> tuple[tuple[str, str, str], ...]:
        axes = tuple((intersection, state["ns"], state["ew"])
                     for intersection in self.intersections for state in (self._phase_signal(intersection),))
        controls = tuple((node, control.stage, control.target) for node, control in self.controls.overrides.items())
        if self.mode == "adaptive":
            return axes + controls + tuple((f"{intersection}:{heading}", turn, self._movement_signal(intersection, heading, turn)[0])
                         for intersection in self.intersections for heading in ("N", "E", "S", "W")
                         for turn in ("left", "straight", "right"))
        return axes + controls

    def _phase_duration(self, clock: _SignalClock) -> float:
        if self.mode == "fixed":
            return (self.fixed_greens[(clock.phase % 9) // 3], self.yellow, self.all_red)[clock.phase % 3]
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

    def _base_green_duration(self, intersection: str, axis: str) -> float:
        _, _, own_demand = self._direction_metrics(intersection, axis)
        other_axis = "EW" if axis == "NS" else "NS"
        _, _, other_demand = self._direction_metrics(intersection, other_axis)
        total_demand = own_demand + other_demand
        share = own_demand / total_demand if total_demand else 0.5
        return self.min_green_s + (self.max_green_s - self.min_green_s) * share

    def _green_duration(self, intersection: str, axis: str) -> float:
        if self.mode == "fixed":
            return sum(self.fixed_greens)
        if self.mode in ("fixed", "coordinated"):
            return self.green
        duration = self._base_green_duration(intersection, axis)
        if self._downstream_occupancy(intersection, axis) > 0.8:
            duration = max(self.min_green_s, duration * 0.7)
        other_axis = "EW" if axis == "NS" else "NS"
        if self._downstream_occupancy(intersection, other_axis) > 0.8:
            other = self._base_green_duration(intersection, other_axis)
            duration += other - max(self.min_green_s, other * 0.7)
        return round(min(self.max_green_s, max(self.min_green_s, duration)), 1)

    def _transition_signal(self, intersection: str, clock: _SignalClock) -> None:
        if self.mode == "fixed":
            clock.phase = (clock.phase + 1) % 18
            return
        clock.phase = (clock.phase + 1) % 6
        if clock.phase in (0, 3):
            axis = "NS" if clock.phase == 0 else "EW"
            if self.mode == "adaptive":
                self._plan_adaptive_signals(intersection, clock, axis)
                return
            clock.green_s = self._green_duration(intersection, axis)
            if axis == "NS":
                clock.ns_green_s = clock.green_s
            else:
                clock.ew_green_s = clock.green_s

    def _advance_signal_clocks(self, dt: float) -> None:
        for intersection, clock in self._signal_clocks.items():
            clock.elapsed += dt
            if self.mode == "adaptive" and clock.phase in (0, 3):
                axis = "NS" if clock.phase == 0 else "EW"
                for heading in AXES[axis]:
                    for turn, road_id in self._movement_roads(intersection, heading).items():
                        green = clock.movement_green_s[heading][turn]
                        if clock.elapsed < green and self._outgoing_occupancy(road_id) > 0.8:
                            # End only this movement via its own 3-second yellow.
                            clock.movement_green_s[heading][turn] = max(self.min_green_s, clock.elapsed)
            if self.mode == "adaptive" and clock.phase in (0, 3):
                self._adaptive_gap_out(intersection, clock)
            while clock.elapsed >= self._phase_duration(clock) - 1e-9:
                clock.elapsed = max(0.0, clock.elapsed - self._phase_duration(clock))
                self._transition_signal(intersection, clock)

    def _has_green_demand(self, intersection: str, axis: str, clock: _SignalClock) -> bool:
        """Очередь в полосе с красной стрелкой не продлевает зелёный соседних полос."""
        return any(
            clock.movement_green_s[road.heading][self._turn(road.heading, vehicle.next_road)] > clock.elapsed
            for road in self.roads.values() if road.to == intersection and road.heading in AXES[axis]
            for vehicle in self.on_road[road.id] if road.length - vehicle.pos <= DETECTOR_M
        )

    def _adaptive_gap_out(self, intersection: str, clock: _SignalClock) -> None:
        """Не держать зелёный впустую (ТЗ 6.2: зелёное время — по нагрузке).

        После минимального зелёного фаза заканчивается раньше плана, если свой
        поток разъехался, а на поперечном направлении ждут машины, или если все
        стрелки фазы уже погасли. Переход идёт через обычный жёлтый и «все красные».
        """
        if clock.elapsed < self.min_green_s - 1e-9 or clock.elapsed >= clock.green_s - 1e-9:
            return
        axis = "NS" if clock.phase == 0 else "EW"
        other = "EW" if axis == "NS" else "NS"
        durations = [value for heading in AXES[axis] for value in clock.movement_green_s[heading].values()]
        all_ended = all(value + self.yellow <= clock.elapsed + 1e-9 for value in durations)
        idle = not self._has_green_demand(intersection, axis, clock) and self._direction_metrics(intersection, other)[0] > 0
        if not (all_ended or idle):
            return
        for heading in AXES[axis]:
            for turn, value in clock.movement_green_s[heading].items():
                clock.movement_green_s[heading][turn] = min(value, clock.elapsed)
        clock.green_s = clock.elapsed
        if axis == "NS":
            clock.ns_green_s = clock.elapsed
        else:
            clock.ew_green_s = clock.elapsed
        reason = "все стрелки фазы погасли" if all_ended else "поток разъехался, на поперечном ждут машины"
        self._decide("adaptive_gap_out", intersection,
                     f"{intersection}: зелёный {AXIS_NAMES[axis]} завершён досрочно на {clock.elapsed:.0f} с — {reason}.",
                     axis=axis, ended_at_s=round(clock.elapsed, 1))

    def _decide(self, action: str, intersection: str, text: str, **details) -> None:
        self.decisions.append({"action": action, "text": text, "model_time_s": round(self.time, 1),
                               "details": {"intersection": intersection, **details}})
        if len(self.decisions) > 5000:  # серия прогонов не забирает решения — не копить бесконечно
            del self.decisions[:-1000]

    def set_green_bounds(self, minimum: float, maximum: float) -> None:
        if not 0 < minimum <= maximum:
            raise ValueError("Минимальное время зелёного должно быть положительным и не больше максимального.")
        self.min_green_s, self.max_green_s = minimum, maximum
        if self.mode == "adaptive":
            for intersection, clock in self._signal_clocks.items():
                # Preserve the phase's blocked arrows until its next green entry.
                for heading, movements in clock.movement_green_s.items():
                    for turn, duration in movements.items():
                        if duration:
                            updated = min(maximum, max(minimum, duration))
                            active = clock.phase in (0, 3) and heading in AXES["NS" if clock.phase == 0 else "EW"]
                            if active and clock.elapsed >= duration:
                                updated = min(updated, duration)  # Never restart an ended green.
                            elif active and updated < clock.elapsed:
                                updated = clock.elapsed  # Begin yellow now, without skipping it.
                            movements[turn] = updated
                clock.ns_green_s = max(minimum, *(value for heading in AXES["NS"] for value in clock.movement_green_s[heading].values()))
                clock.ew_green_s = max(minimum, *(value for heading in AXES["EW"] for value in clock.movement_green_s[heading].values()))
                if clock.phase in (0, 3):
                    clock.green_s = clock.ns_green_s if clock.phase == 0 else clock.ew_green_s
                    if clock.elapsed >= clock.green_s - 1e-9:
                        clock.elapsed = 0.0
                        self._transition_signal(intersection, clock)

    def _fixed_movement_signal(self, intersection: str, heading: str, turn: str) -> tuple[str, float]:
        clock = self._signal_clocks[intersection]
        axis = "NS" if clock.phase < 9 else "EW"
        group = (clock.phase % 9) // 3
        if heading not in AXES[axis] or turn not in FIXED_MOVEMENTS[group] or clock.phase % 3 == 2:
            return "red", 0.0
        color = "green" if clock.phase % 3 == 0 else "yellow"
        return color, round(max(0.0, self._phase_duration(clock) - clock.elapsed), 6)

    def _light_for(self, intersection: str, heading: str, next_road: str | None = None) -> str:
        if intersection in self.controls.overrides:
            return self.controls.movement(intersection, heading, next_road)
        if self.mode == "fixed":
            return self._fixed_movement_signal(intersection, heading, self._turn(heading, next_road))[0]
        if self.mode == "adaptive":
            outgoing = self.roads[next_road].heading if next_road else heading
            turn = "straight" if outgoing == heading else "right" if outgoing == RIGHT[heading] else "left"
            return self._movement_signal(intersection, heading, turn)[0]
        clock = self._signal_clocks[intersection]
        active = clock.phase < 3 if heading in AXES["NS"] else clock.phase >= 3
        return ("green" if clock.phase in (0, 3) else "yellow" if clock.phase in (1, 4) else "red") if active else "red"

    def _apply_events(self) -> None:
        for road_id, status in self._base_status.items():
            self.roads[road_id].status = status
        for event in self._events:
            start = float(event["at_s"])
            if start <= self.time < start + float(event["duration_s"]):
                self.roads[event["road"]].status = event["status"]
        for road_id, status in self._dispatcher_status.items():
            self.roads[road_id].status = status

    def set_road_status(self, road_id: str, status: str) -> None:
        """Диспетчер закрывает или замедляет дорогу; "open" снимает его пометку."""
        if status == "open":
            self._dispatcher_status.pop(road_id, None)
        else:
            self._dispatcher_status[road_id] = status
        self._apply_events()

    def _movement_available(self, road: _Road, road_id: str) -> bool:
        return (
            self._light_for(road.to, road.heading, road_id) == "green"
            and self._outgoing_occupancy(road_id) <= 0.8
            and self._has_space(road_id, lane=self._turn(road.heading, road_id))
            and not (self.roads[road_id].heading != road.heading
                     and self.pedestrians.blocks_turn(road.to, self.roads[road_id].heading))
        )

    def _choose_next(self, road: _Road, *, green_only: bool = False,
                     vehicle: _Vehicle | None = None, prefer_green: bool = True) -> str | None:
        options = self.out.get(road.to, {})
        choices = []
        for turn, heading in (("straight", road.heading), ("right", RIGHT[road.heading]), ("left", LEFT[road.heading])):
            road_id = options.get(heading)
            weight = float(road.turns.get(turn, 0))
            if road_id is not None and self.roads[road_id].status != "closed" and weight > 0:
                choices.append((road_id, weight))
        if self.mode == "adaptive" and prefer_green:
            preferred = [
                (road_id, weight) for road_id, weight in choices
                if self._movement_available(road, road_id)
                and (vehicle is None or self._safe_lane_change(road, vehicle, self._turn(road.heading, road_id)))
            ]
            if preferred or green_only:
                choices = preferred
        if not choices:
            return None
        value = self.rng.random() * sum(weight for _, weight in choices)
        for road_id, weight in choices:
            value -= weight
            if value < 0:
                return road_id
        return choices[-1][0]

    @staticmethod
    def transit_key(intersection: str, heading: str, turn: str = "straight") -> str:
        prefix = f"{intersection}:{heading}"
        return prefix if turn == "straight" else f"{prefix}:{turn}"

    def _turn(self, heading: str, next_road: str | None) -> str:
        outgoing = self.roads[next_road].heading if next_road else heading
        return "straight" if outgoing == heading else "right" if outgoing == RIGHT[heading] else "left"

    def _junction_free(self, intersection: str, heading: str, next_road: str | None) -> bool:
        axis, turn = _axis(heading), self._turn(heading, next_road)
        if self.transit_key(intersection, heading, turn) in self.transits:
            return False
        for transit in self.transits.values():
            if transit.intersection != intersection:
                continue
            other_heading = self.roads[transit.from_road].heading
            if other_heading == heading:
                continue  # Dedicated lanes on the same approach fan out.
            # Поперечный поток не въезжает, пока на перекрёстке есть машина другой оси.
            if _axis(other_heading) != axis:
                return False
            # Левый поворот пересекает встречную прямую. Встречный правый
            # поворот можно выполнить одновременно: он выходит в крайнюю полосу.
            other_turn = self._turn(other_heading, transit.to_road)
            if {turn, other_turn} == {"left", "straight"}:
                return False
        return True

    def junction_transits(self, intersection: str) -> list[_Transit]:
        return [transit for transit in self.transits.values() if transit.intersection == intersection]

    def _lane(self, vehicle: _Vehicle, road: _Road) -> str:
        return vehicle.lane or self._turn(road.heading, vehicle.next_road)

    def _occupied_lanes(self, vehicle: _Vehicle, road: _Road) -> tuple[str, ...]:
        lane = self._lane(vehicle, road)
        if vehicle.lane_from is None:
            return (lane,)
        start, end = sorted((LANES.index(vehicle.lane_from), LANES.index(lane)))
        return LANES[start:end + 1]

    def _safe_lane_change(self, road: _Road, vehicle: _Vehicle, lane: str) -> bool:
        current = self._lane(vehicle, road)
        if lane == current:
            return True
        start, end = sorted((LANES.index(current), LANES.index(lane)))
        crossed = set(LANES[start:end + 1]) - {current}
        if vehicle.pos < road.gap and any(
            transit.to_road == road.id and not transit.vehicle.emergency
            and self._lane(transit.vehicle, self.roads[transit.from_road]) in crossed
            for transit in self.transits.values()
        ):
            return False
        return all(
            other is vehicle or abs(other.pos - vehicle.pos) >= road.gap - 1e-9
            or crossed.isdisjoint(self._occupied_lanes(other, road))
            for other in self.on_road[road.id]
        )

    def _prepare_lane(self, road: _Road, vehicle: _Vehicle, dt: float) -> None:
        if vehicle.lane_from is not None:
            vehicle.lane_change_s += dt
            if vehicle.lane_change_s >= LANE_CHANGE_S - 1e-9:
                vehicle.lane_from = None
            return
        if road.kind == "exit":
            return
        if vehicle.next_road is None or self.roads[vehicle.next_road].status == "closed":
            vehicle.next_road = self._choose_next(road, prefer_green=False)
        if vehicle.lane is None:
            vehicle.lane = self._turn(road.heading, vehicle.next_road)
        if (self.mode == "adaptive" and vehicle.pos >= road.length - ROUTE_DECISION_M
                and not self.junction_transits(road.to)
                and (vehicle.next_road is None or not self._movement_available(road, vehicle.next_road))):
            alternative = self._choose_next(road, green_only=True, vehicle=vehicle)
            if alternative is not None:
                vehicle.next_road = alternative
        desired = self._turn(road.heading, vehicle.next_road)
        if desired != vehicle.lane and self._safe_lane_change(road, vehicle, desired):
            vehicle.lane_from, vehicle.lane = vehicle.lane, desired
            vehicle.lane_change_s = 0.0

    def _has_space(self, road_id: str, position: float = 0.0, *, lane: str = "straight") -> bool:
        road = self.roads[road_id]
        queue = self.on_road[road_id]
        reserved = [transit for transit in self.transits.values()
                    if transit.to_road == road_id and not transit.vehicle.emergency]
        return (
            road.status != "closed" and len(queue) + len(reserved) < road.capacity
            and all(lane != self._lane(transit.vehicle, self.roads[transit.from_road]) for transit in reserved)
            and all(vehicle.pos - position >= road.gap - 1e-9 or lane not in self._occupied_lanes(vehicle, road)
                    for vehicle in queue)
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
            if not self._arrivals[gate]:
                continue
            road = self.roads[road_id]
            if gate not in self._entry_turns:
                self._entry_turns[gate] = self._choose_next(road, prefer_green=False)
            next_road = self._entry_turns[gate]
            lane = self._turn(road.heading, next_road)
            if self._has_space(road_id, lane=lane):
                vehicle = _Vehicle(
                    id=self._next_id, road=road_id, entered_at=self._arrivals[gate].popleft(),
                    next_road=next_road, lane=lane,
                )
                del self._entry_turns[gate]
                self._next_id += 1
                self.on_road[road_id].append(vehicle)

    def _is_active_emergency(self, vehicle: _Vehicle) -> bool:
        corridor = self.controls.corridor
        return bool(corridor and corridor["status"] == "active" and corridor["vehicle_id"] == vehicle.id)

    def withdraw_emergency(self, vehicle_id: int | None) -> None:
        # An ambulance already crossing stays in transit until it clears the junction.
        if self.priority_vehicle and self.priority_vehicle.id == vehicle_id:
            self.priority_vehicle = None
            self.withdrawn_emergency += 1

    def _prepare_emergency(self) -> None:
        corridor = self.controls.corridor
        if (corridor and corridor["status"] == "active"
                and any(self.roads[r].status == "closed" for r in corridor["roads"])):
            self.controls.end_corridor("cancelled", "Коридор отменён: одна из дорог закрыта.")
        if not corridor or corridor["status"] != "active":
            return
        if corridor["vehicle_id"] is None:
            route = tuple(corridor["roads"])
            self.priority_vehicle = _Vehicle(self._next_id, route[0], entered_at=self.time,
                                             emergency_route=route, emergency=True,
                                             emergency_kind=corridor["vehicle_kind"])
            self._next_id += 1
            self.total_arrivals += 1
            corridor.update(vehicle_id=self.priority_vehicle.id, stage="driving")
        vehicle = self.priority_vehicle
        if vehicle:
            road = self.roads[vehicle.road]
            index = vehicle.emergency_leg + 1
            if index < len(vehicle.emergency_route):
                vehicle.next_road = vehicle.emergency_route[index]
                self.controls.prepare_approach(road, vehicle.next_road, vehicle)

    def _advance_emergency(self, dt: float) -> None:
        vehicle = self.priority_vehicle
        if vehicle is None:
            return
        road = self.roads[vehicle.road]
        outgoing = vehicle.next_road
        may_cross = outgoing is None or self.controls.permits_emergency(vehicle, road, outgoing)
        vmax = road.vmax * (0.5 if road.status == "slow" else 1.0)
        speed = min(vmax, vehicle.v + ACCEL * dt)
        if not may_cross:
            distance = max(0.0, road.length - STOP_LINE_M - vehicle.pos)
            speed = min(speed, math.sqrt(2 * COMFORT_DECEL * distance), distance / dt)
        vehicle.pos += speed * dt
        self._update_vehicle_motion(vehicle, speed, dt)
        if vehicle.pos < road.length:
            return

        self.priority_vehicle = None
        if outgoing is None:
            self._record_arrival(vehicle, dt)
            self.controls.end_corridor("completed", "Спецтранспорт покинул карту. Приоритетный проезд завершён.")
            return

        self._begin_transit(vehicle, road, outgoing, dt)

    def _begin_transit(self, vehicle: _Vehicle, road: _Road, outgoing: str, dt: float) -> None:
        destination = self.roads[outgoing]
        lane_offset = (LANES.index(self._lane(vehicle, road)) + 0.5) * MAP_LANE_WIDTH
        offset = MAP_PRIORITY_OFFSET if vehicle.emergency else lane_offset + MAP_YIELD_SPACE * vehicle.yield_offset
        before, after = self.map_road_scale[road.id], self.map_road_scale[outgoing]
        if destination.heading == road.heading:
            length = straight_length(before, after)
        else:
            radius = MAP_STOP_LINE - offset if destination.heading == RIGHT[road.heading] else MAP_STOP_LINE + offset
            length = math.pi * radius / (before + after)
        incoming_limit = road.vmax * (0.5 if road.status == "slow" else 1.0)
        outgoing_limit = destination.vmax * (0.5 if destination.status == "slow" else 1.0)
        cruise_speed = min(incoming_limit, outgoing_limit)
        vehicle.pos = road.length
        vehicle.next_road = None
        turn = "straight" if vehicle.emergency else self._turn(road.heading, outgoing)
        self.transits[self.transit_key(road.to, road.heading, turn)] = _Transit(
            vehicle, road.to, road.id, outgoing, round(self.time + dt, 9),
            length, min(vehicle.v, cruise_speed), cruise_speed,
        )

    def _record_arrival(self, vehicle: _Vehicle, dt: float) -> None:
        self.completed += 1
        self.total_travel_s += self.time + dt - vehicle.entered_at
        self.total_stops += vehicle.stops
        self.total_wait_s += vehicle.wait_s

    def _update_vehicle_motion(self, vehicle: _Vehicle, speed: float, dt: float) -> None:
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

    def _advance(self, dt: float) -> None:
        self._apply_events()
        self._prepare_emergency()
        priority = self.priority_vehicle
        if priority is None and self.controls.corridor and self.controls.corridor["status"] == "active":
            priority = next((transit.vehicle for transit in self.transits.values()
                             if self._is_active_emergency(transit.vehicle)), None)
        self._spawn()
        blocked_crosswalks = {
            f"{transit.intersection}-{side}"
            for transit in self.transits.values()
            for side in (RIGHT[RIGHT[self.roads[transit.from_road].heading]], self.roads[transit.to_road].heading)
        }
        self.pedestrians.begin_step(
            self.time, {node: self._phase_signal(node) for node in self.intersections}, blocked_crosswalks,
        )
        # Incoming cars reserve capacity immediately. Only cars present in the
        # snapshot may move, so a transfer never moves a car twice in one tick.
        initial = {road_id: sorted(queue, key=lambda vehicle: (-vehicle.pos, vehicle.id))
                   for road_id, queue in self.on_road.items()}
        for road_id, queue in initial.items():
            road = self.roads[road_id]
            vmax = road.vmax * (0.5 if road.status == "slow" else 1.0)
            for vehicle in queue:
                self._prepare_lane(road, vehicle, dt)
            leaders = {}
            for vehicle in queue:
                lanes = self._occupied_lanes(vehicle, road)
                limit = min((leaders[lane] - road.gap for lane in lanes if lane in leaders), default=None)
                lane = self._lane(vehicle, road)
                next_road = vehicle.next_road
                terminal = road.kind == "exit"
                can_cross = terminal
                if not terminal:
                    can_cross = (
                        next_road is not None and vehicle.lane_from is None
                        and lane == self._turn(road.heading, next_road)
                        and self._light_for(road.to, road.heading, next_road) == "green"
                        and self._junction_free(road.to, road.heading, next_road)
                        and self._has_space(next_road, lane=lane)
                        and not self.pedestrians.blocks_turn(road.to, RIGHT[RIGHT[road.heading]])
                        and not self.pedestrians.blocks_turn(road.to, self.roads[next_road].heading)
                    )
                    if not can_cross:
                        stop_line = road.length - STOP_LINE_M
                        limit = stop_line if limit is None else min(limit, stop_line)

                yielding = (priority is not None and priority.road == road_id
                            and -YIELD_BEHIND_M <= vehicle.pos - priority.pos <= YIELD_AHEAD_M)
                speed = min(vmax, vehicle.v + ACCEL * dt)
                if yielding:
                    vehicle.yield_offset = min(1.0, vehicle.yield_offset + dt)
                    speed = min(speed, max(YIELD_SPEED_M_S, vehicle.v - COMFORT_DECEL * dt))
                elif vehicle.yield_offset:
                    vehicle.yield_offset = max(0.0, vehicle.yield_offset - dt)
                if limit is not None:
                    speed = min(speed, math.sqrt(2 * COMFORT_DECEL * max(0.0, limit - vehicle.pos)))
                position = vehicle.pos + speed * dt
                if limit is not None:
                    position = min(position, max(vehicle.pos, limit))

                if position >= road.length and not terminal:
                    overflow = position - road.length
                    if not can_cross or not self._has_space(next_road, overflow, lane=lane):
                        position = min(position, max(vehicle.pos, road.length - STOP_LINE_M))
                        speed = 0.0

                speed = min(speed, max(0.0, (position - vehicle.pos) / dt))
                vehicle.pos = position
                self._update_vehicle_motion(vehicle, speed, dt)

                for occupied in lanes:
                    leaders[occupied] = vehicle.pos
                if vehicle.pos >= road.length:
                    self.on_road[road_id].remove(vehicle)
                    if terminal:
                        self._record_arrival(vehicle, dt)
                    else:
                        self._begin_transit(vehicle, road, next_road, dt)
        self._advance_emergency(dt)
        for queue in self.on_road.values():
            queue.sort(key=lambda vehicle: (-vehicle.pos, vehicle.id))
        self.time = round(self.time + dt, 9)
        for key, transit in list(self.transits.items()):
            transit.vehicle.v = transit.speed(self.time)
            if transit.progress(self.time) >= 1 - 1e-9:
                vehicle, destination = transit.vehicle, self.roads[transit.to_road]
                vehicle.road = transit.to_road
                vehicle.pos = 0.0
                vehicle.v = min(vehicle.v, destination.vmax * (0.5 if destination.status == "slow" else 1.0))
                if vehicle.emergency:
                    if self._is_active_emergency(vehicle):
                        vehicle.emergency_leg += 1
                        self.priority_vehicle = vehicle
                        self.controls.release_priority(transit.intersection)
                    else:
                        self.withdrawn_emergency += 1
                else:
                    self.on_road[transit.to_road].append(vehicle)
                    self.on_road[transit.to_road].sort(key=lambda car: (-car.pos, car.id))
                del self.transits[key]
        self.pedestrians.finish_step(self.time)
        self._apply_events()
        self._advance_signal_clocks(dt)
        if self.controls.overrides:
            self.controls.update_signals()
        if self.controls.corridor and self.controls.corridor["status"] == "active":
            self.controls.tick_corridor()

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
            control_remaining = min(
                (control.until - self.time for control in self.controls.overrides.values()
                 if control.until > self.time + 1e-9),
                default=MAX_STEP_S,
            )
            delta = round(min(MAX_STEP_S, target - self.time, phase_remaining, event_remaining, control_remaining), 9)
            if delta <= 0:
                raise RuntimeError("Сигнальная фаза не может продвинуться")
            self._advance(delta)

    @property
    def finished(self) -> bool:
        return self.time >= self.duration - 1e-9

    def _vehicles(self) -> list[_Vehicle]:
        return ([vehicle for queue in self.on_road.values() for vehicle in queue]
                + ([self.priority_vehicle] if self.priority_vehicle else [])
                + [transit.vehicle for transit in self.transits.values()])

    def _lane_state(self, vehicle: _Vehicle, road: _Road) -> dict:
        lane = self._lane(vehicle, road)
        target = LANES.index(lane)
        position = target
        if vehicle.lane_from is not None:
            origin = LANES.index(vehicle.lane_from)
            fraction = vehicle.lane_change_s / LANE_CHANGE_S
            position = origin + (target - origin) * fraction
        return {"lane": lane, "lane_position": round(position, 3)}

    def get_state(self) -> dict:
        vehicles = []
        for road_id, queue in self.on_road.items():
            road = self.roads[road_id]
            road_vehicles = queue
            if self.priority_vehicle and self.priority_vehicle.road == road_id:
                road_vehicles = [*queue, self.priority_vehicle]
            for vehicle in road_vehicles:
                progress = min(vehicle.pos / road.length, 1.0)
                vehicles.append({
                    "id": vehicle.id, "road": road_id, "pos_m": round(vehicle.pos, 2),
                    **self._lane_state(vehicle, road),
                    **({"emergency": True, "priority_lane": True, "emergency_kind": vehicle.emergency_kind}
                       if vehicle.emergency else {}),
                    **({"yield_offset": round(vehicle.yield_offset, 3)} if vehicle.yield_offset else {}),
                    "speed_kmh": round(vehicle.v * 3.6, 1),
                    "x": round(road.x0 + (road.x1 - road.x0) * progress, 1),
                    "y": round(road.y0 + (road.y1 - road.y0) * progress, 1),
                })
        for transit in self.transits.values():
            vehicle, road = transit.vehicle, self.roads[transit.from_road]
            vehicles.append({
                "id": vehicle.id, "road": transit.from_road, "pos_m": road.length,
                **self._lane_state(vehicle, road),
                **({"emergency": True, "priority_lane": True, "emergency_kind": vehicle.emergency_kind}
                   if vehicle.emergency else {}),
                **({"yield_offset": round(vehicle.yield_offset, 3)} if vehicle.yield_offset else {}),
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
                "reserved": sum(transit.to_road == road_id and not transit.vehicle.emergency
                                for transit in self.transits.values()),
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
        for intersection, signal in signals.items():
            signal["decision"] = {
                axis: {"green_s": self._green_duration(intersection, axis),
                       "demand": round(self._direction_metrics(intersection, axis)[2], 1),
                       "downstream_limited": self.mode == "adaptive" and self._downstream_occupancy(intersection, axis) > 0.8}
                for axis in ("NS", "EW")
            }
        return {
            "time_s": round(self.time, 2),
            "green_wave": self.green_wave,
            **({"corridor": {**self.controls.corridor, "served": list(self.controls.corridor["served"])}}
               if self.controls.corridor else {}),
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
                # ТЗ 7.1: сколько времени в среднем автомобиль стоит на месте — по всем
                # въехавшим в сеть машинам (доехавшим и ещё едущим), с начала запуска.
                "avg_vehicle_wait_s": round(
                    (self.total_wait_s + sum(vehicle.wait_s for vehicle in all_vehicles))
                    / (self.completed + len(all_vehicles)), 2) if self.completed + len(all_vehicles) else 0.0,
                "waiting_to_enter": sum(len(queue) for queue in self._arrivals.values()),
                **self.pedestrians.stats(),
            },
        }

    def summary(self) -> dict:
        hours = max(self.time, 1e-9) / 3600
        return {
            "model_time_s": round(self.time, 1),
            **({"green_wave": self.green_wave} if self.green_wave else {}),
            "completed_trips": self.completed,
            "throughput_veh_h": round(self.completed / hours, 1),
            "avg_travel_time_s": round(self.total_travel_s / self.completed, 1) if self.completed else None,
            "avg_stops_per_vehicle": round(self.total_stops / self.completed, 2) if self.completed else None,
            "avg_trip_wait_s": round(self.total_wait_s / self.completed, 1) if self.completed else None,
            "vehicles_left_in_network": len(self._vehicles()),
            "waiting_to_enter": sum(len(queue) for queue in self._arrivals.values()),
            "arrived_vehicles": self.total_arrivals,
            **({"withdrawn_emergency": self.withdrawn_emergency} if self.withdrawn_emergency else {}),
            **self.pedestrians.summary(),
        }
