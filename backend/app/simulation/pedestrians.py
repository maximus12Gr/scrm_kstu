"""Очереди и переходы для пешеходов с заданными точками старта,
 управляемые временем модели и сигналами."""

import math
import random
from dataclasses import dataclass

PEDESTRIAN_DEFAULTS = {
    "enabled": True,
    "initial_waiting": 2,
    "arrival_rate_ped_h": 120,
    "walking_speed_m_s": 1.4,
    "crossing_length_m": 14,
    "clearance_buffer_s": 2,
    "arrival_rates_ped_h": {},
}


@dataclass
class Pedestrian:
    id: str
    crosswalk_id: str
    direction: int
    arrived_at: float
    started_at: float | None = None


class PedestrianModel:
    """Четыре пешеходных перехода на каждом узле с независимыми потоками пешеходов.

Пешеходы переходят восточные/западные направления,
когда горит зелёный для движения с севера на юг, и северные/южные направления,
 когда зелёный для движения с востока на запад. Поздние приходящие ждут
 следующего зелёного: никто не начинает переход без достаточного времени,
   чтобы закончить до окончания зелёного.
    """

    def __init__(self, intersections: list[str], seed: int, config: dict | None = None):
        self.config = {**PEDESTRIAN_DEFAULTS, **(config or {})}
        self.enabled = self.config["enabled"]
        self.initial_waiting = self.config["initial_waiting"]
        self._validate()
        self.length = float(self.config["crossing_length_m"])
        self.speed = float(self.config["walking_speed_m_s"])
        self.buffer = float(self.config["clearance_buffer_s"])
        self.crossing_time = self.length / self.speed
        self._blocked_crosswalks: set[str] = set()
        self.crosswalks = {
            f"{intersection}-{side}": {
                "id": f"{intersection}-{side}", "intersection": intersection,
                "side": side, "axis": "EW" if side in ("N", "S") else "NS",
            }
            for intersection in intersections for side in ("N", "E", "S", "W")
        }
        overrides = self.config["arrival_rates_ped_h"]
        if set(overrides) - self.crosswalks.keys():
            raise ValueError("Неизвестный переход в интенсивности пешеходного потока")
        self.rates = {key: float(overrides.get(key, self.config["arrival_rate_ped_h"])) / 3600
                      for key in self.crosswalks}
        self._arrival_rng = {key: random.Random(f"{seed}:pedestrians:arrivals:{key}") for key in self.crosswalks}
        self._direction_rng = {key: random.Random(f"{seed}:pedestrians:direction:{key}") for key in self.crosswalks}
        self._counter = {key: 0 for key in self.crosswalks}
        self.waiting: dict[str, list[Pedestrian]] = {key: [] for key in self.crosswalks}
        self.crossing: dict[str, list[Pedestrian]] = {key: [] for key in self.crosswalks}
        self._next_arrival = {
            key: self._arrival_rng[key].expovariate(rate) if rate > 0 and self.enabled else math.inf
            for key, rate in self.rates.items()
        }
        self.completed = 0
        self.total_arrived = 0
        self.total_wait_s = 0.0
        self.time = 0.0
        if self.enabled:
            for key in self.crosswalks:
                for index in range(self.initial_waiting):
                    # Show a waiting person on both pavements initially.
                    self._arrive(key, 0.0, direction=1 if index % 2 == 0 else -1)

    def _validate(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError("pedestrian_defaults.enabled должен быть true или false")
        if isinstance(self.initial_waiting, bool) or not isinstance(self.initial_waiting, int) or self.initial_waiting < 0:
            raise ValueError("Начальное число пешеходов должно быть целым неотрицательным числом")
        for key, positive in (("walking_speed_m_s", True), ("crossing_length_m", True),
                              ("clearance_buffer_s", False), ("arrival_rate_ped_h", False)):
            value = self.config[key]
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value < 0 or (positive and value == 0)):
                raise ValueError(f"Недопустимый параметр pedestrian_defaults.{key}")
        if not isinstance(self.config["arrival_rates_ped_h"], dict):
            raise ValueError("arrival_rates_ped_h должен содержать интенсивности по переходам")
        for value in self.config["arrival_rates_ped_h"].values():
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value < 0):
                raise ValueError("Интенсивность пешеходного потока должна быть неотрицательной")

    def _arrive(self, key: str, at: float, direction: int | None = None) -> Pedestrian:
        self._counter[key] += 1
        person = Pedestrian(
            id=f"ped-{key}-{self._counter[key]}", crosswalk_id=key,
            direction=direction if direction is not None else self._direction_rng[key].choice((-1, 1)),
            arrived_at=at,
        )
        self.waiting[key].append(person)
        self.total_arrived += 1
        return person

    def crossing_signal(self, key: str, signals: dict) -> str:
        crossing = self.crosswalks[key]
        signal = signals[crossing["intersection"]]
        axis = crossing["axis"].lower()
        if not self.enabled or signal.get("pedestrian_hold") or signal[axis] != "green":
            return "stop"
        if key in self._blocked_crosswalks:
            return "clearance"
        return "walk" if signal["remaining_s"] >= self.crossing_time + self.buffer - 1e-8 else "clearance"

    def begin_step(self, now: float, signals: dict, blocked_crosswalks: set[str] | None = None) -> None:
        self.time = now
        self._blocked_crosswalks = blocked_crosswalks or set()
        if not self.enabled:
            return
        for key, rate in self.rates.items():
            while self._next_arrival[key] <= now + 1e-9:
                self._arrive(key, self._next_arrival[key])
                self._next_arrival[key] += self._arrival_rng[key].expovariate(rate)
            if self.crossing_signal(key, signals) == "walk":
                for person in self.waiting[key]:
                    person.started_at = now
                self.crossing[key].extend(self.waiting[key])
                self.waiting[key].clear()

    def finish_step(self, now: float) -> None:
        self.time = now
        for key, people in self.crossing.items():
            remaining = []
            for person in people:
                if now - person.started_at >= self.crossing_time - 1e-8:
                    self.completed += 1
                    self.total_wait_s += max(0.0, person.started_at - person.arrived_at)
                else:
                    remaining.append(person)
            self.crossing[key] = remaining

    def blocks_turn(self, intersection: str, outgoing_heading: str) -> bool:
        return bool(self.crossing.get(f"{intersection}-{outgoing_heading}"))

    def stats(self) -> dict:
        return {
            "pedestrians_waiting": sum(map(len, self.waiting.values())),
            "pedestrians_crossing": sum(map(len, self.crossing.values())),
            "pedestrians_completed": self.completed,
        }

    def summary(self) -> dict:
        return {
            **self.stats(), "pedestrians_arrived": self.total_arrived,
            "pedestrian_avg_wait_s": round(self.total_wait_s / self.completed, 2) if self.completed else None,
        }

    def state(self, signals: dict, now: float) -> dict:
        crossings, pedestrians = [], []
        for key, crossing in self.crosswalks.items():
            crossings.append({
                **crossing, "signal": self.crossing_signal(key, signals),
                "waiting": len(self.waiting[key]), "crossing": len(self.crossing[key]),
            })
            for status, people in (("waiting", self.waiting[key]), ("crossing", self.crossing[key])):
                for person in people:
                    progress = 0.0 if person.started_at is None else min(1.0, max(0.0, (now - person.started_at) / self.crossing_time))
                    waited_until = now if person.started_at is None else person.started_at
                    pedestrians.append({
                        "id": person.id, "crosswalk_id": key, "intersection": crossing["intersection"],
                        "side": crossing["side"], "direction": person.direction, "status": status,
                        "progress": round(progress, 4), "wait_s": round(max(0.0, waited_until - person.arrived_at), 2),
                    })
        return {"crosswalks": crossings, "pedestrians": pedestrians}
