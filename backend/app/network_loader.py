"""Загрузка описания дорожной сети из общих файлов настроек (config/) в базу данных.

Файлы проверяет модуль симуляции (stcs.core.network, stcs.core.scenarios),
поэтому сервер и симуляция всегда работают с одной и той же сетью.
"""

import hashlib
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Network, Node, Road, Role, User, utcnow
from app.security import hash_password
from stcs.core.network import load_network
from stcs.core.scenarios import load_scenarios

GRID_STEP_M = 300  # шаг сетки перекрёстков на схеме, м
GRID_SIZE = 3


class NetworkFileError(ValueError):
    pass


def read_config(config_dir: Path | None = None) -> tuple[dict, bytes]:
    """Читает и проверяет network.json, scenarios.json, algorithms.json.

    Возвращает данные в виде {"network", "scenarios", "algorithms"} и байты
    всех трёх файлов (для контрольной суммы версии).
    """
    config_dir = config_dir or settings.config_dir
    files = [config_dir / name for name in ("network.json", "scenarios.json", "algorithms.json")]
    try:
        network = load_network(files[0])
        scenarios = load_scenarios(files[1])
        algorithms = json.loads(files[2].read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise NetworkFileError(str(e)) from e

    road_ids = {r["id"] for r in network["roads"]}
    for sc in scenarios:
        for road_id in [*sc.get("entry_weights", {}), *(ev["road_id"] for ev in sc.get("events", []))]:
            if road_id not in road_ids:
                raise NetworkFileError(f"Сценарий {sc['id']}: неизвестная дорога {road_id}")

    data = {
        "network": network,
        "scenarios": {sc["id"]: sc for sc in scenarios},
        "algorithms": algorithms,
    }
    return data, b"".join(f.read_bytes() for f in files)


def layout(network: dict) -> dict[str, tuple[float, float, str | None]]:
    """Координаты узлов на схеме, м: x растёт на восток, y — на юг.

    Перекрёстки I1…I9 — сетка 3×3, въезды/выезды вынесены наружу
    на длину своей дороги.
    """
    coords: dict[str, tuple[float, float, str | None]] = {}
    for item in network["intersections"]:
        n = int(item["id"][1:]) - 1
        row, col = divmod(n, GRID_SIZE)
        coords[item["id"]] = (col * GRID_STEP_M, row * GRID_STEP_M, None)

    far = (GRID_SIZE - 1) * GRID_STEP_M
    sides = {p["id"]: p["side"] for p in network["boundary_points"]}
    for road in network["roads"]:
        gate = road["from"] if road["from"] in sides else road["to"] if road["to"] in sides else None
        if gate is None or gate in coords:
            continue
        other = road["to"] if gate == road["from"] else road["from"]
        x, y, _ = coords[other]
        d = road["length_m"]
        side = sides[gate]
        if side == "north":
            coords[gate] = (x, -d, side)
        elif side == "south":
            coords[gate] = (x, far + d, side)
        elif side == "west":
            coords[gate] = (-d, y, side)
        else:
            coords[gate] = (far + d, y, side)
    return coords


def road_kind(road: dict, gates: set[str]) -> str:
    if road["from"] in gates:
        return "entry"
    if road["to"] in gates:
        return "exit"
    return "internal"


def load_network_file(db: Session, config_dir: Path | None = None) -> Network:
    """Загружает сеть из config/. Если те же файлы уже загружены — возвращает существующую запись."""
    data, raw_bytes = read_config(config_dir)
    checksum = hashlib.sha256(raw_bytes).hexdigest()

    existing = db.scalar(select(Network).where(Network.checksum == checksum))
    if existing:
        # Эта версия уже есть в БД: делаем её активной, даже если позже
        # загружались другие версии файлов.
        existing.loaded_at = utcnow()
        db.commit()
        return existing

    network = data["network"]
    coords = layout(network)
    gates = {p["id"] for p in network["boundary_points"]}
    last = db.scalar(select(Network.version).order_by(Network.id.desc()).limit(1))

    net = Network(
        name="Сеть 3×3",
        version=(last or 0) + 1,
        checksum=checksum,
        turn_probabilities={r["id"]: r["turn_probabilities"] for r in network["roads"]},
        signal_defaults=data["algorithms"].get("fixed_signal_plan", {}),
        scenarios=data["scenarios"],
        raw=data,
    )
    net.nodes = [
        Node(code=code, type="gate" if code in gates else "intersection", x=x, y=y, side=side)
        for code, (x, y, side) in coords.items()
    ]
    net.roads = [
        Road(
            code=r["id"],
            from_node=r["from"],
            to_node=r["to"],
            length_m=r["length_m"],
            speed_limit_kmh=r["speed_limit_kmh"],
            capacity_veh=r["capacity_vehicles"],
            status=r["status"],
            kind=road_kind(r, gates),
        )
        for r in network["roads"]
    ]
    db.add(net)
    db.commit()
    db.refresh(net)
    return net


def get_active_network(db: Session) -> Network | None:
    """Сеть, загруженная последней (при старте сервера — из текущих файлов config/)."""
    return db.scalar(select(Network).order_by(Network.loaded_at.desc(), Network.id.desc()).limit(1))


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
