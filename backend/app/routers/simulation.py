from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import journal
from app.analytics import COMPARISON_MODES, CUMULATIVE_WAIT, ComparisonError, compare_series, metric_points
from app.auth import get_current_user, require_roles
from app.db import get_db
from app.models import Network, Role, RunState, RunStatus, SimulationRun, User
from app.network_loader import get_active_network
from app.schemas import (ComparisonOut, ComparisonRequest, NetworkOut, RunMetricsOut,
                         RunOut, RunStateOut, SpeedRequest, StartRequest)
from app.simulation.manager import SimulationError, manager

router = APIRouter(prefix="/api", tags=["Моделирование"])
MODE_NAMES = {"fixed": "фиксированный", "adaptive": "адаптивный", "coordinated": "согласованный"}


async def _log(user: User, action: str, text: str, **details) -> None:
    """Действие пользователя в журнал (FR-23) — только после успешной команды."""
    run = manager.run
    await journal.arecord(journal.USER, action, text, user=user, run_id=run.id if run else None,
                          model_time_s=round(manager.engine.time, 1) if manager.engine else None, **details)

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
    result = await _call(manager.start(net.id, net.raw, req.scenario, req.seed, req.mode, req.speed,
                                      user.username, req.green_wave_corridor))
    await _log(user, "simulation_start", f"Запуск моделирования: ситуация {req.scenario}, "
               f"режим {MODE_NAMES.get(req.mode, req.mode)}, seed {req.seed}, ×{req.speed}.",
               scenario=req.scenario, mode=req.mode, seed=req.seed, speed=req.speed)
    return result


@router.post("/simulation/prepare", summary="Загрузить ситуацию на карту без запуска времени")
async def prepare(
    req: StartRequest,
    user: User = Depends(require_roles(Role.admin, Role.dispatcher)),
    db: Session = Depends(get_db),
):
    net = get_active_network(db)
    if not net:
        raise HTTPException(404, "Сеть не загружена")
    result = await _call(manager.prepare(net.id, net.raw, req.scenario, req.seed, req.mode, req.speed,
                                        req.green_wave_corridor))
    await _log(user, "simulation_prepare", f"Загружена ситуация {req.scenario} "
               f"({MODE_NAMES.get(req.mode, req.mode)}, seed {req.seed}) без запуска времени.",
               scenario=req.scenario, mode=req.mode, seed=req.seed)
    return result


@router.post("/simulation/pause", summary="Пауза")
async def pause(user: User = Depends(require_roles(Role.admin, Role.dispatcher))):
    result = await _call(manager.pause())
    await _log(user, "simulation_pause", "Моделирование поставлено на паузу.")
    return result


@router.post("/simulation/resume", summary="Продолжить после паузы")
async def resume(user: User = Depends(require_roles(Role.admin, Role.dispatcher))):
    result = await _call(manager.resume())
    await _log(user, "simulation_resume", "Моделирование продолжено.")
    return result


@router.post("/simulation/reset", summary="Сбросить (остановить запуск и вернуться к исходному состоянию)")
async def reset(user: User = Depends(require_roles(Role.admin, Role.dispatcher))):
    run = manager.run
    time_s = round(manager.engine.time, 1) if manager.engine else None
    result = await _call(manager.reset())
    await journal.arecord(journal.USER, "simulation_reset", "Моделирование сброшено, результаты запуска сохранены."
                          if run else "Сброс без активного запуска.", user=user,
                          run_id=run.id if run else None, model_time_s=time_s)
    return result


@router.post("/simulation/speed", summary="Ускорение: 1, 5 или 10")
async def speed(req: SpeedRequest, user: User = Depends(require_roles(Role.admin, Role.dispatcher))):
    result = await _call(manager.set_speed(req.speed))
    await _log(user, "simulation_speed", f"Скорость моделирования ×{req.speed}.", speed=req.speed)
    return result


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


@router.post("/analytics/comparison", response_model=ComparisonOut,
             summary="Сравнить три режима на одинаковых сохранённых исходных данных")
def comparison(req: ComparisonRequest, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    saved_runs = db.scalars(select(SimulationRun).where(SimulationRun.id.in_(req.run_ids))).all()
    if len(saved_runs) != 3:
        raise HTTPException(404, "Один из запусков не найден.")
    if {run.mode for run in saved_runs} != set(COMPARISON_MODES):
        raise HTTPException(422, "Выберите по одному запуску фиксированного, адаптивного и согласованного режимов.")
    if any(run.status not in (RunStatus.stopped, RunStatus.completed) for run in saved_runs):
        raise HTTPException(422, "Сначала завершите или сбросьте все три запуска: их результаты ещё изменяются.")
    if len({(run.network_id, run.scenario, run.seed) for run in saved_runs}) != 1:
        raise HTTPException(422, "Сравнение требует одинаковых версии сети, дорожной ситуации и seed.")
    by_mode = {run.mode: run for run in saved_runs}
    ordered_runs = [by_mode[mode] for mode in COMPARISON_MODES]
    series = []
    signatures = set()
    # Ожидание на автомобиль (ТЗ 7.1) накопительное; в старых снимках его нет.
    trip_wait = {"all": True}
    for run in ordered_runs:
        snapshots = db.execute(
            select(RunState.model_time_s, RunState.state)
            .where(RunState.run_id == run.id)
            .order_by(RunState.model_time_s, RunState.id)
            .execution_options(yield_per=100)
        )

        def verified_snapshots():
            for time_s, state in snapshots:
                experiment = state.get("_experiment") or {}
                signature = experiment.get("signature")
                if experiment.get("version") != 1 or not isinstance(signature, str) or not signature:
                    raise HTTPException(422,
                        "В старом запуске не сохранены исходные настройки эксперимента. "
                        "Повторите три режима с одинаковыми ситуацией, seed и настройками.")
                if experiment.get("changed") is not False:
                    raise HTTPException(422,
                        "Во время одного из запусков изменялись настройки или применялось ручное управление. "
                        "Для сравнения повторите его в автоматическом режиме без вмешательств.")
                signatures.add(signature)
                if "avg_vehicle_wait_s" not in (state.get("stats") or {}):
                    trip_wait["all"] = False
                yield time_s, state

        points = metric_points(verified_snapshots())
        if not points:
            raise HTTPException(422, "В одном из запусков нет сохранённых измерений. Повторите этот запуск.")
        series.append(points)
    if len(signatures) != 1:
        raise HTTPException(422,
            "Исходные настройки запусков различаются. Повторите три режима с одинаковыми настройками.")
    try:
        horizon, summaries = compare_series(series, CUMULATIVE_WAIT if trip_wait["all"] else ())
    except ComparisonError as error:
        raise HTTPException(422, str(error)) from error
    warnings = []
    if any(any(value is None for value in row["metrics"].values()) for row in summaries):
        warnings.append("Часть измерений отсутствует. Показатели без полного покрытия общего интервала показаны прочерком.")
    if any(points[-1]["time_s"] != horizon for points in series):
        warnings.append("Использована последняя общая сохранённая отметка времени; более поздние снимки исключены.")
    first = ordered_runs[0]
    return {
        "network_id": first.network_id, "scenario": first.scenario, "seed": first.seed,
        "signature": next(iter(signatures)), "start_s": 0, "end_s": horizon, "horizon": horizon,
        "rows": [{"run": run, **summary} for run, summary in zip(ordered_runs, summaries)],
        "warnings": warnings,
    }
