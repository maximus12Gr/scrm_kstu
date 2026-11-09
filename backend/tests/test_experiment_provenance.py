"""An experiment retains the inputs needed to compare real saved runs fairly."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.fixture
def experiment_client(client):
    assert client.post("/api/auth/login", json={
        "username": "admin", "password": "admin123",
    }).status_code == 200
    assert client.post("/api/simulation/reset").status_code == 200
    previous_bounds = client.get("/api/settings/signals").json()
    assert client.put("/api/settings/signals", json={
        "min_green_s": 15, "max_green_s": 60,
    }).status_code == 200
    yield client
    assert client.post("/api/simulation/reset").status_code == 200
    assert client.put("/api/settings/signals", json=previous_bounds).status_code == 200


def start_paused(client, *, mode="fixed", seed=42, speed=1):
    response = client.post("/api/simulation/start", json={
        "scenario": "S2", "mode": mode, "seed": seed, "speed": speed,
    })
    assert response.status_code == 200, response.text
    assert client.post("/api/simulation/pause").status_code == 200
    return response.json()["run"]["id"], client.get("/api/simulation/state").json()["state"]


def saved_states(client, run_id):
    response = client.get(f"/api/runs/{run_id}/states")
    assert response.status_code == 200, response.text
    return response.json()


def test_all_modes_and_viewing_speeds_share_the_same_experimental_inputs(experiment_client):
    client = experiment_client
    signatures = []
    for mode, speed in (("fixed", 1), ("adaptive", 5), ("coordinated", 10)):
        run_id, state = start_paused(client, mode=mode, speed=speed)
        provenance = state["_experiment"]
        assert provenance["version"] == 1
        assert provenance["changed"] is False
        assert len(provenance["signature"]) == 64
        assert provenance["signal_defaults"]["min_green_s"] == 15
        assert provenance["signal_defaults"]["max_green_s"] == 60
        assert provenance["sim_dt"] > 0
        signatures.append(provenance["signature"])
        with client.websocket_connect("/ws/state") as connection:
            message = connection.receive_json()
            assert message["status"] == "paused"
            assert message["state"]["_experiment"] == provenance
        assert client.post("/api/simulation/reset").status_code == 200
        states = saved_states(client, run_id)
        assert states[0]["model_time_s"] == 0
        assert all(snapshot["state"]["_experiment"] == provenance for snapshot in states)
    assert len(set(signatures)) == 1


def test_seed_and_changed_settings_separate_runs_even_on_the_same_network(experiment_client):
    client = experiment_client
    network_id = client.get("/api/network").json()["id"]
    _, baseline = start_paused(client, seed=42)
    client.post("/api/simulation/reset")
    _, different_seed = start_paused(client, seed=43)
    client.post("/api/simulation/reset")
    assert client.put("/api/settings/signals", json={
        "min_green_s": 20, "max_green_s": 50,
    }).status_code == 200
    _, different_settings = start_paused(client, seed=42)
    assert client.get("/api/network").json()["id"] == network_id
    assert len({state["_experiment"]["signature"] for state in (
        baseline, different_seed, different_settings,
    )}) == 3
    assert different_settings["_experiment"]["signal_defaults"]["min_green_s"] == 20


def test_saving_unchanged_bounds_does_not_invalidate_a_prepared_or_running_experiment(experiment_client):
    client = experiment_client
    params = {"scenario": "S2", "seed": 42, "mode": "adaptive", "speed": 1}
    assert client.post("/api/simulation/prepare", json=params).status_code == 200
    prepared = client.get("/api/simulation/state").json()["state"]["_experiment"]
    assert client.put("/api/settings/signals", json={
        "min_green_s": 15.0, "max_green_s": 60.0,
    }).status_code == 200
    assert client.get("/api/simulation/state").json()["state"]["_experiment"] == prepared
    started = client.post("/api/simulation/start", json=params)
    assert started.status_code == 200, started.text
    assert client.post("/api/simulation/pause").status_code == 200
    assert client.put("/api/settings/signals", json={
        "min_green_s": 15, "max_green_s": 60,
    }).status_code == 200
    assert client.get("/api/simulation/state").json()["state"]["_experiment"] == prepared
    assert saved_states(client, started.json()["run"]["id"])[-1]["state"]["_experiment"] == prepared


def test_paused_settings_change_is_saved_at_the_same_time_and_cannot_be_undone(experiment_client):
    client = experiment_client
    run_id, initial = start_paused(client, mode="adaptive")
    before = saved_states(client, run_id)
    assert client.put("/api/settings/signals", json={
        "min_green_s": 20, "max_green_s": 50,
    }).status_code == 200
    changed = client.get("/api/simulation/state").json()["state"]
    assert changed["time_s"] == initial["time_s"]
    assert changed["_experiment"]["changed"] is True
    assert changed["_experiment"]["signature"] == initial["_experiment"]["signature"]
    # Original settings describe the start; the flag records intervening changes.
    assert changed["_experiment"]["signal_defaults"] == initial["_experiment"]["signal_defaults"]
    after = saved_states(client, run_id)
    assert len(after) == len(before) + 1
    assert after[-1]["model_time_s"] == before[-1]["model_time_s"]
    assert after[-1]["state"]["_experiment"]["changed"] is True
    assert client.put("/api/settings/signals", json={
        "min_green_s": 15, "max_green_s": 60,
    }).status_code == 200
    assert client.get("/api/simulation/state").json()["state"]["_experiment"]["changed"] is True
    assert client.post("/api/simulation/reset").status_code == 200
    assert saved_states(client, run_id)[-1]["state"]["_experiment"]["changed"] is True
    _, new_state = start_paused(client, mode="adaptive")
    assert new_state["_experiment"]["changed"] is False
    assert new_state["_experiment"]["signature"] == initial["_experiment"]["signature"]


def test_prepared_experiment_requires_reload_after_settings_change(experiment_client):
    client = experiment_client
    params = {"scenario": "S2", "seed": 42, "mode": "adaptive", "speed": 1}
    assert client.post("/api/simulation/prepare", json=params).status_code == 200
    before = client.get("/api/simulation/state").json()["state"]["_experiment"]
    assert client.put("/api/settings/signals", json={
        "min_green_s": 20, "max_green_s": 50,
    }).status_code == 200
    rejected = client.post("/api/simulation/start", json=params)
    assert rejected.status_code == 409
    assert "Загрузите ситуацию заново" in rejected.json()["detail"]
    assert client.get("/api/simulation/status").json()["run"] is None
    assert client.post("/api/simulation/prepare", json=params).status_code == 200
    after = client.get("/api/simulation/state").json()["state"]["_experiment"]
    assert after["signature"] != before["signature"]
    assert after["changed"] is False
    assert client.post("/api/simulation/start", json=params).status_code == 200


def test_changed_provenance_survives_a_server_process_restart(tmp_path):
    database = tmp_path / "experiment.db"
    environment = {**os.environ, "DATABASE_URL": "sqlite:///" + database.as_posix(),
                   "PYTHONDONTWRITEBYTECODE": "1"}
    backend = Path(__file__).resolve().parents[1]

    def run_process(source):
        process = subprocess.run([sys.executable, "-X", "utf8", "-c", source], cwd=backend,
                                 env=environment, capture_output=True, text=True,
                                 encoding="utf-8", timeout=30)
        assert process.returncode == 0, process.stderr
        return json.loads(process.stdout)

    before = run_process('''
import json
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    assert client.post('/api/auth/login', json={'username':'admin','password':'admin123'}).status_code == 200
    run_id = client.post('/api/simulation/start', json={'mode':'adaptive','seed':71}).json()['run']['id']
    assert client.post('/api/simulation/pause').status_code == 200
    assert client.put('/api/settings/signals', json={'min_green_s':20,'max_green_s':50}).status_code == 200
    assert client.put('/api/settings/signals', json={'min_green_s':15,'max_green_s':60}).status_code == 200
    provenance = client.get('/api/simulation/state').json()['state']['_experiment']
    assert provenance['changed'] is True
    assert client.post('/api/simulation/reset').status_code == 200
print(json.dumps({'run_id':run_id, 'provenance':provenance}))
''')
    after = run_process(f'''
import json
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    assert client.post('/api/auth/login', json={{'username':'admin','password':'admin123'}}).status_code == 200
    states = client.get('/api/runs/{before['run_id']}/states').json()
    status = client.get('/api/runs/{before['run_id']}').json()['status']
    provenance = states[-1]['state']['_experiment']
print(json.dumps({{'status':status, 'provenance':provenance}}))
''')
    assert after["status"] == "stopped"
    assert after["provenance"] == before["provenance"]


def test_pausing_at_different_times_preserves_common_periodic_measurements(monkeypatch):
    """Pause snapshots must not shift the measurement grid for fair comparisons."""
    from app.config import settings
    from app.simulation.manager import SimulationManager

    network = json.loads(settings.network_file.read_text(encoding="utf-8"))
    monkeypatch.setattr(settings, "snapshot_interval", 5.0)
    recorded_times = []

    async def exercise_runs():
        for index, mode in enumerate(("fixed", "adaptive", "coordinated"), start=1):
            model = SimulationManager()
            saved = []

            async def controlled_loop():
                # Drive the actual engine below, independently of wall-clock speed.
                await asyncio.Event().wait()

            monkeypatch.setattr(model, "_loop", controlled_loop)
            monkeypatch.setattr(model, "_db_create_run", lambda *args: 1)
            monkeypatch.setattr(model, "_db_update_run", lambda *args: None)
            monkeypatch.setattr(model, "_db_finish_run", lambda *args: None)
            monkeypatch.setattr(model, "_db_save_state",
                                lambda run_id, time_s, state, saved=saved: saved.append(time_s))
            await model.start(1, network, "S2", 42, mode)
            try:
                # All pauses precede the first regular measurement, at 1, 2, 3 s.
                # End times differ too, so a shared final snapshot cannot mask drift.
                for tick in range(1, 120 + index + 1):
                    model.engine.step(0.1)
                    if tick == index * 10:
                        await model.pause()
                        assert saved[-1] == index
                        await model.resume()
                    await model._save_snapshot()
                await model.reset()
            finally:
                await model.shutdown()
            assert {0, index, 5, 10} <= set(saved), saved
            assert index + 5 not in saved, saved
            recorded_times.append(set(saved))

    asyncio.run(exercise_runs())
    assert {0, 5, 10} <= set.intersection(*recorded_times)
