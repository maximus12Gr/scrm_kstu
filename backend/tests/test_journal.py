"""FR-23 (Байас, 100 %): журнал действий пользователей и решений алгоритмов, доступ по ролям."""
import time

from app.db import SessionLocal
from app.models import JournalEntry


def login(client, role):
    assert client.post("/api/auth/login", json={"username": role, "password": role + "123"}).status_code == 200


def journal(client, **params):
    response = client.get("/api/journal", params={"limit": 500, **params})
    assert response.status_code == 200, response.text
    return response.json()["entries"]


def actions(entries):
    return {entry["action"] for entry in entries}


def wait_time(client, at_least, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = client.get("/api/simulation/status").json()["run"]
        if run and run["model_time_s"] >= at_least:
            return
        time.sleep(0.1)
    raise AssertionError("Модельное время не дошло")


def test_user_actions_and_algorithm_decisions_are_logged(client):
    try:
        client.post("/api/simulation/reset")
        client.post("/api/auth/login", json={"username": "dispatcher", "password": "wrong"})
        login(client, "dispatcher")
        run_id = client.post("/api/simulation/start", json={"scenario": "S2", "mode": "adaptive", "speed": 10}
                             ).json()["run"]["id"]
        client.post("/api/simulation/speed", json={"speed": 5})
        client.post("/api/simulation/pause")
        client.post("/api/simulation/resume")
        client.post("/api/simulation/speed", json={"speed": 10})
        wait_time(client, 40)
        client.put("/api/roads/I5-I6/status", json={"run_id": run_id, "status": "slow"})
        assert client.post("/api/corridors", json={"run_id": run_id, "nodes": ["I1", "I2", "I3"],
                                                   "confirmed": True}).status_code == 200
        client.delete(f"/api/corridors/current?run_id={run_id}")
        client.post("/api/simulation/reset")
        login(client, "admin")
        client.put("/api/settings/signals", json={"min_green_s": 15, "max_green_s": 60})

        entries = journal(client)
        logged = actions(entries)
        assert {"login", "login_failed", "simulation_start", "simulation_speed", "simulation_pause",
                "simulation_resume", "simulation_reset", "road_status", "corridor_confirm",
                "corridor_cancel", "signal_bounds"} <= logged
        start = next(e for e in entries if e["action"] == "simulation_start")
        assert start["username"] == "dispatcher" and start["role"] == "dispatcher" and start["run_id"] == run_id
        assert "S2" in start["text"] and "адаптивный" in start["text"]
        failed = next(e for e in entries if e["action"] == "login_failed")
        assert failed["username"] == "dispatcher" and failed["role"] is None

        decisions = journal(client, category="algorithm", run_id=run_id)
        assert any(e["action"] == "adaptive_green" for e in decisions)
        green = next(e for e in decisions if e["action"] == "adaptive_green")
        assert green["username"] is None and green["model_time_s"] is not None
        assert {"intersection", "axis", "green_s", "queue", "cross_queue"} <= green["details"].keys()
        assert any(e["action"].startswith("corridor_") for e in decisions)  # этапы приоритетного проезда
    finally:
        login(client, "admin")
        client.post("/api/simulation/reset")


def test_access_to_the_journal_depends_on_role(client):
    login(client, "admin")
    client.put("/api/settings/signals", json={"min_green_s": 15, "max_green_s": 60})
    with SessionLocal() as db:
        db.add(JournalEntry(category="algorithm", action="adaptive_green", text="I5: зелёный", details={}))
        db.add(JournalEntry(category="user", action="series_start", username="analyst", text="Серия", details={}))
        db.commit()
    admin = actions(journal(client))
    assert {"login", "signal_bounds", "adaptive_green", "series_start"} <= admin

    login(client, "dispatcher")
    dispatcher = journal(client)
    assert "login" not in actions(dispatcher) and "signal_bounds" not in actions(dispatcher)
    assert {"adaptive_green", "series_start"} <= actions(dispatcher)

    login(client, "analyst")
    analyst = journal(client)
    assert all(e["category"] == "algorithm" or e["action"] == "series_start" for e in analyst)
    assert client.get("/api/journal", params={"category": "user"}).json()["entries"] == [
        e for e in analyst if e["category"] == "user"]
    assert client.get("/api/journal").json()["access"] == "решения алгоритмов и запуск экспериментов"

    client.post("/api/auth/logout")
    assert client.get("/api/journal").status_code == 401
    login(client, "admin")
    assert "logout" in actions(journal(client, username="analyst"))


def test_journal_filters_and_paging(client):
    login(client, "admin")
    first = journal(client, limit=2)
    assert len(first) == 2 and first[0]["id"] > first[1]["id"]
    older = journal(client, before_id=first[-1]["id"], limit=1)
    assert older and older[0]["id"] < first[-1]["id"]
    assert all(e["category"] == "user" for e in journal(client, category="user"))
    assert client.get("/api/journal", params={"category": "secret"}).status_code == 422
