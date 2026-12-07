from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import journal
from app.auth import get_current_user, require_roles
from app.db import get_db
from app.models import Role, TrafficEvent, User
from app.network_loader import get_active_network
from app.routing import calculate_routes
from app.simulation.manager import SimulationError, manager

router = APIRouter(prefix="/api", tags=["Маршруты"])


class RouteRequest(BaseModel):
    origin: str
    destination: str


class CorridorRequest(BaseModel):
    run_id: int = Field(gt=0)
    nodes: list[str] = Field(min_length=2, max_length=9)
    confirmed: Literal[True]
    vehicle_kind: Literal["ambulance", "fire_engine"] = "ambulance"


class RoadStatusRequest(BaseModel):
    run_id: int = Field(gt=0)
    status: Literal["open", "slow", "closed"]


class ManualSignalRequest(BaseModel):
    run_id: int = Field(gt=0)
    target: Literal["NS", "EW", "red", "auto"]


@router.post("/routes", summary="Варианты маршрута с учётом текущего состояния дорог")
async def routes(req: RouteRequest, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    network = get_active_network(db)
    if not network:
        raise HTTPException(404, "Сеть не загружена")
    async with manager._lock:
        state = manager.engine.get_state() if manager.engine else None
        time_s = manager.engine.time if manager.engine else None
        run_id = manager.run.id if manager.status in ("running", "paused") and manager.run else None
        try:
            result = calculate_routes(network.raw, state, req.origin, req.destination)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
    return {"routes": result, "time_s": time_s, "live": state is not None, "run_id": run_id}


def _now():
    return round(manager.engine.time, 1) if manager.engine else None


async def control(run_id, operation, *args):
    try:
        return await manager.traffic_command(run_id, operation, *args)
    except SimulationError as error:
        raise HTTPException(error.status_code, str(error)) from error


@router.put("/signals/{intersection}/manual")
async def manual_signal(intersection: str, req: ManualSignalRequest,
                        user: User = Depends(require_roles(Role.admin))):
    await control(req.run_id, "manual", intersection, req.target, user.username)
    label = {"NS": "зелёный Север–Юг", "EW": "зелёный Восток–Запад", "red": "все красные",
             "auto": "автоматическое управление"}[req.target]
    await journal.arecord(journal.USER, "manual_signal", f"Ручной режим на {intersection}: {label}.", user=user,
                          run_id=req.run_id, model_time_s=_now(), intersection=intersection, target=req.target)
    return {"accepted": True}


@router.put("/roads/{road_id}/status", summary="Зарегистрировать перекрытие или замедление дороги (FR-17)")
async def road_status(road_id: str, req: RoadStatusRequest,
                      user: User = Depends(require_roles(Role.admin, Role.dispatcher))):
    # После изменения /api/routes считает маршруты уже с новым состоянием дороги.
    result = await control(req.run_id, "road_status", road_id, req.status, user.username)
    text = {"closed": "закрыта", "slow": "движение затруднено", "open": "открыта"}[result["status"]]
    await journal.arecord(journal.USER, "road_status", f"Дорога {road_id.replace('-', ' → ')}: {text}.", user=user,
                          run_id=req.run_id, model_time_s=_now(), road=road_id, status=result["status"])
    return result


@router.post("/corridors")
async def start_corridor(req: CorridorRequest, user: User = Depends(require_roles(Role.admin, Role.dispatcher))):
    corridor = await control(req.run_id, "start_corridor", req.nodes, user.username, req.vehicle_kind)
    kind = {"ambulance": "скорая помощь", "fire_engine": "пожарная машина"}[req.vehicle_kind]
    await journal.arecord(journal.USER, "corridor_confirm",
                          f"Подтверждён приоритетный проезд ({kind}): {' → '.join(req.nodes)}.", user=user,
                          run_id=req.run_id, model_time_s=_now(), nodes=req.nodes, vehicle_kind=req.vehicle_kind)
    return corridor


@router.delete("/corridors/current")
async def cancel_corridor(run_id: int = Query(gt=0), user: User = Depends(require_roles(Role.admin, Role.dispatcher))):
    await control(run_id, "end_corridor", "cancelled", "Приоритетный проезд отменён диспетчером.", user.username)
    await journal.arecord(journal.USER, "corridor_cancel", "Приоритетный проезд отменён.", user=user,
                          run_id=run_id, model_time_s=_now())
    return {"accepted": True}


@router.get("/traffic-events")
def traffic_events(run_id: int | None = Query(None, gt=0), _: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    query = select(TrafficEvent).order_by(TrafficEvent.id.desc()).limit(100)
    if run_id is not None:
        query = query.where(TrafficEvent.run_id == run_id)
    return [{"id": event.id, "run_id": event.run_id, **event.data} for event in db.scalars(query)]
