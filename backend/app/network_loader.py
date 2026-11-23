"""Мы реальизовали загрузку и валидацию активной сети и устаревшей общей конфигурации."""

import hashlib
import json
import math
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Network, Node, Road, Role, User, utcnow
from app.security import hash_password

GRID_STEP_M = 300
GRID_SIZE = 3

_active_network_id: int | None = None


class NetworkFileError(ValueError):
    pass


def read_config(config_dir: Path | None = None) -> tuple[dict, bytes]:
    """Load the original shared config files for the Bayaman compatibility adapter."""
    from stcs.core.network import load_network
    from stcs.core.scenarios import load_scenarios

    config_dir = config_dir or settings.config_dir
    files = [config_dir / name for name in ("network.json", "scenarios.json", "algorithms.json")]
    try:
        network = load_network(files[0])
        scenarios = load_scenarios(files[1])
        algorithms = json.loads(files[2].read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise NetworkFileError(str(error)) from error

    road_ids = {road["id"] for road in network["roads"]}
    for scenario in scenarios:
        referenced_roads = [
            *scenario.get("entry_weights", {}),
            *(event["road_id"] for event in scenario.get("events", [])),
        ]
        for road_id in referenced_roads:
            if road_id not in road_ids:
                raise NetworkFileError(f"Сценарий {scenario['id']}: неизвестная дорога {road_id}")

    data = {
        "network": network,
        "scenarios": {scenario["id"]: scenario for scenario in scenarios},
        "algorithms": algorithms,
    }
    return data, b"".join(path.read_bytes() for path in files)


def layout(network: dict) -> dict[str, tuple[float, float, str | None]]:
    """Return display coordinates for the original 3x3 network format."""
    coords: dict[str, tuple[float, float, str | None]] = {}
    for item in network["intersections"]:
        index = int(item["id"][1:]) - 1
        row, column = divmod(index, GRID_SIZE)
        coords[item["id"]] = (column * GRID_STEP_M, row * GRID_STEP_M, None)

    far = (GRID_SIZE - 1) * GRID_STEP_M
    sides = {point["id"]: point["side"] for point in network["boundary_points"]}
    for road in network["roads"]:
        gate = road["from"] if road["from"] in sides else road["to"] if road["to"] in sides else None
        if gate is None or gate in coords:
            continue
        other = road["to"] if gate == road["from"] else road["from"]
        x, y, _ = coords[other]
        distance = road["length_m"]
        side = sides[gate]
        if side == "north":
            coords[gate] = (x, -distance, side)
        elif side == "south":
            coords[gate] = (x, far + distance, side)
        elif side == "west":
            coords[gate] = (-distance, y, side)
        else:
            coords[gate] = (far + distance, y, side)
    return coords


def road_kind(road: dict, gates: set[str]) -> str:
    if road["from"] in gates:
        return "entry"
    if road["to"] in gates:
        return "exit"
    return "internal"


def _number(value, label: str, *, positive: bool = False, nonnegative: bool = False) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or (positive and value <= 0)
        or (nonnegative and value < 0)
    ):
        raise NetworkFileError(f"{label}: недопустимое числовое значение")


def _validate_turns(turns: dict) -> None:
    if not isinstance(turns, dict) or set(turns) != {"straight", "left", "right"}:
        raise NetworkFileError("Нужны вероятности поворотов straight, left и right")
    for value in turns.values():
        _number(value, "Вероятность поворота", nonnegative=True)
    total = sum(turns.values())
    if abs(total - 1.0) > 1e-6:
        raise NetworkFileError(f"Сумма вероятностей поворотов = {total}, должна быть 1")


def validate_network(data: dict) -> None:
    required = ("name", "nodes", "roads", "turn_probabilities", "signal_defaults", "scenarios")
    if not isinstance(data, dict) or any(key not in data for key in required):
        raise NetworkFileError("В файле сети отсутствуют обязательные поля")
    if not isinstance(data["nodes"], list) or not isinstance(data["roads"], list):
        raise NetworkFileError("Узлы и дороги должны быть списками")
    if not isinstance(data["scenarios"], dict):
        raise NetworkFileError("Сценарии должны быть объектом")

    try:
        node_ids = [node["id"] for node in data["nodes"]]
        if any(not isinstance(node_id, str) or not node_id for node_id in node_ids):
            raise NetworkFileError("ID узлов должны быть непустыми строками")
        if len(node_ids) != len(set(node_ids)):
            raise NetworkFileError("Повторяющиеся id узлов")
        nodes = set(node_ids)
        for node in data["nodes"]:
            if node.get("type") not in ("intersection", "gate"):
                raise NetworkFileError(f"Узел {node['id']}: неизвестный тип")
            for axis in ("x", "y"):
                _number(node.get(axis), f"Узел {node['id']}: {axis}")

        road_ids = set()
        entries = set()
        for road in data["roads"]:
            road_id = road["id"]
            if not isinstance(road_id, str) or not road_id or road_id in road_ids:
                raise NetworkFileError(f"Повторяющийся или пустой id дороги {road_id}")
            road_ids.add(road_id)
            if road["from"] not in nodes or road["to"] not in nodes:
                raise NetworkFileError(f"Дорога {road_id} ссылается на несуществующий узел")
            _number(road.get("length_m"), f"Дорога {road_id}: длина", positive=True)
            _number(road.get("speed_limit_kmh"), f"Дорога {road_id}: скорость", positive=True)
            capacity = road.get("capacity_veh", int(road["length_m"] // 7))
            if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity <= 0:
                raise NetworkFileError(f"Дорога {road_id}: вместимость должна быть целым числом больше нуля")
            if road.get("status", "open") not in ("open", "slow", "closed"):
                raise NetworkFileError(f"Дорога {road_id}: недопустимое состояние {road['status']}")
            if road.get("kind") == "entry":
                entries.add(road["from"])
            if "turn_probabilities" in road:
                _validate_turns(road["turn_probabilities"])

        _validate_turns(data["turn_probabilities"])
        signals = data["signal_defaults"]
        for name in ("green_s", "yellow_s", "all_red_s"):
            _number(signals.get(name), f"Сигналы: {name}", positive=True)
        for name in ("min_green_s", "max_green_s"):
            if name in signals:
                _number(signals[name], f"Сигналы: {name}", positive=True)
        if signals.get("min_green_s", 15) > signals.get("max_green_s", 60):
            raise NetworkFileError("Минимальное время зелёного не может быть больше максимального")
        cycle = 2 * sum(signals[name] for name in ("green_s", "yellow_s", "all_red_s"))
        if "cycle_s" in signals and signals["cycle_s"] != cycle:
            raise NetworkFileError("Длительность цикла не совпадает с суммой длительностей фаз")

        for code, scenario in data["scenarios"].items():
            _number(scenario.get("duration_s", 3600), f"Сценарий {code}: длительность", positive=True)
            queued_roads = set()
            for queue in scenario.get("initial_queues", []):
                road_id = queue.get("road")
                if road_id not in road_ids or road_id in queued_roads:
                    raise NetworkFileError(f"Сценарий {code}: неизвестная или повторная дорога расстановки")
                queued_roads.add(road_id)
                road = next(road for road in data["roads"] if road["id"] == road_id)
                count = queue.get("count")
                capacity = min(road.get("capacity_veh", int(road["length_m"] // 7)), 3 * int(road["length_m"] // 7))
                if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= capacity:
                    raise NetworkFileError(f"Сценарий {code}: очередь не помещается на дороге {road_id}")
                _number(queue.get("wait_s", 0), f"Сценарий {code}: ожидание", nonnegative=True)
            for intersection, axis in scenario.get("initial_signal_axes", {}).items():
                if intersection not in {node["id"] for node in data["nodes"] if node["type"] == "intersection"} or axis not in ("NS", "EW"):
                    raise NetworkFileError(f"Сценарий {code}: некорректная начальная фаза")
            for gate, rate in scenario.get("entry_rates_veh_h", {}).items():
                if gate not in entries:
                    raise NetworkFileError(f"Сценарий {code}: неизвестный въезд {gate}")
                _number(rate, f"Сценарий {code}: интенсивность {gate}", nonnegative=True)
            for event in scenario.get("events", []):
                if event.get("road") not in road_ids:
                    raise NetworkFileError(f"Сценарий {code}: событие с неизвестной дорогой")
                _number(event.get("at_s"), f"Сценарий {code}: начало события", nonnegative=True)
                _number(event.get("duration_s"), f"Сценарий {code}: длительность события", positive=True)
                if event.get("status") not in ("open", "slow", "closed"):
                    raise NetworkFileError(f"Сценарий {code}: недопустимое состояние дороги в событии")
    except (KeyError, TypeError) as error:
        raise NetworkFileError(f"Некорректная структура сети: {error}") from error

    from app.simulation.pedestrians import PedestrianModel

    try:
        PedestrianModel(
            [node["id"] for node in data["nodes"] if node["type"] == "intersection"],
            seed=0,
            config=data.get("pedestrian_defaults"),
        )
    except (TypeError, ValueError) as error:
        raise NetworkFileError(f"Настройки пешеходов: {error}") from error


def load_network_file(db: Session, path: Path | None = None) -> Network:
    """Load the active network file and persist immutable network versions."""
    global _active_network_id
    path = path or settings.network_file
    try:
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
    except (OSError, json.JSONDecodeError) as error:
        raise NetworkFileError(f"Не удалось прочитать файл сети {path}: {error}") from error
    validate_network(data)
    checksum = hashlib.sha256(raw_bytes).hexdigest()

    existing = db.scalar(select(Network).where(Network.checksum == checksum))
    if existing:
        _active_network_id = existing.id
        return existing

    last_version = db.scalar(select(Network.version).order_by(Network.id.desc()).limit(1))
    net = Network(
        name=data["name"],
        version=data.get("version", (last_version or 0) + 1),
        checksum=checksum,
        turn_probabilities=data["turn_probabilities"],
        signal_defaults=data["signal_defaults"],
        scenarios=data["scenarios"],
        raw=data,
    )
    net.nodes = [
        Node(code=node["id"], type=node["type"], x=node["x"], y=node["y"], side=node.get("side"))
        for node in data["nodes"]
    ]
    net.roads = [
        Road(
            code=road["id"],
            from_node=road["from"],
            to_node=road["to"],
            length_m=road["length_m"],
            speed_limit_kmh=road["speed_limit_kmh"],
            capacity_veh=road.get("capacity_veh", int(road["length_m"] // 7)),
            status=road.get("status", "open"),
            kind=road.get("kind", "internal"),
        )
        for road in data["roads"]
    ]
    db.add(net)
    db.commit()
    db.refresh(net)
    _active_network_id = net.id
    return net


def get_active_network(db: Session) -> Network | None:
    if _active_network_id is not None:
        active = db.get(Network, _active_network_id)
        if active is not None:
            return active
    return db.scalar(select(Network).order_by(Network.id.desc()).limit(1))


def seed_users(db: Session) -> None:
    if db.scalar(select(User.id).limit(1)) is not None:
        return
    for username, password, role in (
        (settings.admin_username, settings.admin_password, Role.admin),
        (settings.dispatcher_username, settings.dispatcher_password, Role.dispatcher),
        (settings.analyst_username, settings.analyst_password, Role.analyst),
    ):
        db.add(User(username=username, password_hash=hash_password(password), role=role))
    db.commit()
