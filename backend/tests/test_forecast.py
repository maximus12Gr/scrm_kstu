from app.forecast import predict_queues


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
