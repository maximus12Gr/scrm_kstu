from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.forecast import predict_queues
from app.models import Network, RunState, SimulationRun, User

router = APIRouter(prefix='/api', tags=['Прогноз'])


@router.get('/runs/{run_id}/forecast')
def forecast(run_id: int, minutes: int = Query(5), _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if minutes not in (5, 10):
        raise HTTPException(422, 'Выберите прогноз на 5 или 10 минут.')
    run = db.get(SimulationRun, run_id)
    if not run:
        raise HTTPException(404, 'Запуск не найден')
    snapshots = db.execute(select(RunState.model_time_s, RunState.state).where(RunState.run_id == run_id)
                           .order_by(RunState.model_time_s.desc(), RunState.id.desc()).limit(1000)).all()
    # Keep only the latest entry when pause and settings yield duplicate timestamps.
    unique = {}
    for t, state in snapshots:
        unique.setdefault(t, state)
    points = sorted(unique.items())
    network = db.get(Network, run.network_id)
    capacities = {}
    for road in network.roads:
        capacities[road.to_node] = capacities.get(road.to_node, 0) + road.capacity_veh
    predicted = predict_queues(points, minutes * 60, capacities)
    return {'run_id': run_id, 'minutes': minutes, 'as_of_s': points[-1][0] if points else None,
            'predictions': predicted, 'method': 'linear_trend',
            'message': ('Предварительная оценка по истории очередей; не управляет светофорами.' if predicted
                        else 'Недостаточно сохранённых измерений за последние две минуты модели.')}
