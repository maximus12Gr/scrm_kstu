"""Модели базы данных для пользователей, дорожной сети и запусков моделирования."""
import enum
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Enum, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

JsonType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Role(str, enum.Enum):
    admin = "admin"
    dispatcher = "dispatcher"
    analyst = "analyst"


class RunStatus(str, enum.Enum):
    running = "running"
    paused = "paused"
    completed = "completed"  # дошло до конца сценария
    stopped = "stopped"  # сброшено пользователем


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(Enum(Role, name="user_role"))
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Network(Base):
    """Версия описания дорожной сети, загруженная из файла настроек."""

    __tablename__ = "networks"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    version: Mapped[int] = mapped_column(Integer)
    checksum: Mapped[str] = mapped_column(String(64), unique=True)
    turn_probabilities: Mapped[dict] = mapped_column(JsonType)
    signal_defaults: Mapped[dict] = mapped_column(JsonType)
    scenarios: Mapped[dict] = mapped_column(JsonType)
    raw: Mapped[dict] = mapped_column(JsonType)
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    nodes: Mapped[list["Node"]] = relationship(back_populates="network", cascade="all, delete-orphan")
    roads: Mapped[list["Road"]] = relationship(back_populates="network", cascade="all, delete-orphan")


class Node(Base):
    """Перекрёсток (intersection) или въезд/выезд на границе сети (gate)."""

    __tablename__ = "nodes"
    __table_args__ = (UniqueConstraint("network_id", "code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(16))
    type: Mapped[str] = mapped_column(String(16))
    x: Mapped[float] = mapped_column(Float)
    y: Mapped[float] = mapped_column(Float)
    side: Mapped[str | None] = mapped_column(String(8), nullable=True)

    network: Mapped[Network] = relationship(back_populates="nodes")


class Road(Base):
    __tablename__ = "roads"
    __table_args__ = (UniqueConstraint("network_id", "code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    from_node: Mapped[str] = mapped_column(String(16))
    to_node: Mapped[str] = mapped_column(String(16))
    length_m: Mapped[float] = mapped_column(Float)
    speed_limit_kmh: Mapped[float] = mapped_column(Float)
    capacity_veh: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="open")
    kind: Mapped[str] = mapped_column(String(16), default="internal")

    network: Mapped[Network] = relationship(back_populates="roads")


class SimulationRun(Base):
    """Один запуск моделирования."""

    __tablename__ = "simulation_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id"), index=True)
    scenario: Mapped[str] = mapped_column(String(16))
    mode: Mapped[str] = mapped_column(String(16), default="fixed")
    seed: Mapped[int] = mapped_column(Integer)
    status: Mapped[RunStatus] = mapped_column(Enum(RunStatus, name="run_status"))
    speed: Mapped[int] = mapped_column(Integer, default=1)
    model_time_s: Mapped[float] = mapped_column(Float, default=0.0)
    duration_s: Mapped[float] = mapped_column(Float)
    started_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    summary: Mapped[dict | None] = mapped_column(JsonType, nullable=True)

    states: Mapped[list["RunState"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="RunState.model_time_s"
    )


class RunState(Base):
    """Снимок состояния сети в момент модельного времени."""

    __tablename__ = "run_states"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("simulation_runs.id", ondelete="CASCADE"), index=True)
    model_time_s: Mapped[float] = mapped_column(Float)
    state: Mapped[dict] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[SimulationRun] = relationship(back_populates="states")


class TrafficEvent(Base):
    __tablename__ = "traffic_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("simulation_runs.id", ondelete="CASCADE"), index=True)
    data: Mapped[dict] = mapped_column(JsonType)


class SeriesStatus(str, enum.Enum):
    running = "running"
    completed = "completed"
    failed = "failed"  # ошибка или сервер остановлен во время серии


class ExperimentSeries(Base):
    """Серия прогонов: одна ситуация, несколько режимов и входных потоков (seed).

    Каждый прогон сохраняется отдельной записью SimulationRun, поэтому повторные
    прогоны одного сочетания не перезаписывают друг друга.
    """

    __tablename__ = "experiment_series"

    id: Mapped[int] = mapped_column(primary_key=True)
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id"), index=True)
    scenario: Mapped[str] = mapped_column(String(16))
    modes: Mapped[list] = mapped_column(JsonType)
    seeds: Mapped[list] = mapped_column(JsonType)
    duration_s: Mapped[float] = mapped_column(Float)
    status: Mapped[SeriesStatus] = mapped_column(Enum(SeriesStatus, name="series_status"))
    run_ids: Mapped[list] = mapped_column(JsonType, default=list)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class JournalEntry(Base):
    """Журнал (ТЗ FR-23, этап 100 %): действия пользователей и решения алгоритмов управления."""

    __tablename__ = "journal"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    category: Mapped[str] = mapped_column(String(16), index=True)  # user | algorithm
    action: Mapped[str] = mapped_column(String(48), index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    role: Mapped[str | None] = mapped_column(String(16), nullable=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    model_time_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    text: Mapped[str] = mapped_column(String(500))
    details: Mapped[dict] = mapped_column(JsonType, default=dict)
