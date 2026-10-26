"""Подключение модуля симуляции Баямана (stcs.core) к серверу.

Модель Баямана считает время целыми секундами (шаг 1 с), а сервер двигает
её маленькими шагами dt. Адаптер копит dt и выполняет шаг модели, как только
набралась целая секунда. Повторный запуск с теми же сценарием и seed даёт
тот же результат, что и stcs.core.simulation.simulate_traffic.
"""

from app.network_loader import layout
from stcs.core.simulation import TrafficSimulation
from stcs.core.traffic import generate_traffic


class BayamanEngine:
    def __init__(self, config: dict, scenario: str, seed: int, mode: str = "fixed") -> None:
        network = config["network"]
        algorithms = config.get("algorithms", {})
        sc = {**config["scenarios"][scenario], "seed": seed}
        self.mode = mode
        self.duration_s = sc["duration_minutes"] * 60
        self.sim = TrafficSimulation(
            network,
            generate_traffic(network, sc),
            duration_seconds=self.duration_s,
            scenario=sc,
            signal_plan=algorithms.get("fixed_signal_plan"),
            vehicle_model=algorithms.get("vehicle_model"),
        )
        self.roads = {r["id"]: r for r in network["roads"]}
        self.intersections = [i["id"] for i in network["intersections"]]
        self.coords = layout(network)
        self._backlog = 0.0

    # ---------- интерфейс SimulationEngine ----------
    @property
    def time(self) -> float:
        return float(min(self.sim.time, self.duration_s))

    @property
    def finished(self) -> bool:
        return self.sim.finished

    def step(self, dt: float) -> None:
        self._backlog += dt
        while self._backlog >= self.sim.step_seconds - 1e-9 and not self.sim.finished:
            self.sim.step()
            self._backlog -= self.sim.step_seconds

    def get_state(self) -> dict:
        active = [c for c in self.sim.states if not c["finished"] and c["spawn_time"] < self.sim.time]
        closed = self.sim.closed_roads()

        vehicles = []
        per_road: dict[str, list[dict]] = {}
        for car in active:
            road = self.roads[car["road_id"]]
            x1, y1, _ = self.coords[road["from"]]
            x2, y2, _ = self.coords[road["to"]]
            k = car["position_m"] / road["length_m"]
            vehicles.append({
                "id": car["id"],
                "road": car["road_id"],
                "pos_m": round(car["position_m"], 1),
                "speed_kmh": round(car["speed_mps"] * 3.6, 1),
                "waiting": car["waiting"],
                "x": round(x1 + (x2 - x1) * k, 1),
                "y": round(y1 + (y2 - y1) * k, 1),
            })
            per_road.setdefault(car["road_id"], []).append(car)

        roads = {}
        for road_id, road in self.roads.items():
            cars = per_road.get(road_id, [])
            status = "closed" if road_id in closed else road.get("status", "open")
            roads[road_id] = {
                "vehicles": len(cars),
                "stopped": sum(c["waiting"] for c in cars),
                "avg_speed_kmh": round(sum(c["speed_mps"] for c in cars) / len(cars) * 3.6, 1) if cars else None,
                "status": status,
            }

        speeds = [c["speed_mps"] for c in active]
        return {
            "time_s": self.time,
            "signals": {i: {"phase": self.sim.signal(i), "mode": self.mode} for i in self.intersections},
            "vehicles": vehicles,
            "roads": roads,
            "stats": {
                "vehicles_in_network": len(active),
                "stopped": sum(c["waiting"] for c in active),
                "avg_speed_kmh": round(sum(speeds) / len(speeds) * 3.6, 1) if speeds else 0.0,
                "completed_trips": sum(c["finished"] for c in self.sim.states),
            },
        }

    def signal_signature(self) -> tuple[tuple[str, str, str], ...]:
        return tuple(
            (intersection, str(signal.get("phase", "")), "")
            for intersection, signal in self.get_state()["signals"].items()
        )

    def summary(self) -> dict:
        history = self.sim.history
        return {
            "model_time_s": self.time,
            "vehicles_total": len(self.sim.states),
            "vehicles_spawned": sum(c["spawn_time"] < self.sim.time for c in self.sim.states),
            "completed_trips": sum(c["finished"] for c in self.sim.states),
            "avg_waiting_vehicles": round(sum(h["waiting_vehicles"] for h in history) / len(history), 2) if history else 0.0,
            "history": history,
        }
