import csv
import io

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app import journal
from app.experiments import RESULT_KEYS, ExperimentError, runner, series_payload
from app.models import ExperimentSeries, User
from app.network_loader import get_active_network
from app.schemas import SeriesRequest

router = APIRouter(prefix="/api/experiments", tags=["Серии прогонов"])

MODE_NAMES = {"fixed": "Фиксированный", "adaptive": "Адаптивный", "coordinated": "Согласованный"}
RESULT_TITLES = {
    "queue_vehicles": "Средняя очередь, авто",
    "avg_wait_s": "Среднее ожидание, с",
    "avg_speed_kmh": "Средняя скорость, км/ч",
    "throughput_veh_h": "Пропускная способность, авто/ч",
    "completed_trips": "Завершили поездку, авто",
    "avg_travel_time_s": "Среднее время в пути, с",
    "avg_stops_per_vehicle": "Остановок на автомобиль",
}


def _get(db: Session, series_id: int) -> ExperimentSeries:
    series = db.get(ExperimentSeries, series_id)
    if series is None:
        raise HTTPException(404, "Серия не найдена")
    return series


@router.post("", summary="Запустить серию: одна ситуация, несколько режимов и потоков (seed)")
def start_series(req: SeriesRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    # Серия не влияет на текущее моделирование, поэтому доступна всем ролям,
    # в том числе Аналитику (ТЗ: эксперименты без влияния на основные данные).
    net = get_active_network(db)
    if not net:
        raise HTTPException(404, "Сеть не загружена")
    try:
        series_id = runner.start(net.id, net.raw, req.scenario, req.modes, req.seed_start,
                                 req.runs, req.duration_s, user.username)
    except ExperimentError as error:
        raise HTTPException(error.status_code, str(error)) from error
    journal.record(journal.USER, "series_start",
                   f"Запущена серия №{series_id}: {req.scenario}, режимы {', '.join(req.modes)}, "
                   f"{req.runs} потоков с seed {req.seed_start}, по {req.duration_s} с.", user=user,
                   series_id=series_id, scenario=req.scenario, modes=req.modes, runs=req.runs)
    return series_payload(db, _get(db, series_id))


@router.get("", summary="Список серий")
def list_series(_: User = Depends(get_current_user), db: Session = Depends(get_db)):
    items = db.scalars(select(ExperimentSeries).order_by(ExperimentSeries.id.desc()).limit(50)).all()
    return [{
        "id": s.id, "scenario": s.scenario, "modes": s.modes, "seeds": s.seeds,
        "duration_s": s.duration_s, "status": s.status.value, "created_by": s.created_by,
        "created_at": s.created_at, "total_runs": len(s.modes) * len(s.seeds),
        "done_runs": len(s.run_ids or []),
    } for s in items]


@router.get("/{series_id}", summary="Серия: каждый прогон и среднее с разбросом по режимам")
def get_series(series_id: int, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return series_payload(db, _get(db, series_id))


@router.get("/{series_id}/csv", summary="Выгрузка серии в CSV")
def series_csv(series_id: int, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    data = series_payload(db, _get(db, series_id))
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow([f"Серия {data['id']}", f"Ситуация {data['scenario']}",
                     f"Длительность {int(data['duration_s'])} с", f"Seed {', '.join(map(str, data['seeds']))}"])
    writer.writerow([])
    writer.writerow(["Запуск", "Режим", "Seed", "Статус", *(RESULT_TITLES[k] for k in RESULT_KEYS)])
    for row in data["runs"]:
        writer.writerow([row["run_id"], MODE_NAMES.get(row["mode"], row["mode"]), row["seed"], row["status"],
                         *(_cell(row["metrics"].get(k)) for k in RESULT_KEYS)])
    writer.writerow([])
    writer.writerow(["Режим", "Прогонов", "Показатель", "Среднее", "Разброс (ст. откл.)", "Минимум", "Максимум"])
    for agg in data["aggregates"]:
        for key in RESULT_KEYS:
            m = agg["metrics"][key]
            writer.writerow([MODE_NAMES.get(agg["mode"], agg["mode"]), agg["runs"], RESULT_TITLES[key],
                             *((_cell(m["mean"]), _cell(m["std"]), _cell(m["min"]), _cell(m["max"]))
                               if m else ("", "", "", ""))])
    # BOM, чтобы Excel открыл кириллицу без настройки кодировки.
    return Response("﻿" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="series-{series_id}.csv"'})


def _cell(value) -> str:
    if value is None:
        return ""
    return str(round(value, 3)).replace(".", ",")
