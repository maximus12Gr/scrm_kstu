"""Серии прогонов (этап 60 %): одно сочетание несколько раз с разным потоком."""
import time

from sqlalchemy import func, select

from app.db import SessionLocal
from app.experiments import aggregate
from app.models import RunState, SimulationRun


def login(client, role):
    assert client.post("/api/auth/login", json={"username": role, "password": role + "123"}).status_code == 200


def wait_series(client, series_id, timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/experiments/{series_id}").json()
        if data["status"] != "running":
            return data
        time.sleep(0.2)
    raise AssertionError("Серия не завершилась вовремя")


def test_series_runs_each_mode_with_same_seeds(client):
    login(client, "analyst")  # Аналитик запускает эксперименты, не трогая текущее моделирование
    r = client.post("/api/experiments", json={
        "scenario": "S1", "modes": ["fixed", "adaptive"], "seed_start": 100, "runs": 3, "duration_s": 60})
    assert r.status_code == 200, r.text
    assert r.json()["total_runs"] == 6 and r.json()["seeds"] == [100, 101, 102]
    data = wait_series(client, r.json()["id"])

    assert data["status"] == "completed", data["error"]
    assert data["done_runs"] == 6
    pairs = sorted((row["mode"], row["seed"]) for row in data["runs"])
    assert pairs == sorted((m, s) for m in ("fixed", "adaptive") for s in (100, 101, 102))
    # каждый прогон — отдельная запись, ничего не перезаписано
    run_ids = [row["run_id"] for row in data["runs"]]
    assert len(set(run_ids)) == 6
    with SessionLocal() as db:
        for run_id in run_ids:
            run = db.get(SimulationRun, run_id)
            assert run.status.value == "completed" and run.model_time_s >= 60 - 1e-6
            assert run.started_by == "analyst" and run.summary["series_id"] == data["id"]
            times = db.scalars(select(RunState.model_time_s).where(RunState.run_id == run_id)
                               .order_by(RunState.model_time_s)).all()
            assert times[0] == 0 and times[-1] >= 60 - 1e-6 and len(times) >= 5  # снимки по интервалу
    # разные потоки дают разные результаты
    fixed = [row["metrics"] for row in data["runs"] if row["mode"] == "fixed"]
    assert len({(m["completed_trips"], m["queue_vehicles"]) for m in fixed}) > 1 or len(fixed) == 1

    agg = {a["mode"]: a for a in data["aggregates"]}
    assert set(agg) == {"fixed", "adaptive"} and agg["fixed"]["runs"] == 3
    q = agg["fixed"]["metrics"]["completed_trips"]
    assert q["n"] == 3 and q["min"] <= q["mean"] <= q["max"] and q["std"] >= 0

    # прогоны видны в общем списке запусков и в CSV
    listed = {run["id"] for run in client.get("/api/runs?limit=500").json()}
    assert set(run_ids) <= listed
    csv = client.get(f"/api/experiments/{data['id']}/csv")
    assert csv.status_code == 200 and "Разброс" in csv.text and "Адаптивный" in csv.text
    assert any(s["id"] == data["id"] for s in client.get("/api/experiments").json())

    # повтор того же сочетания создаёт новые записи, старые не меняются
    again = wait_series(client, client.post("/api/experiments", json={
        "scenario": "S1", "modes": ["fixed"], "seed_start": 100, "runs": 1, "duration_s": 60}).json()["id"])
    assert again["runs"][0]["run_id"] not in run_ids
    assert again["runs"][0]["metrics"] == fixed[0]  # тот же seed — тот же результат
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SimulationRun)
                         .where(SimulationRun.id.in_(run_ids))) == 6
    login(client, "admin")


def test_series_validation(client):
    def post(**body):
        return client.post("/api/experiments", json={"scenario": "S1", "runs": 1, "duration_s": 60, **body})
    assert post(scenario="NOPE").status_code == 400
    assert post(modes=["turbo"]).status_code == 400
    assert post(runs=0).status_code == 422
    assert post(runs=11).status_code == 422
    assert post(duration_s=10).status_code == 422
    client.post("/api/auth/logout")
    assert post().status_code == 401
    login(client, "admin")


def test_aggregate_mean_and_spread():
    rows = [{"mode": "fixed", "status": "completed", "metrics": {"completed_trips": v}} for v in (10, 20, 30)]
    rows.append({"mode": "fixed", "status": "stopped", "metrics": {"completed_trips": 1000}})
    result = aggregate(rows, ["fixed", "adaptive"])
    trips = result[0]["metrics"]["completed_trips"]
    assert trips == {"mean": 20.0, "std": 10.0, "min": 10, "max": 30, "n": 3}
    assert result[1]["runs"] == 0 and result[1]["metrics"]["completed_trips"] is None


def test_series_runs_work_in_mode_comparison(client):
    """Прогоны серии с одним seed сравниваются существующим сравнением режимов."""
    data = wait_series(client, client.post("/api/experiments", json={
        "scenario": "S2", "runs": 1, "seed_start": 7, "duration_s": 60}).json()["id"])
    assert data["status"] == "completed", data["error"]
    ids = [row["run_id"] for row in data["runs"]]
    r = client.post("/api/analytics/comparison", json={"run_ids": ids})
    assert r.status_code == 200, r.text
    assert {row["run"]["mode"] for row in r.json()["rows"]} == {"fixed", "adaptive", "coordinated"}
