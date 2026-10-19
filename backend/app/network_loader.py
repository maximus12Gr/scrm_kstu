"""Загрузка описания дорожной сети из файла настроек в базу данных."""

import hashlib
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Network, Node, Road, Role, User
from app.security import hash_password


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

    road_ids = set()
    for r in data["roads"]:
        if r["id"] in road_ids:
            raise NetworkFileError(f"Повторяющийся id дороги {r['id']}")
        road_ids.add(r["id"])
        if r["from"] not in nodes or r["to"] not in nodes:
            raise NetworkFileError(f"Дорога {r['id']} ссылается на несуществующий узел")
        if r["length_m"] <= 0 or r["speed_limit_kmh"] <= 0:
            raise NetworkFileError(f"Дорога {r['id']}: длина и скорость должны быть больше нуля")
        if r.get("status", "open") not in ("open", "slow", "closed"):
            raise NetworkFileError(f"Дорога {r['id']}: недопустимое состояние {r['status']}")

    total = sum(data["turn_probabilities"].values())
    if abs(total - 1.0) > 1e-6:
        raise NetworkFileError(f"Сумма вероятностей поворотов = {total}, должна быть 1")

    for code, sc in data["scenarios"].items():
        for gate in sc.get("entry_rates_veh_h", {}):
            if gate not in nodes:
                raise NetworkFileError(f"Сценарий {code}: неизвестный въезд {gate}")


def load_network_file(db: Session, path: Path | None = None) -> Network:
    """Загружает сеть из файла. Если такой же файл уже загружен — возвращает существующую запись."""
    path = path or settings.network_file
    raw_bytes = path.read_bytes()
    data = json.loads(raw_bytes)
    validate_network(data)
    checksum = hashlib.sha256(raw_bytes).hexdigest()

    existing = db.scalar(select(Network).where(Network.checksum == checksum))
    if existing:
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
    return net


def get_active_network(db: Session) -> Network | None:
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
