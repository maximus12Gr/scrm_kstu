"""FR-19: compare measured intervals and verify the saved experiment inputs."""

from copy import deepcopy

import pytest

from app.analytics import ComparisonError, compare_series
from app.db import SessionLocal
from app.models import RunState, RunStatus, SimulationRun
from .test_analytics import snapshot


def point(time, queue=4, wait=25, speed=20, throughput=360):
    return {"time_s": time, "queue_vehicles": queue, "avg_wait_s": wait,
            "avg_speed_kmh": speed, "throughput_veh_h": throughput}


def test_common_snapshot_horizon_excludes_unmeasured_partial_exit_intervals():
    # Different stop times must not manufacture fractional trips or compare
    # one mode over 20 seconds and another over a shorter denominator.
    series = [
        [point(0, queue=0, throughput=None), point(10, queue=10), point(20, queue=20), point(23, queue=100)],
        [point(0, queue=0, throughput=None), point(10, queue=20), point(20, queue=40), point(25, queue=200)],
        [point(0, queue=0, throughput=None), point(10, queue=30), point(20, queue=60), point(21, queue=300)],
    ]
    horizon, rows = compare_series(series)
    assert horizon == 20
    assert [row["metrics"]["queue_vehicles"] for row in rows] == [10, 20, 30]
    assert all(row["metrics"]["throughput_veh_h"] == 360 for row in rows)
    assert all(row["completed_trips"] == 2 for row in rows)
    assert all(set(row["coverage_s"].values()) == {20} for row in rows)


def test_time_weighted_averages_use_irregular_samples_and_missing_is_not_zero():
    samples = [point(0, queue=0, throughput=None), point(2, queue=10), point(10, queue=0)]
    horizon, rows = compare_series([samples, samples, samples])
    assert horizon == 10
    assert rows[0]["metrics"]["queue_vehicles"] == 5
    incomplete = deepcopy(samples)
    incomplete[1]["avg_speed_kmh"] = None
    incomplete[1]["throughput_veh_h"] = None
    _, rows = compare_series([samples, incomplete, samples])
    assert rows[1]["metrics"]["avg_speed_kmh"] is None
    assert rows[1]["metrics"]["throughput_veh_h"] is None
    assert rows[1]["completed_trips"] is None
    assert rows[1]["metrics"]["queue_vehicles"] == 5
    assert rows[1]["coverage_s"]["throughput_veh_h"] == 8


@pytest.mark.parametrize("series", [
    [[], [], []],
    [[point(0)], [point(0), point(10)], [point(0), point(10)]],
    [[point(10), point(20)]] * 3,
    [[point(0), point(9)], [point(0), point(10)], [point(0), point(11)]],
])
def test_incomplete_or_noncommon_measurements_do_not_create_comparison(series):
    with pytest.raises(ComparisonError):
        compare_series(series)


@pytest.fixture()
def comparison_ids(client):
    network_id = client.get("/api/network").json()["id"]
    ids = []
    with SessionLocal() as db:
        for mode, last in zip(("fixed", "adaptive", "coordinated"), (23, 25, 21)):
            run = SimulationRun(network_id=network_id, scenario="S2", mode=mode, seed=191,
                                status=RunStatus.stopped, speed=10, duration_s=3600, model_time_s=last)
            db.add(run)
            db.flush()
            ids.append(run.id)
            for time, completed in ((0, 0), (10, 1), (20, 2), (last, 3)):
                state = snapshot(completed=completed)
                state["_experiment"] = {"version": 1, "signature": "same-config-191", "changed": False}
                db.add(RunState(run_id=run.id, model_time_s=time, state=state))
        db.commit()
    return ids


def compare(client, ids):
    return client.post("/api/analytics/comparison", json={"run_ids": ids})


def test_api_compares_persisted_inputs_in_stable_mode_order(client, comparison_ids):
    data = compare(client, list(reversed(comparison_ids)))
    assert data.status_code == 200, data.text
    data = data.json()
    assert data["start_s"] == 0 and data["end_s"] == data["horizon"] == 20
    assert (data["scenario"], data["seed"], data["signature"]) == ("S2", 191, "same-config-191")
    assert [row["run"]["mode"] for row in data["rows"]] == ["fixed", "adaptive", "coordinated"]
    assert all(row["metrics"]["avg_wait_s"] == 25 for row in data["rows"])
    assert all(row["metrics"]["throughput_veh_h"] == 360 for row in data["rows"])
    assert all(row["completed_trips"] == 2 for row in data["rows"])
    assert data["warnings"]
    assert compare(client, comparison_ids).json() == data


@pytest.mark.parametrize("field,value,expected", [
    ("seed", 192, "seed"), ("scenario", "S1", "ситуации"),
    ("mode", "fixed", "по одному"), ("status", RunStatus.paused, "завершите"),
])
def test_api_rejects_incompatible_or_changing_runs(client, comparison_ids, field, value, expected):
    with SessionLocal() as db:
        run = db.get(SimulationRun, comparison_ids[-1])
        setattr(run, field, value)
        db.commit()
    response = compare(client, comparison_ids)
    assert response.status_code == 422
    assert expected in response.json()["detail"]


@pytest.mark.parametrize("metadata,expected", [
    (None, "старом запуске"),
    ({"version": 1, "signature": "other-config", "changed": False}, "различаются"),
    ({"version": 1, "signature": "same-config-191", "changed": True}, "изменялись"),
])
def test_api_checks_metadata_in_every_snapshot(client, comparison_ids, metadata, expected):
    with SessionLocal() as db:
        state = db.query(RunState).filter_by(run_id=comparison_ids[-1], model_time_s=10).one()
        raw = deepcopy(state.state)
        if metadata is None:
            del raw["_experiment"]
        else:
            raw["_experiment"] = metadata
        state.state = raw
        db.commit()
    response = compare(client, comparison_ids)
    assert response.status_code == 422
    assert expected in response.json()["detail"]


def test_api_missing_metric_keeps_other_metrics_and_announces_gap(client, comparison_ids):
    with SessionLocal() as db:
        state = db.query(RunState).filter_by(run_id=comparison_ids[-1], model_time_s=10).one()
        raw = deepcopy(state.state)
        del raw["stats"]["avg_speed_kmh"]
        state.state = raw
        db.commit()
    response = compare(client, comparison_ids)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["rows"][-1]["metrics"]["avg_speed_kmh"] is None
    assert data["rows"][-1]["metrics"]["queue_vehicles"] == 4
    assert "отсутствует" in " ".join(data["warnings"])


def test_comparison_requires_login_but_all_three_roles_can_read(client, comparison_ids):
    try:
        client.post("/api/auth/logout")
        assert compare(client, comparison_ids).status_code == 401
        for role in ("analyst", "dispatcher", "admin"):
            client.post("/api/auth/login", json={"username": role, "password": role + "123"})
            assert compare(client, comparison_ids).status_code == 200
    finally:
        client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})


def test_comparison_rejects_duplicate_ids_or_unknown_run(client, comparison_ids):
    assert compare(client, [comparison_ids[0]] * 3).status_code == 422
    assert compare(client, comparison_ids[:2]).status_code == 422
    assert compare(client, comparison_ids[:2] + [2147483647]).status_code == 404
