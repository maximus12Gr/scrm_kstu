"""Signal overrides and a route-bound emergency vehicle in the offline model."""
from dataclasses import dataclass
from uuid import uuid4


PRIORITY_APPROACH_BUFFER_S = 2.0


@dataclass
class Override:
    owner: str
    target: str
    axis: str | None
    stage: str
    until: float
    heading: str | None = None
    outgoing: str | None = None
    yellow_movements: frozenset[tuple[str, str | None]] = frozenset()


class TrafficControls:
    def __init__(self, engine):
        self.engine = engine
        self.overrides: dict[str, Override] = {}
        self.corridor: dict | None = None
        self.cooldowns: dict[str, float] = {}
        self.events: list[dict] = []
        self.active_warnings: set[tuple[str, str]] = set()
        self.next_observation = 0

    def emit(self, kind, text, *, node=None, level="info", **details):
        self.events.append({"kind": kind, "text": text, "intersectionId": node, "level": level,
                            "time_s": self.engine.time, "details": details})

    def change(self, node, target, owner, heading=None, outgoing=None):
        now = self.engine.time
        old = self.overrides.get(node)
        if old and old.owner != owner:
            raise ValueError("Перекрёсток занят другим режимом управления.")
        if old and old.stage in ("yellow", "clearance"):
            old.target, old.heading, old.outgoing = target, heading, outgoing
            return
        signal = self.engine._phase_signal(node)
        axis = next((axis for axis in ("NS", "EW") if signal[axis.lower()] != "red"), None)
        yellow = self.engine.yellow if axis else 0
        yellow_movements = frozenset(
            (direction, road) for direction in ("N", "E", "S", "W")
            for road in self.engine._movement_roads(node, direction).values()
            if self.engine._light_for(node, direction, road) in ("green", "yellow")
        ) if axis else frozenset()
        self.overrides[node] = Override(owner, target, axis, "yellow" if axis else "clearance",
                                        now + (yellow or self.engine.all_red), heading, outgoing,
                                        yellow_movements)

    def phase(self, node, base):
        control = self.overrides.get(node)
        if not control:
            return base
        priority_passage = control.owner == "priority" and control.stage == "hold"
        color = "red" if priority_passage else {"yellow": "yellow", "hold": "green"}.get(control.stage, "red")
        axis = control.axis if control.stage != "hold" else control.target
        ns = color if axis == "NS" else "red"
        ew = color if axis == "EW" else "red"
        return {**base, "phase": axis if (ns, ew) != ("red", "red") else "ALL_RED",
                "ns": ns, "ew": ew, "lights": {"NS": ns, "EW": ew},
                "mode": control.owner, "remaining_s": max(0, round(control.until - self.engine.time, 3)),
                "control_target": control.target, "control_stage": control.stage,
                "pedestrian_hold": True, "priority_passage": priority_passage}

    def movement(self, node, heading, outgoing):
        control = self.overrides[node]
        if control.stage == "yellow":
            return "yellow" if (heading, outgoing) in control.yellow_movements else "red"
        signal = self.phase(node, {})
        return signal["ns" if heading in ("N", "S") else "ew"]

    def junction_clear(self, node):
        return not self.engine.junction_transits(node) and not any(
            self.engine.pedestrians.crossing[f"{node}-{side}"] for side in ("N", "E", "S", "W")
        )

    def permits_emergency(self, vehicle, road, outgoing):
        control = self.overrides.get(road.to)
        corridor = self.corridor
        return bool(
            corridor and corridor["status"] == "active" and corridor["vehicle_id"] == vehicle.id
            and control and control.owner == "priority" and control.stage == "hold"
            and control.heading == road.heading and control.outgoing == outgoing
            and self.engine.time < control.until
            and self.engine.roads[outgoing].status != "closed"
            and self.junction_clear(road.to)
        )

    def manual(self, node, target, user):
        if node not in self.engine.intersections:
            raise ValueError("Перекрёсток не найден.")
        old = self.overrides.get(node)
        if target == "auto" and not old:
            return
        if old and old.owner != "manual":
            raise ValueError("На перекрёстке работает приоритетный проезд.")
        if old and old.target == target:
            return
        if self.corridor and self.corridor["status"] == "active" and node in self.corridor["nodes"]:
            raise ValueError("Перекрёсток входит в действующий коридор.")
        self.change(node, target, "manual")
        label = {"NS": "зелёный Север–Юг", "EW": "зелёный Восток–Запад",
                 "red": "все красные", "auto": "автоматическое управление"}[target]
        self.emit("manual", f"{node}: выбрано {label}.", node=node, target=target, user=user)

    def start_corridor(self, nodes, user):
        if self.corridor and self.corridor["status"] == "active":
            raise ValueError("Уже выполняется приоритетный проезд.")
        if any(control.owner == "priority" for control in self.overrides.values()):
            raise ValueError("Светофоры восстанавливают обычный режим.")
        if len(nodes) < 2 or len(nodes) != len(set(nodes)) or any(n not in self.engine.intersections for n in nodes):
            raise ValueError("Укажите маршрут по разным перекрёсткам.")
        by_pair = {(r.frm, r.to): r for r in self.engine.roads.values()}
        route = [by_pair.get(pair) for pair in zip(nodes, nodes[1:])]
        if any(road is None or road.status == "closed" for road in route):
            raise ValueError("Маршрут изменился или содержит закрытую дорогу. Пересчитайте его.")
        if any(node in self.overrides or self.cooldowns.get(node, 0) > self.engine.time for node in nodes[1:-1]):
            raise ValueError("На маршруте есть ручной режим или действует пауза между приоритетными проездами.")
        self.corridor = {"id": uuid4().hex, "nodes": list(nodes), "roads": [r.id for r in route],
                         "vehicle_id": None, "status": "active", "stage": "departure",
                         "started_s": self.engine.time, "user": user, "served": []}
        self.emit("corridor_requested", "Выбран маршрут спецтранспорта.", node=nodes[0],
                  corridor_id=self.corridor["id"], nodes=nodes, user=user)
        self.emit("corridor_confirmed", "Приоритетный проезд подтверждён.", node=nodes[0],
                  corridor_id=self.corridor["id"], nodes=nodes, user=user)
        return self.corridor

    def end_corridor(self, status, reason, user=None):
        corridor = self.corridor
        if not corridor or corridor["status"] != "active":
            return
        corridor.update(status=status, stage=status, finished_s=self.engine.time, reason=reason)
        if status == "cancelled":
            self.engine.withdraw_emergency(corridor["vehicle_id"])
        for node, control in list(self.overrides.items()):
            if control.owner == "priority" and control.target != "auto":
                self.release_priority(node)
        node = corridor["nodes"][-1] if status == "completed" else corridor.get("intersection", corridor["nodes"][0])
        self.emit(f"corridor_{status}", reason, node=node, level="info" if status == "completed" else "warn",
                  corridor_id=corridor["id"], user=user or corridor["user"], nodes=corridor["nodes"])

    def release_priority(self, node):
        self.cooldowns[node] = self.engine.time + 60
        self.change(node, "auto", "priority")
        self.emit("corridor_recovery", f"{node}: восстановление обычных фаз.", node=node,
                  corridor_id=self.corridor["id"])

    def update_signals(self):
        now = self.engine.time
        for node, control in list(self.overrides.items()):
            if control.stage in ("hold", "red") or control.until > now + 1e-9:
                continue
            if control.stage == "yellow":
                control.stage, control.until = "clearance", now + self.engine.all_red
                continue
            if not self.junction_clear(node):
                continue
            if control.target == "auto":
                del self.overrides[node]
                if control.owner == "priority":
                    self.emit("corridor_restored", f"{node}: обычные фазы восстановлены.", node=node)
            else:
                control.stage = "red" if control.target == "red" else "hold"
                control.until = now
                if control.owner == "priority":
                    control.until = now + 25
                    self.emit("corridor_open", f"{node}: открыт проезд спецтранспорта. Остальные машины уступают.", node=node,
                              corridor_id=self.corridor["id"])

    def prepare_approach(self, road, next_road, vehicle):
        node = road.to
        corridor = self.corridor
        if (not corridor or corridor["status"] != "active" or node in self.overrides
                or self.cooldowns.get(node, 0) > self.engine.time):
            return
        distance = road.length - vehicle.pos
        limit = road.vmax * (0.5 if road.status == "slow" else 1.0)
        # Time at the speed limit is a lower bound on arrival, even if the
        # ambulance is accelerating or a queue makes it arrive later.
        earliest_arrival_s = distance / limit
        clearance_s = self.approach_clearance(node)
        if earliest_arrival_s > clearance_s + PRIORITY_APPROACH_BUFFER_S:
            return
        corridor.update(intersection=node, stage="approach")
        if node not in corridor["served"]:
            corridor["served"].append(node)
        self.change(node, "NS" if road.heading in ("N", "S") else "EW",
                    "priority", road.heading, next_road)
        self.emit("corridor_approach", f"{node}: подготовка приоритетного проезда.", node=node,
                  corridor_id=corridor["id"], earliest_arrival_s=round(earliest_arrival_s, 2),
                  clearance_s=round(clearance_s, 2))

    def approach_clearance(self, node):
        engine = self.engine
        signal = engine._phase_signal(node)
        transition = engine.all_red
        if signal["phase"] != "ALL_RED":
            transition += engine.yellow
        for transit in engine.junction_transits(node):
            transition = max(transition, transit.started_at + transit.duration - engine.time)

        pedestrians = engine.pedestrians
        if not pedestrians.enabled:
            return transition
        for side in ("N", "E", "S", "W"):
            for person in pedestrians.crossing[f"{node}-{side}"]:
                transition = max(transition, person.started_at + pedestrians.crossing_time - engine.time)
        # Reserve a full crossing while the current green can still admit new
        # walkers. Otherwise a last-second arrival could delay the ambulance.
        can_start_crossing = "green" in signal["lights"].values() and (
            signal["remaining_s"] >= pedestrians.crossing_time + pedestrians.buffer
        )
        if can_start_crossing:
            transition = max(transition, pedestrians.crossing_time)
        return transition

    def tick_corridor(self):
        corridor = self.corridor
        if not corridor or corridor["status"] != "active":
            return
        if self.engine.time - corridor["started_s"] >= 900:
            self.end_corridor("cancelled", "Коридор завершён по лимиту времени без прибытия.")
            return
        for node, control in list(self.overrides.items()):
            if control.owner != "priority" or control.stage != "hold":
                continue
            if any(transit.vehicle.emergency for transit in self.engine.junction_transits(node)):
                continue
            opposing = "EW" if control.target == "NS" else "NS"
            adverse = (self.engine._direction_metrics(node, opposing)[0] > 25
                       or self.engine._outgoing_occupancy(control.outgoing) > 0.8)
            if adverse:
                shortened_until = min(control.until, self.engine.time + 10)
                if shortened_until < control.until - 1e-9:
                    control.until = shortened_until
                    self.emit("corridor_limited", f"{node}: приоритет сокращён из-за нагрузки.", node=node,
                              level="warn", corridor_id=corridor["id"])
            if self.engine.time >= control.until - 1e-9:
                self.release_priority(node)

    def observe(self):
        if self.engine.time < self.next_observation:
            return
        self.next_observation = int(self.engine.time) + 1
        active = set()
        for road in self.engine.roads.values():
            node = road.to if road.to in self.engine.intersections else road.frm
            queue = sum(car.stopped for car in self.engine.on_road[road.id])
            ratio = queue / road.capacity
            label = f"{road.frm} → {road.to}"
            for kind, condition, message in (
                ("closed", road.status == "closed", f"Дорога {label} закрыта."),
                ("long_queue", queue >= (20 if (road.id, "long_queue") in self.active_warnings else 25),
                 f"Длинная очередь на дороге {label}: {queue} авто."),
                ("congestion", ratio > (0.5 if (road.id, "congestion") in self.active_warnings else 0.6),
                 f"Затор на дороге {label}: {queue} из {road.capacity} мест."),
            ):
                if condition:
                    key = (road.id, kind)
                    active.add(key)
                    if key not in self.active_warnings:
                        self.emit(kind, message, node=node, level="warn", road=road.id, queue=queue)
        self.active_warnings = active
