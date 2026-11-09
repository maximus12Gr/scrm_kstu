import time

from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import RunState, SimulationRun, User
from app.security import create_session_token, verify_password, verify_session_token


def wait_model_time(client, at_least: float, timeout: float = 10.0) -> float:
    deadline = time.time() + timeout
    while time.time() < deadline:
        t = client.get("/api/simulation/status").json()["run"]["model_time_s"]
        if t >= at_least:
            return t
        time.sleep(0.1)
    raise AssertionError(f"Модельное время не дошло до {at_least}")


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_web_and_api_share_one_server(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    assert client.get("/css/style.css").status_code == 200
    assert client.get("/js/app.js").status_code == 200
    assert client.get("/api/network").headers["content-type"] == "application/json"


def test_network_loaded_into_db(client):
    net = client.get("/api/network").json()
    assert len([n for n in net["nodes"] if n["type"] == "intersection"]) == 9
    assert len([r for r in net["roads"] if r["kind"] == "internal"]) == 24
    codes = {s["code"] for s in client.get("/api/scenarios").json()}
    assert codes == {"S1", "S2", "S3", "D_NS", "D_EW", "D_BLOCK", "D_BALANCED"}


def test_users_seeded_with_hashed_passwords(client):
    with SessionLocal() as db:
        users = {u.username: u for u in db.scalars(select(User))}
    assert {"admin", "dispatcher", "analyst"} <= users.keys()
    admin = users["admin"]
    assert admin.password_hash != "admin123"
    assert verify_password("admin123", admin.password_hash)
    assert not verify_password("wrong", admin.password_hash)
    assert verify_session_token(create_session_token("admin")) == "admin"
    assert verify_session_token(create_session_token("admin", expires_at=1)) is None
    assert verify_session_token("invalid.token") is None


def test_login_roles_and_admin_signal_settings(client):
    assert client.get("/api/network").status_code == 200
    client.cookies.clear()
    assert client.get("/api/network").status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401

    response = client.post("/api/auth/login", json={"username": "dispatcher", "password": "dispatcher123"})
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "dispatcher"
    assert client.get("/api/auth/me").json()["username"] == "dispatcher"
    assert client.put("/api/settings/signals", json={"min_green_s": 20, "max_green_s": 50}).status_code == 403
    assert client.post("/api/simulation/start", json={"mode": "adaptive"}).status_code == 200
    client.post("/api/simulation/reset")

    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    response = client.put("/api/settings/signals", json={"min_green_s": 20, "max_green_s": 50})
    assert response.status_code == 200, response.text
    assert response.json()["min_green_s"] == 20
    assert client.get("/api/settings/signals").json() == {"min_green_s": 20, "max_green_s": 50}
    assert client.post("/api/simulation/start", json={"mode": "adaptive"}).status_code == 200
    response = client.put("/api/settings/signals", json={"min_green_s": 22, "max_green_s": 35})
    assert response.status_code == 200, response.text
    signals = client.get("/api/simulation/state").json()["state"]["signals"]
    assert all(22 <= signal["green_s"] <= 35 for signal in signals.values())
    assert client.post("/api/simulation/reset").status_code == 200
    assert client.get("/api/settings/signals").json() == {"min_green_s": 22, "max_green_s": 35}
    assert client.put("/api/settings/signals", json={"min_green_s": 51, "max_green_s": 50}).status_code == 422


def test_full_lifecycle(client):
    assert client.post("/api/simulation/reset").status_code == 200
    r = client.post("/api/simulation/start", json={"scenario": "S2", "seed": 7, "speed": 10})
    assert r.status_code == 200, r.text
    run_id = r.json()["run"]["id"]

    # запись о запуске появилась в БД
    run = client.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "running" and run["scenario"] == "S2" and run["seed"] == 7

    # второй запуск поверх первого запрещён
    assert client.post("/api/simulation/start", json={}).status_code == 409

    # при x10 время модели идёт быстрее реального
    t0 = time.time()
    wait_model_time(client, 12)
    assert time.time() - t0 < 5

    # пауза: время модели стоит
    assert client.post("/api/simulation/pause").json()["status"] == "paused"
    t_paused = client.get("/api/simulation/status").json()["run"]["model_time_s"]
    time.sleep(0.5)
    assert client.get("/api/simulation/status").json()["run"]["model_time_s"] == t_paused
    assert client.get(f"/api/runs/{run_id}").json()["status"] == "paused"

    # продолжение и смена скорости
    assert client.post("/api/simulation/resume").json()["status"] == "running"
    assert client.post("/api/simulation/speed", json={"speed": 5}).json()["speed"] == 5
    assert client.post("/api/simulation/speed", json={"speed": 3}).status_code == 400

    # состояние доступно и содержит светофоры и машины
    state = client.get("/api/simulation/state").json()["state"]
    assert set(state["signals"]) == {f"I{i}" for i in range(1, 10)}
    assert "vehicles" in state and "stats" in state

    # сброс: запуск закрыт, итоги и снимки сохранены
    assert client.post("/api/simulation/reset").json()["status"] == "idle"
    run = client.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "stopped"
    assert run["finished_at"] is not None
    assert run["summary"]["model_time_s"] > 0
    with SessionLocal() as db:
        n = db.scalar(select(func.count()).select_from(RunState).where(RunState.run_id == run_id))
    assert n >= 2
    states = client.get(f"/api/runs/{run_id}/states").json()
    assert states[0]["model_time_s"] == 0
    assert any(s["state"]["vehicles"] for s in states)
    directions = states[-1]["state"]["intersections"]["I5"]
    assert {"NS", "EW"} == directions.keys()
    assert {"queue", "avg_wait_s", "avg_speed_kmh", "downstream_occupancy"} <= directions["NS"].keys()


def test_bad_requests(client):
    client.post("/api/simulation/reset")
    assert client.post("/api/simulation/start", json={"scenario": "S9"}).status_code == 400
    coordinated = client.post("/api/simulation/start", json={"mode": "coordinated"})
    assert coordinated.status_code == 200, coordinated.text
    assert coordinated.json()["run"]["mode"] == "coordinated"
    client.post("/api/simulation/reset")
    assert client.post("/api/simulation/pause").status_code == 409
    assert client.get("/api/runs/999999").status_code == 404


def test_websocket_stream(client):
    client.post("/api/simulation/reset")
    with client.websocket_connect("/ws/state") as ws:
        first = ws.receive_json()
        assert first["type"] == "state" and first["status"] == "idle"
        client.post("/api/simulation/start", json={"scenario": "S1", "seed": 1, "speed": 10})
        times = []
        for _ in range(6):
            msg = ws.receive_json()
            if msg["state"]:
                times.append(msg["state"]["time_s"])
        assert len(times) >= 3 and times[-1] > times[0]
    client.post("/api/simulation/reset")


def test_runs_listed(client):
    runs = client.get("/api/runs").json()
    assert len(runs) >= 2
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SimulationRun)) == len(runs)


def test_active_network_is_current_config(client):
    """Старая версия сети, добавленная позже, не должна становиться активной после перезапуска."""
    from datetime import datetime, timezone

    from app.models import Network
    from app import network_loader
    from app.network_loader import get_active_network, load_network_file

    with SessionLocal() as db:
        current = get_active_network(db)
        old = Network(name="old", version=99, checksum="old-format", turn_probabilities={}, signal_defaults={},
                      scenarios={"S1": {"name": "x", "duration_s": 3600}}, raw={"nodes": []},
                      loaded_at=datetime.now(timezone.utc))
        db.add(old)
        db.commit()
        network_loader._active_network_id = old.id
        assert get_active_network(db).id == old.id  # имитация базы после запуска другой версии кода
        assert load_network_file(db).id == current.id  # перезапуск сервера с текущими config/
        assert get_active_network(db).id == current.id
        db.delete(old)
        db.commit()
    assert client.get("/api/scenarios").status_code == 200
