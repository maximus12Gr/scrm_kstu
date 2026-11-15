from app.forecast import predict_queues
from app.db import SessionLocal
from app.models import RunState, RunStatus, SimulationRun


def sample(queue):
    return {'intersections': {'I5': {'NS': {'queue': queue}, 'EW': {'queue': 0}}}}


def test_prediction_requires_history_and_extrapolates_without_negative_queues():
    assert predict_queues([(0, sample(1)), (10, sample(2))], 300) == []
    result = predict_queues([(0, sample(1)), (60, sample(2)), (120, sample(3))], 300)
    assert result[0]['intersection'] == 'I5'
    assert result[0]['current_queue'] == 3
    assert result[0]['predicted_queue'] == 8
    declining = predict_queues([(0, sample(3)), (60, sample(2)), (120, sample(1))], 600)
    assert declining[0]['predicted_queue'] == 0


def test_forecast_api_checks_parameters_and_session(client):
    assert client.get('/api/runs/999999/forecast').status_code == 404
    assert client.get('/api/runs/999999/forecast?minutes=2').status_code == 422
    try:
        client.post('/api/auth/logout')
        assert client.get('/api/runs/1/forecast').status_code == 401
    finally:
        client.post('/api/auth/login', json={'username': 'admin', 'password': 'admin123'})


def test_forecast_flags_capacity_risk_from_saved_snapshots(client):
    network_id = client.get('/api/network').json()['id']
    with SessionLocal() as db:
        run = SimulationRun(network_id=network_id, scenario='S2', mode='adaptive', seed=49,
                            status=RunStatus.stopped, duration_s=3600, model_time_s=120)
        db.add(run)
        db.flush()
        for time_s, queue in [(0, 1), (60, 30), (120, 60)]:
            db.add(RunState(run_id=run.id, model_time_s=time_s, state=sample(queue)))
        db.commit()
        run_id = run.id
    response = client.get(f'/api/runs/{run_id}/forecast?minutes=10')
    assert response.status_code == 200
    row = response.json()['predictions'][0]
    assert row['current_queue'] == 60
    assert row['predicted_queue'] == row['capacity']
    assert row['risk']
