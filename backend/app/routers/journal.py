from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app import journal
from app.auth import get_current_user
from app.db import get_db
from app.models import User

router = APIRouter(prefix="/api", tags=["Журнал"])

ACCESS = {
    "admin": "все записи: входы, команды, изменение настроек, эксперименты и решения алгоритмов",
    "dispatcher": "команды моделирования, приоритетного проезда, ручного режима и перекрытий, эксперименты "
                  "и решения алгоритмов",
    "analyst": "решения алгоритмов и запуск экспериментов",
}


@router.get("/journal", summary="Журнал действий пользователей и решений алгоритмов (доступ по роли)")
def read_journal(
    category: str | None = Query(None, pattern="^(user|algorithm)$"),
    action: str | None = Query(None, max_length=48),
    username: str | None = Query(None, max_length=64),
    run_id: int | None = Query(None, gt=0),
    before_id: int | None = Query(None, gt=0),
    limit: int = Query(100, ge=1, le=500),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    entries = journal.query(db, user.role, category=category, action=action, username=username,
                            run_id=run_id, before_id=before_id, limit=limit)
    return {
        "access": ACCESS[user.role.value],
        "entries": [{
            "id": e.id, "created_at": e.created_at, "category": e.category, "action": e.action,
            "username": e.username, "role": e.role, "run_id": e.run_id, "model_time_s": e.model_time_s,
            "text": e.text, "details": e.details,
        } for e in entries],
    }
