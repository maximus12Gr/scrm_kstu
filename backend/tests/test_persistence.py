"""Verify disk storage with separate application processes, not an in-memory mock."""

import json
import os
from pathlib import Path
import subprocess
import sys


BACKEND = Path(__file__).resolve().parents[1]


def _process(source, database):
    env = {**os.environ, "DATABASE_URL": "sqlite:///" + database.as_posix()}
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", source], cwd=BACKEND, env=env,
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_network_runs_and_snapshots_survive_process_restart(tmp_path):
    database = tmp_path / "persistent.db"
    first = _process('''
import json, time
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    assert client.post('/api/auth/login', json={'username':'admin','password':'admin123'}).status_code == 200
    started = client.post('/api/simulation/start', json={'scenario':'S2','seed':77,'speed':10})
    assert started.status_code == 200, started.text
    run_id = started.json()['run']['id']
    time.sleep(0.4)
    assert client.post('/api/simulation/pause').status_code == 200
    network_id = client.get('/api/network').json()['id']
print(json.dumps({'run_id':run_id,'network_id':network_id}))
''', database)
    assert database.is_file()
    second = _process('''
import json
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    assert client.post('/api/auth/login', json={'username':'admin','password':'admin123'}).status_code == 200
    runs = client.get('/api/runs').json()
    run = runs[0]
    states = client.get(f"/api/runs/{run['id']}/states").json()
    network = client.get('/api/network').json()
    print(json.dumps({'run':run,'states':states,'network':network,'status':client.get('/api/simulation/status').json()}))
''', database)
    assert second["network"]["id"] == first["network_id"]
    assert len(second["network"]["nodes"]) == 21
    assert len(second["network"]["roads"]) == 48
    assert second["run"]["id"] == first["run_id"]
    assert second["run"]["seed"] == 77
    assert second["run"]["status"] == "stopped"
    assert second["run"]["summary"]["model_time_s"] > 0
    assert second["states"][0]["model_time_s"] == 0
    assert second["states"][-1]["model_time_s"] > 0
    assert second["states"][-1]["state"]["pedestrians"]
    assert len(second["states"][-1]["state"]["crosswalks"]) == 36
    assert "lights" in second["states"][-1]["state"]["signals"]["I5"]
    assert second["status"]["status"] == "idle"


def test_changing_network_keeps_previous_runs_and_can_reload_old_version(tmp_path):
    result = _process('''
import json, tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.network_loader import load_network_file
with TestClient(app) as client:
    assert client.post('/api/auth/login', json={'username':'admin','password':'admin123'}).status_code == 200
    original = client.get('/api/network').json()['id']
    run_id = client.post('/api/simulation/start', json={}).json()['run']['id']
    client.post('/api/simulation/reset')
    raw = json.loads(settings.network_file.read_text(encoding='utf-8'))
    raw['version'] += 1
    raw['name'] = 'Updated network'
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'network.json'
        path.write_text(json.dumps(raw), encoding='utf-8')
        with SessionLocal() as db:
            changed = load_network_file(db, path).id
        assert client.get('/api/network').json()['id'] == changed
        assert client.get(f'/api/runs/{run_id}/network').json()['id'] == original
        with SessionLocal() as db:
            restored = load_network_file(db).id
    print(json.dumps({'original':original, 'changed':changed, 'restored':restored,
                      'active':client.get('/api/network').json()['id'],
                      'historical':client.get(f'/api/runs/{run_id}/network').json()['id'],
                      'run_network':client.get(f'/api/runs/{run_id}').json()['network_id']}))
''', tmp_path / "versions.db")
    assert result["changed"] != result["original"]
    assert result["restored"] == result["active"] == result["original"]
    assert result["run_network"] == result["original"]
    assert result["historical"] == result["original"]
