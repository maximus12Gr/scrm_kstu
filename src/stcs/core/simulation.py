"""Deterministic, single-lane traffic simulation for the 3x3 network."""

import random

from stcs.core.routing import choose_next_road, get_direction
from stcs.core.signals import DEFAULT_SIGNAL_PLAN, get_signal


DEFAULT_VEHICLE_MODEL = {"safe_distance_m": 10.0, "acceleration_mps2": 2.0}


def road_axis(road, boundary_sides):
    """Return NS or EW based on the road's actual grid geometry."""
    direction = get_direction(road["from"], road["to"], boundary_sides)
    if direction is None:
        raise ValueError(f"Cannot determine direction for road {road['id']}")
    return "NS" if direction in ("NORTH", "SOUTH") else "EW"


def _closed_roads_at(network, events, time_seconds):
    closed = {
        road["id"] for road in network["roads"]
        if road.get("status", "open") == "closed"
    }
    for event in events:
        start = event["start_minute"] * 60
        end = start + event["duration_minutes"] * 60
        if start <= time_seconds < end:
            closed.add(event["road_id"])
    return closed


class TrafficSimulation:
    """Fixed-signal model that advances one step at a time.

    simulate_traffic() runs it to the end in one call; the server calls
    step() by itself to show the traffic live.
    """

    def __init__(
        self,
        network,
        vehicles,
        duration_seconds,
        step_seconds=1,
        scenario=None,
        signal_plan=None,
        vehicle_model=None,
        sample_interval_seconds=10,
    ):
        if not isinstance(duration_seconds, int) or isinstance(duration_seconds, bool) or duration_seconds < 0:
            raise ValueError("duration_seconds must be a non-negative integer")
        if not isinstance(step_seconds, int) or isinstance(step_seconds, bool) or step_seconds <= 0:
            raise ValueError("step_seconds must be a positive integer")
        if not isinstance(sample_interval_seconds, int) or isinstance(sample_interval_seconds, bool) or sample_interval_seconds <= 0:
            raise ValueError("sample_interval_seconds must be a positive integer")

        self.network = network
        self.duration_seconds = duration_seconds
        self.step_seconds = step_seconds
        self.sample_interval_seconds = sample_interval_seconds
        self.signal_plan = {**DEFAULT_SIGNAL_PLAN, **(signal_plan or {})}
        vehicle_model = {**DEFAULT_VEHICLE_MODEL, **(vehicle_model or {})}
        self.safe_distance = vehicle_model["safe_distance_m"]
        self.acceleration = vehicle_model["acceleration_mps2"]
        if self.safe_distance <= 0 or self.acceleration <= 0:
            raise ValueError("Vehicle distance and acceleration settings must be positive")

        self.roads = {road["id"]: road for road in network["roads"]}
        self.boundary_sides = {point["id"]: point["side"] for point in network["boundary_points"]}
        self.outgoing = {}
        for road in network["roads"]:
            self.outgoing.setdefault(road["from"], []).append(road)

        scenario = scenario or {}
        self.events = scenario.get("events", [])
        for event in self.events:
            if event.get("road_id") not in self.roads:
                raise ValueError(f"Event references unknown road: {event.get('road_id')}")

        seed = scenario.get("seed", 0)
        seen_vehicle_ids = set()
        self.states = []
        for vehicle in vehicles:
            vehicle_id = vehicle.get("id")
            road_id = vehicle.get("road_id")
            spawn_time = vehicle.get("spawn_time")
            if vehicle_id in seen_vehicle_ids or not isinstance(vehicle_id, str):
                raise ValueError("Vehicle IDs must be unique strings")
            if road_id not in self.roads:
                raise ValueError(f"Unknown road: {road_id}")
            if not isinstance(spawn_time, int) or isinstance(spawn_time, bool) or spawn_time < 0:
                raise ValueError(f"Vehicle {vehicle_id} has an invalid spawn_time")
            seen_vehicle_ids.add(vehicle_id)
            self.states.append({
                "id": vehicle_id,
                "road_id": road_id,
                "position_m": 0.0,
                "speed_mps": 0.0,
                "spawn_time": spawn_time,
                "finished": False,
                "route": [road_id],
                "waiting": False,
                "next_road_id": None,
                "rng": random.Random(f"{seed}:{vehicle_id}"),
            })
        self.states.sort(key=lambda car: (car["spawn_time"], car["id"]))

        self.history = []
        # Model time of the next step; the last processed step is time - step_seconds.
        self.time = 0

    @property
    def finished(self):
        return self.time > self.duration_seconds

    def closed_roads(self, time_seconds=None):
        if time_seconds is None:
            time_seconds = max(0, self.time - self.step_seconds)
        return _closed_roads_at(self.network, self.events, time_seconds)

    def signal(self, intersection_id, time_seconds=None):
        if time_seconds is None:
            time_seconds = max(0, self.time - self.step_seconds)
        return get_signal(intersection_id, time_seconds, **self.signal_plan)

    def step(self):
        """Process one step at model time self.time."""
        if self.finished:
            return
        current_time = self.time
        roads = self.roads
        boundary_sides = self.boundary_sides
        outgoing = self.outgoing
        safe_distance = self.safe_distance
        acceleration = self.acceleration
        step_seconds = self.step_seconds
        states = self.states

        active = [
            car for car in states
            if not car["finished"] and car["spawn_time"] <= current_time
        ]
        positions_at_start = {}
        groups = {}
        for car in active:
            groups.setdefault(car["road_id"], []).append(car)
            positions_at_start.setdefault(car["road_id"], []).append(car["position_m"])
        for positions in positions_at_start.values():
            positions.sort()
        reserved_positions = {
            road_id: list(positions)
            for road_id, positions in positions_at_start.items()
        }

        closed_roads = _closed_roads_at(self.network, self.events, current_time)
        for road_id, road_cars in groups.items():
            road_cars.sort(key=lambda car: (-car["position_m"], car["id"]))
            leader_position = None
            for car in road_cars:
                road = roads[car["road_id"]]
                old_position = car["position_m"]
                car["waiting"] = False
                max_speed = road["speed_limit_kmh"] / 3.6
                if road.get("status") == "slow":
                    max_speed *= 0.5
                new_speed = min(max_speed, car["speed_mps"] + acceleration * step_seconds)
                movement = (car["speed_mps"] + new_speed) * 0.5 * step_seconds

                if leader_position is not None:
                    allowed_gap = max(0.0, leader_position - old_position - safe_distance)
                    if allowed_gap < movement:
                        movement = allowed_gap
                        new_speed = min(new_speed, movement / step_seconds)

                destination = road["to"]
                remaining = road["length_m"] - old_position

                if destination in boundary_sides:
                    if movement >= remaining:
                        car["position_m"] = road["length_m"]
                        car["speed_mps"] = new_speed
                        car["finished"] = True
                        leader_position = max(leader_position or 0.0, car["position_m"])
                    else:
                        car["position_m"] = old_position + movement
                        car["speed_mps"] = new_speed if movement > 0 else 0.0
                        leader_position = car["position_m"]
                    continue

                available_roads = [
                    candidate for candidate in outgoing.get(destination, [])
                    if candidate["id"] not in closed_roads
                ]
                next_road = roads.get(car["next_road_id"])
                if next_road is None or next_road["id"] in closed_roads:
                    car["next_road_id"] = None
                    next_road = choose_next_road(
                        road, available_roads, car["rng"], boundary_sides
                    )
                    if next_road is not None:
                        car["next_road_id"] = next_road["id"]

                axis = road_axis(road, boundary_sides)
                signal = get_signal(destination, current_time, **self.signal_plan)
                has_green = signal == f"{axis}_GREEN"
                next_lane_positions = reserved_positions.get(
                    next_road["id"], []
                ) if next_road is not None else []
                entry_position = max(0.0, movement - remaining)
                lane_clear = (
                    next_road is not None
                    and len(next_lane_positions) < next_road["capacity_vehicles"]
                    and (
                        not next_lane_positions
                        or next_lane_positions[0] - entry_position >= safe_distance
                    )
                )
                next_road_open = next_road is not None and next_road["id"] not in closed_roads

                if movement >= remaining and has_green and next_road_open and lane_clear:
                    leftover = movement - remaining
                    car["road_id"] = next_road["id"]
                    car["position_m"] = min(leftover, next_road["length_m"])
                    car["route"].append(next_road["id"])
                    car["next_road_id"] = None
                    car["speed_mps"] = new_speed
                    reserved_positions.setdefault(next_road["id"], []).append(car["position_m"])
                    reserved_positions[next_road["id"]].sort()
                    # Preserve room for following cars on this road this tick.
                    leader_position = road["length_m"]
                else:
                    stop_position = max(0.0, road["length_m"] - safe_distance)
                    target_position = min(old_position + movement, stop_position)
                    car["position_m"] = target_position
                    if movement == 0 or (target_position < old_position + movement and not (has_green and next_road_open and lane_clear)):
                        car["speed_mps"] = 0.0
                    else:
                        car["speed_mps"] = new_speed
                    car["waiting"] = (
                        not has_green or not next_road_open or not lane_clear
                    ) and car["position_m"] >= stop_position
                    leader_position = car["position_m"]

        if current_time % self.sample_interval_seconds == 0 or current_time == self.duration_seconds:
            current_active = [
                car for car in states
                if car["spawn_time"] <= current_time and not car["finished"]
            ]
            self.history.append({
                "time": current_time,
                "active_vehicles": len(current_active),
                "waiting_vehicles": sum(car["waiting"] for car in current_active),
                "finished_vehicles": sum(car["finished"] for car in states),
            })

        self.time += step_seconds

    def result(self):
        states = [
            {key: value for key, value in car.items() if key not in ("rng", "next_road_id")}
            for car in self.states
        ]
        return {
            "duration_seconds": self.duration_seconds,
            "vehicles_total": len(states),
            "vehicles_finished": sum(car["finished"] for car in states),
            "history": self.history,
            "vehicles": states,
        }


def simulate_traffic(
    network,
    vehicles,
    duration_seconds,
    step_seconds=1,
    scenario=None,
    signal_plan=None,
    vehicle_model=None,
    sample_interval_seconds=10,
):
    """Run the fixed-signal model and return sampled totals and final vehicles."""
    simulation = TrafficSimulation(
        network,
        vehicles,
        duration_seconds,
        step_seconds=step_seconds,
        scenario=scenario,
        signal_plan=signal_plan,
        vehicle_model=vehicle_model,
        sample_interval_seconds=sample_interval_seconds,
    )
    while not simulation.finished:
        simulation.step()
    return simulation.result()
