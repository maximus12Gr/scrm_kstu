"""Загрузка описания дорожной сети из файла настроек в базу данных."""

import hashlib
import json
import math
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Network, Node, Road, Role, User
from app.security import hash_password

_active_network_id: int | None = None


class NetworkFileError(ValueError):
    pass


def validate_network(data: dict) -> None:
    for key in ("name", "nodes", "roads", "turn_probabilities", "signal_defaults", "scenarios"):
        if key not in data:
            raise NetworkFileError(f"В файле сети нет поля '{key}'")

    node_ids = [n["id"] for n in data["nodes"]]
    if len(node_ids) != len(set(node_ids)):
        raise NetworkFileError("Повторяющиеся id узлов")
    nodes = set(node_ids)
    for node in data["nodes"]:
        if node.get("type") not in ("intersection", "gate"):
            raise NetworkFileError(f"Узел {node['id']}: неизвестный тип")
        for axis in ("x", "y"):
            _number(node.get(axis), f"Узел {node['id']}: {axis}")

    road_ids = set()
    for r in data["roads"]:
        if r["id"] in road_ids:
            raise NetworkFileError(f"Повторяющийся id дороги {r['id']}")
        road_ids.add(r["id"])
        if r["from"] not in nodes or r["to"] not in nodes:
            raise NetworkFileError(f"Дорога {r['id']} ссылается на несуществующий узел")
        _number(r.get("length_m"), f"Дорога {r['id']}: длина", positive=True)
        _number(r.get("speed_limit_kmh"), f"Дорога {r['id']}: скорость", positive=True)
        capacity = r.get("capacity_veh", int(r["length_m"] // 7))
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity <= 0:
            raise NetworkFileError(f"Дорога {r['id']}: вместимость должна быть целым числом больше нуля")
        if r.get("status", "open") not in ("open", "slow", "closed"):
            raise NetworkFileError(f"Дорога {r['id']}: недопустимое состояние {r['status']}")
        if "turn_probabilities" in r:
            _validate_turns(r["turn_probabilities"])

    _validate_turns(data["turn_probabilities"])
    signals = data["signal_defaults"]
    for name in ("green_s", "yellow_s", "all_red_s"):
        _number(signals.get(name), f"Сигналы: {name}", positive=True)
    cycle = 2 * sum(signals[name] for name in ("green_s", "yellow_s", "all_red_s"))
    if "cycle_s" in signals and signals["cycle_s"] != cycle:
        raise NetworkFileError("Длительность цикла не совпадает с суммой длительностей фаз")

    entries = {r["from"] for r in data["roads"] if r.get("kind") == "entry"}
    for code, sc in data["scenarios"].items():
        _number(sc.get("duration_s", 3600), f"Сценарий {code}: длительность", positive=True)
        for gate, rate in sc.get("entry_rates_veh_h", {}).items():
            if gate not in entries:
                raise NetworkFileError(f"Сценарий {code}: неизвестный въезд {gate}")
            _number(rate, f"Сценарий {code}: интенсивность {gate}", nonnegative=True)
        for event in sc.get("events", []):
            if event.get("road") not in road_ids:
                raise NetworkFileError(f"Сценарий {code}: событие с неизвестной дорогой")
            _number(event.get("at_s"), f"Сценарий {code}: начало события", nonnegative=True)
            _number(event.get("duration_s"), f"Сценарий {code}: длительность события", positive=True)
            if event.get("status") not in ("open", "slow", "closed"):
                raise NetworkFileError(f"Сценарий {code}: недопустимое состояние дороги в событии")

    # Reuse the model's validation so file loading and run creation accept the
    # same pedestrian configuration, including named per-crosswalk rates.
    from app.simulation.pedestrians import PedestrianModel

    try:
        PedestrianModel(
            [node["id"] for node in data["nodes"] if node["type"] == "intersection"],
            seed=0, config=data.get("pedestrian_defaults"),
        )
    except (TypeError, ValueError) as error:
        raise NetworkFileError(f"Настройки пешеходов: {error}") from error


def _number(value, label: str, *, positive=False, nonnegative=False) -> None:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or (positive and value <= 0)
            or (nonnegative and value < 0)):
        raise NetworkFileError(f"{label}: недопустимое числовое значение")


def _validate_turns(turns: dict) -> None:
    if set(turns) != {"straight", "left", "right"}:
        raise NetworkFileError("Нужны вероятности поворотов straight, left и right")
    for value in turns.values():
        _number(value, "Вероятность поворота", nonnegative=True)
    total = sum(turns.values())
    if abs(total - 1.0) > 1e-6:
        raise NetworkFileError(f"Сумма вероятностей поворотов = {total}, должна быть 1")


def load_network_file(db: Session, path: Path | None = None) -> Network:
    """Загружает сеть из файла. Если такой же файл уже загружен — возвращает существующую запись."""
    global _active_network_id
    path = path or settings.network_file
    raw_bytes = path.read_bytes()
    data = json.loads(raw_bytes)
    validate_network(data)
    checksum = hashlib.sha256(raw_bytes).hexdigest()

    existing = db.scalar(select(Network).where(Network.checksum == checksum))
    if existing:
        _active_network_id = existing.id
        return existing

    net = Network(
        name=data["name"],
        version=data.get("version", 1),
        checksum=checksum,
        turn_probabilities=data["turn_probabilities"],
        signal_defaults=data["signal_defaults"],
        scenarios=data["scenarios"],
        raw=data,
    )
    net.nodes = [
        Node(code=n["id"], type=n["type"], x=n["x"], y=n["y"], side=n.get("side")) for n in data["nodes"]
    ]
    net.roads = [
        Road(
            code=r["id"],
            from_node=r["from"],
            to_node=r["to"],
            length_m=r["length_m"],
            speed_limit_kmh=r["speed_limit_kmh"],
            capacity_veh=r.get("capacity_veh", int(r["length_m"] // 7)),
            status=r.get("status", "open"),
            kind=r.get("kind", "internal"),
        )
        for r in data["roads"]
    ]
    db.add(net)
    db.commit()
    db.refresh(net)
    _active_network_id = net.id
    return net


def get_active_network(db: Session) -> Network | None:
    if _active_network_id is not None:
        return db.get(Network, _active_network_id)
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
