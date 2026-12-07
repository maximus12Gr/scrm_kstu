from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import journal
from app.auth import get_current_user, require_roles
from app.db import get_db
from app.models import Network, Role, User
from app.network_loader import get_active_network
from app.schemas import NetworkOut, ScenarioOut, SignalBoundsRequest
from app.simulation.manager import manager
from app.simulation.green_wave import available_corridors

router = APIRouter(prefix="/api", tags=["Сеть"])


@router.get("/network", response_model=NetworkOut, summary="Текущая дорожная сеть")
def network(_: User = Depends(get_current_user), db: Session = Depends(get_db)):
    net = get_active_network(db)
    if not net:
        raise HTTPException(404, "Сеть не загружена")
    return net


@router.get("/scenarios", response_model=list[ScenarioOut], summary="Дорожные ситуации")
def scenarios(_: User = Depends(get_current_user), db: Session = Depends(get_db)):
    net = get_active_network(db)
    if not net:
        raise HTTPException(404, "Сеть не загружена")
    return [
        ScenarioOut(
            code=code,
            name=sc["name"],
            duration_s=sc.get("duration_s", sc.get("duration_minutes", 60) * 60),
            description=sc.get("description", ""),
            demo=bool(sc.get("initial_queues")),
        )
        for code, sc in net.scenarios.items()
    ]


def _signal_bounds(net: Network) -> dict:
    defaults = net.signal_defaults
    return {
        "min_green_s": float(defaults.get("min_green_s", 15)),
        "max_green_s": float(defaults.get("max_green_s", 60)),
    }


@router.get("/green-wave/corridors", summary="Главные улицы и направления зелёной волны")
def green_wave_corridors(_: User = Depends(get_current_user), db: Session = Depends(get_db)):
    net = get_active_network(db)
    if not net:
        raise HTTPException(404, "Сеть не загружена")
    return available_corridors(net.raw)


@router.get("/settings/signals", summary="Пределы длительности зелёного сигнала")
def signal_settings(_: User = Depends(get_current_user), db: Session = Depends(get_db)):
    net = get_active_network(db)
    if not net:
        raise HTTPException(404, "Сеть не загружена")
    return _signal_bounds(net)


@router.put("/settings/signals", summary="Изменить пределы зелёного (только администратор)")
async def update_signal_settings(
    req: SignalBoundsRequest,
    user: User = Depends(require_roles(Role.admin)),
    db: Session = Depends(get_db),
):
    net = get_active_network(db)
    if not net:
        raise HTTPException(404, "Сеть не загружена")
    defaults = {**net.signal_defaults, "min_green_s": req.min_green_s, "max_green_s": req.max_green_s}
    raw = {**net.raw, "signal_defaults": defaults}
    net.signal_defaults = defaults
    net.raw = raw
    db.commit()
    await manager.set_green_bounds(req.min_green_s, req.max_green_s)
    await journal.arecord(journal.USER, "signal_bounds",
                          f"Пределы зелёного изменены: {req.min_green_s:g}–{req.max_green_s:g} с.", user=user,
                          run_id=manager.run.id if manager.run else None,
                          min_green_s=req.min_green_s, max_green_s=req.max_green_s)
    return {**_signal_bounds(net), "updated_by": user.username}
