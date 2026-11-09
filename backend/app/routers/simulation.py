from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics import metric_points
from app.auth import get_current_user, require_roles
from app.db import get_db
from app.models import Network, Role, RunState, SimulationRun, User
from app.network_loader import get_active_network
from app.schemas import NetworkOut, RunMetricsOut, RunOut, RunStateOut, SpeedRequest, StartRequest
from app.simulation.manager import SimulationError, manager

router = APIRouter(prefix="/api", tags=["Моделирование"])

def _call(coro):
    async def wrapper():
        try:
            return await coro
        except SimulationError as e:
            raise HTTPException(e.status_code, str(e)) from e

    return wrapper()


@router.get("/simulation/status", summary="Текущее состояние моделирования")
async def status(_: User = Depends(get_current_user)):
    return manager.status_dict()


@router.get("/simulation/state", summary="Полное текущее состояние сети (то же, что по WebSocket)")
async def state(_: User = Depends(get_current_user)):
    return manager.message()


@router.post("/simulation/start", summary="Запустить моделирование")
async def start(
    req: StartRequest,
    user: User = Depends(require_roles(Role.admin, Role.dispatcher)),
    db: Session = Depends(get_db),
):
    net = get_active_network(db)
    if not net:
        raise HTTPException(404, "Сеть не загружена")
    return await _call(manager.start(net.id, net.raw, req.scenario, req.seed, req.mode, req.speed,
                                    user.username, req.green_wave_corridor))


@router.post("/simulation/prepare", summary="Загрузить ситуацию на карту без запуска времени")
async def prepare(
    req: StartRequest,
    _: User = Depends(require_roles(Role.admin, Role.dispatcher)),
    db: Session = Depends(get_db),
):
    net = get_active_network(db)
    if not net:
        raise HTTPException(404, "Сеть не загружена")
    return await _call(manager.prepare(net.id, net.raw, req.scenario, req.seed, req.mode, req.speed,
                                      req.green_wave_corridor))


@router.post("/simulation/pause", summary="Пауза")
async def pause(_: User = Depends(require_roles(Role.admin, Role.dispatcher))):
    return await _call(manager.pause())


@router.post("/simulation/resume", summary="Продолжить после паузы")
async def resume(_: User = Depends(require_roles(Role.admin, Role.dispatcher))):
    return await _call(manager.resume())


@router.post("/simulation/reset", summary="Сбросить (остановить запуск и вернуться к исходному состоянию)")
async def reset(_: User = Depends(require_roles(Role.admin, Role.dispatcher))):
    return await _call(manager.reset())


@router.post("/simulation/speed", summary="Ускорение: 1, 5 или 10")
async def speed(req: SpeedRequest, _: User = Depends(require_roles(Role.admin, Role.dispatcher))):
    return await _call(manager.set_speed(req.speed))


@router.get("/runs", response_model=list[RunOut], summary="Список запусков")
def runs(
    limit: int = Query(50, ge=1, le=500),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return db.scalars(select(SimulationRun).order_by(SimulationRun.id.desc()).limit(limit)).all()


@router.get("/runs/{run_id}", response_model=RunOut, summary="Запуск по id")
def run(run_id: int, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    r = db.get(SimulationRun, run_id)
    if not r:
        raise HTTPException(404, "Запуск не найден")
    return r


@router.get("/runs/{run_id}/network", response_model=NetworkOut, summary="Версия сети сохранённого запуска")
def run_network(run_id: int, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    run = db.get(SimulationRun, run_id)
    if not run:
        raise HTTPException(404, "Запуск не найден")
    network = db.get(Network, run.network_id)
    if not network:
        raise HTTPException(404, "Сеть запуска не найдена")
    return network


@router.get("/runs/{run_id}/states", response_model=list[RunStateOut], summary="Сохранённые снимки состояния")
def run_states(
    run_id: int,
    from_s: float = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not db.get(SimulationRun, run_id):
        raise HTTPException(404, "Запуск не найден")
    return db.scalars(
        select(RunState)
        .where(RunState.run_id == run_id, RunState.model_time_s >= from_s)
        .order_by(RunState.model_time_s)
        .limit(limit)
    ).all()


@router.get("/runs/{run_id}/metrics", response_model=RunMetricsOut, summary="Графики показателей сохранённого запуска")
def run_metrics(run_id: int, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    saved_run = db.get(SimulationRun, run_id)
    if saved_run is None:
        raise HTTPException(404, "Запуск не найден")
    snapshots = db.execute(
        select(RunState.model_time_s, RunState.state)
        .where(RunState.run_id == run_id)
        .order_by(RunState.model_time_s, RunState.id)
        .execution_options(yield_per=100)
    )
    return {"run": saved_run, "points": metric_points(snapshots)}
