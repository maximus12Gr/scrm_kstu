"""FR-18: saved, model-time metrics rather than browser-generated samples."""

import pytest

from app.analytics import metric_points
from app.db import SessionLocal
from app.models import RunState, RunStatus, SimulationRun


def snapshot(completed=0, stopped=4, speed=23.5):
    return {
        "stats": {"completed_trips": completed, "stopped": stopped, "avg_speed_kmh": speed},
        "intersections": {
            "I1": {"NS": {"queue": 1, "avg_wait_s": 40}, "EW": {"queue": 3, "avg_wait_s": 20}},
            "I2": {"NS": {"queue": 0, "avg_wait_s": 0}, "EW": {"queue": 0, "avg_wait_s": 0}},
        },
    }


def test_weighted_wait_and_interval_throughput_use_model_seconds():
    points = metric_points([(0, snapshot()), (10, snapshot(2)), (12.5, snapshot(3))])
    assert points[0] == {
        "time_s": 0, "queue_vehicles": 4, "avg_wait_s": 25,
        "avg_speed_kmh": 23.5, "throughput_veh_h": None,
    }
    assert points[1]["throughput_veh_h"] == 720
    assert points[2]["throughput_veh_h"] == 1440


def test_duplicate_pause_snapshot_uses_latest_and_does_not_divide_by_zero():
    points = metric_points([(0, snapshot()), (10, snapshot(1)), (10, snapshot(2)), (20, snapshot(3))])
    assert [point["time_s"] for point in points] == [0, 10, 20]
    assert [point["throughput_veh_h"] for point in points] == [None, 720, 360]


def test_missing_old_metrics_are_gaps_and_known_empty_queues_are_zero():
    empty = {"stats": {"completed_trips": 0, "stopped": 0, "avg_speed_kmh": 0},
             "intersections": {"I1": {"NS": {"queue": 0}, "EW": {"queue": 0}}}}
    points = metric_points([(0, empty), (10, {}), (20, snapshot(3)), (30, snapshot(4))])
    assert points[0]["avg_wait_s"] == 0
    assert points[0]["queue_vehicles"] == points[0]["avg_speed_kmh"] == 0
    assert all(value is None for key, value in points[1].items() if key != "time_s")
    # There is no known count for the previous interval; don't silently bridge it.
    assert points[2]["throughput_veh_h"] is None
    assert points[3]["throughput_veh_h"] == 360
    assert metric_points([]) == []


@pytest.mark.parametrize("invalid", [None, -1, float("nan"), float("inf"), True])
def test_invalid_metric_is_not_an_observation(invalid):
    state = snapshot()
    state["stats"]["avg_speed_kmh"] = invalid
    state["intersections"]["I1"]["NS"]["avg_wait_s"] = invalid
    point = metric_points([(0, state)])[0]
    assert point["avg_speed_kmh"] is None
    assert point["avg_wait_s"] is None


def test_counter_reset_creates_gap_instead_of_negative_throughput():
    points = metric_points([(0, snapshot(5)), (10, snapshot(2)), (20, snapshot(3))])
    assert [point["throughput_veh_h"] for point in points] == [None, None, 360]


@pytest.fixture()
def saved_run_id(client):
    network_id = client.get("/api/network").json()["id"]
    with SessionLocal() as db:
        run = SimulationRun(network_id=network_id, scenario="S2", mode="adaptive", seed=91,
                            status=RunStatus.stopped, speed=10, duration_s=3600, model_time_s=1240)
        db.add(run)
        db.flush()
        # Deliberately insert out of order, with more points than /states' default limit.
        for i in reversed(range(125)):
            db.add(RunState(run_id=run.id, model_time_s=i * 10, state=snapshot(i)))
        db.add(RunState(run_id=run.id, model_time_s=1240, state=snapshot(125)))
        db.commit()
        return run.id


def test_metrics_api_returns_complete_compact_ordered_persisted_series(client, saved_run_id):
    response = client.get(f"/api/runs/{saved_run_id}/metrics")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["run"]["id"] == saved_run_id
    assert (data["run"]["scenario"], data["run"]["mode"], data["run"]["seed"]) == ("S2", "adaptive", 91)
    assert len(data["points"]) == 125
    assert [point["time_s"] for point in data["points"]] == list(range(0, 1250, 10))
    assert data["points"][-1]["throughput_veh_h"] == 720
    assert set(data["points"][-1]) == {
        "time_s", "queue_vehicles", "avg_wait_s", "avg_speed_kmh", "throughput_veh_h",
    }
    # Reading the series does not advance or otherwise modify the saved run.
    assert client.get(f"/api/runs/{saved_run_id}/metrics").json() == data


def test_metrics_api_authentication_read_access_and_unknown_run(client, saved_run_id):
    try:
        client.post("/api/auth/logout")
        assert client.get(f"/api/runs/{saved_run_id}/metrics").status_code == 401
        for role in ("analyst", "dispatcher", "admin"):
            assert client.post("/api/auth/login", json={"username": role, "password": role + "123"}).status_code == 200
            assert client.get(f"/api/runs/{saved_run_id}/metrics").status_code == 200
            assert client.get("/api/runs/2147483647/metrics").status_code == 404
    finally:
        client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})


def test_metrics_survive_application_process_restart(tmp_path):
    from .test_persistence import _process

    database = tmp_path / "metrics.db"
    first = _process('''
import json, time
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    client.post('/api/auth/login', json={'username':'admin','password':'admin123'})
    run_id = client.post('/api/simulation/start', json={'scenario':'S2','seed':7,'speed':10}).json()['run']['id']
    time.sleep(0.25)
    client.post('/api/simulation/reset')
    print(json.dumps(client.get(f'/api/runs/{run_id}/metrics').json()))
''', database)
    second = _process('''
import json
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    client.post('/api/auth/login', json={'username':'analyst','password':'analyst123'})
    run_id = client.get('/api/runs').json()[0]['id']
    print(json.dumps(client.get(f'/api/runs/{run_id}/metrics').json()))
''', database)
    assert len(first["points"]) >= 2
    assert first == second


def test_vehicle_wait_is_read_from_stats_and_compared_at_the_horizon():
    from app.analytics import CUMULATIVE_WAIT, compare_series

    def state(trip_wait):
        return {"stats": {"stopped": 1, "avg_speed_kmh": 10, "completed_trips": 0, "avg_vehicle_wait_s": trip_wait},
                "intersections": {"I1": {"NS": {"queue": 1, "avg_wait_s": 99}}}}

    points = metric_points([(0, state(0)), (10, state(20)), (20, state(30))])
    assert [point["avg_wait_s"] for point in points] == [0, 20, 30]  # не текущая очередь, а на автомобиль
    _, rows = compare_series([points] * 3, CUMULATIVE_WAIT)
    assert all(row["metrics"]["avg_wait_s"] == 30 for row in rows)  # значение на конце интервала
    _, rows = compare_series([points] * 3)
    assert all(row["metrics"]["avg_wait_s"] == 17.5 for row in rows)  # без флага — среднее по времени
