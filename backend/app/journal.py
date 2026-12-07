"""Журнал действий пользователей и решений алгоритмов (FR-23, этап 100 % Байаса).

Действия пользователей пишутся из API после успешной команды. Решения
алгоритмов (адаптивные фазы, досрочное окончание зелёного, этапы приоритетного
проезда) пишутся из цикла моделирования вместе с событиями управления.
Кто какие записи видит, задаёт VISIBLE_ACTIONS.
"""

import asyncio

from sqlalchemy import select

from app.db import SessionLocal
from app.models import JournalEntry, Role, User

USER = "user"
ALGORITHM = "algorithm"

# Действия пользователей по группам доступа.
AUTH_ACTIONS = {"login", "login_failed", "logout"}
SETTINGS_ACTIONS = {"signal_bounds"}
OPERATION_ACTIONS = {
    "simulation_prepare", "simulation_start", "simulation_pause", "simulation_resume",
    "simulation_reset", "simulation_speed", "corridor_confirm", "corridor_cancel",
    "manual_signal", "road_status",
}
EXPERIMENT_ACTIONS = {"series_start"}

# Решения алгоритмов из событий управления (остальные события — уведомления
# или дубли действий пользователей, они уже есть в журнале как действия).
USER_CONTROL_KINDS = {"manual", "road_status", "corridor_requested", "corridor_confirmed"}


def is_algorithm_event(event: dict) -> bool:
    """Этап приоритетного проезда, который система выполнила сама (а не по команде человека)."""
    kind = event["kind"]
    return kind.startswith("corridor_") and kind not in USER_CONTROL_KINDS


def visible_actions(role: Role) -> set[str] | None:
    """Действия пользователей, видимые роли (None — все). Решения алгоритмов видят все.

    Администратор видит всё; Диспетчер — работу с моделированием и эксперименты;
    Аналитик — только запуск экспериментов.
    """
    if role == Role.admin:
        return None
    if role == Role.dispatcher:
        return OPERATION_ACTIONS | EXPERIMENT_ACTIONS
    return set(EXPERIMENT_ACTIONS)


def record(category: str, action: str, text: str, *, user: User | str | None = None, role: str | None = None,
           run_id: int | None = None, model_time_s: float | None = None, **details) -> None:
    username = user.username if isinstance(user, User) else user
    if isinstance(user, User):
        role = user.role.value
    with SessionLocal() as db:
        db.add(JournalEntry(category=category, action=action, text=text[:500], username=username, role=role,
                            run_id=run_id, model_time_s=model_time_s, details=details))
        db.commit()


def record_many(items: list[dict]) -> None:
    if not items:
        return
    with SessionLocal() as db:
        db.add_all(JournalEntry(**{**item, "text": item["text"][:500]}) for item in items)
        db.commit()


async def arecord(category: str, action: str, text: str, **kwargs) -> None:
    await asyncio.to_thread(record, category, action, text, **kwargs)


def query(db, role: Role, *, category: str | None = None, action: str | None = None,
          username: str | None = None, run_id: int | None = None, before_id: int | None = None,
          limit: int = 100) -> list[JournalEntry]:
    stmt = select(JournalEntry).order_by(JournalEntry.id.desc())
    allowed = visible_actions(role)
    if allowed is not None:
        stmt = stmt.where((JournalEntry.category == ALGORITHM) | JournalEntry.action.in_(allowed))
    if category:
        stmt = stmt.where(JournalEntry.category == category)
    if action:
        stmt = stmt.where(JournalEntry.action == action)
    if username:
        stmt = stmt.where(JournalEntry.username == username)
    if run_id is not None:
        stmt = stmt.where(JournalEntry.run_id == run_id)
    if before_id is not None:
        stmt = stmt.where(JournalEntry.id < before_id)
    return list(db.scalars(stmt.limit(limit)))
