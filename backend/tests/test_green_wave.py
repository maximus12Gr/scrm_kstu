"""Selected streets affect phases, vehicle progression, and saved runs."""

import json

import pytest

from app.config import settings
from app.simulation.green_wave import available_corridors, resolve_green_wave
from app.simulation.manager import manager
from app.simulation.traffic_engine import GAP_M, TrafficEngine, _Vehicle


@pytest.fixture
def network():
    return json.loads(settings.network_file.read_text(encoding="utf-8"))


def test_all_six_streets_in_both_directions_have_physical_offsets(network):
    corridors = available_corridors(network)
    assert len(corridors) == 12
    assert {item["direction"] for item in corridors} == {"N", "E", "S", "W"}
    for wave in corridors:
        engine = TrafficEngine(network, "S1", 42, "coordinated", wave["intersections"])
        assert engine.green_wave == {key: wave[key] for key in ("intersections", "direction", "axis", "offsets_s")}
        for node, offset in zip(wave["intersections"], wave["offsets_s"]):
            clock = engine._signal_clocks[node]
            lengths = (engine.green, engine.yellow, engine.all_red) * 2
            position = sum(lengths[:clock.phase]) + clock.elapsed
            assert position == pytest.approx((-offset) % engine.cycle)
    # Different road lengths/speeds have different delays, including reverse travel.
    wave = resolve_green_wave(network, ["I1", "I2", "I3"])
    assert wave["offsets_s"][1] > 22.5
    assert wave["offsets_s"][2] - wave["offsets_s"][1] > 21.6


@pytest.mark.parametrize("path", [["I4", "I5", "I6"], ["I8", "I5", "I2"]])
def test_five_cars_traverse_selected_street_without_stopping_at_later_lights(network, path):
    network["turn_probabilities"] = {"straight": 1, "left": 0, "right": 0}
    network["scenarios"]["S1"]["entry_rates_veh_h"] = {}
    network["pedestrian_defaults"] = {"enabled": False}
    engine = TrafficEngine(network, "S1", 42, "coordinated", path)
    entry = next(road for road in engine.roads.values() if road.to == path[0] and road.kind == "entry"
                 and road.heading == engine.green_wave["direction"])
    next_road = next(road.id for road in engine.roads.values() if road.frm == path[0] and road.to == path[1])
    engine.on_road[entry.id] = [_Vehicle(i + 1, entry.id, pos=entry.length - 0.5 - i * GAP_M,
                                      stopped=True, next_road=next_road) for i in range(5)]
    engine._next_id = 6
    engine.total_arrivals = 5
    later_incoming = {road.id for road in engine.roads.values() if road.frm in path and road.to in path[1:]
                      and road.heading == engine.green_wave["direction"]}
    crossed = set()
    for _ in range(2300):
        engine.step(0.1)
        for road_id in later_incoming:
            assert not any(car.stopped and car.pos > engine.roads[road_id].length - 5 for car in engine.on_road[road_id])
        for transit in engine.transits.values():
            if transit.intersection == path[-1]:
                crossed.add(transit.vehicle.id)
    assert crossed == {1, 2, 3, 4, 5}


def test_demo_initial_phases_do_not_override_the_selected_wave(network):
    path = ["I4", "I5", "I6"]
    a = TrafficEngine(network, "S1", 42, "coordinated", path)
    b = TrafficEngine(network, "D_EW", 42, "coordinated", path)
    assert [a._phase_signal(node) for node in path] == [b._phase_signal(node) for node in path]


@pytest.fixture
def wave_client(client):
    client.post('/api/auth/login', json={'username': 'admin', 'password': 'admin123'})
    client.post('/api/simulation/reset')
    yield client
    client.post('/api/auth/login', json={'username': 'admin', 'password': 'admin123'})
    client.post('/api/simulation/reset')


def test_selection_survives_preparation_start_and_saved_history(wave_client):
    c = wave_client
    original = c.get('/api/network').json()
    assert len(c.get('/api/green-wave/corridors').json()) == 12
    params = {'mode': 'coordinated', 'scenario': 'D_BALANCED', 'green_wave_corridor': ['I4', 'I5', 'I6']}
    prepared = c.post('/api/simulation/prepare', json=params)
    assert prepared.status_code == 200, prepared.text
    wave = prepared.json()['prepared']['green_wave']
    engine = manager.engine
    assert wave['intersections'] == params['green_wave_corridor']
    assert wave['axis'] == 'EW'
    assert c.get('/api/simulation/state').json()['state']['green_wave'] == wave
    changed = {**params, 'green_wave_corridor': ['I2', 'I5', 'I8']}
    assert c.post('/api/simulation/start', json=changed).status_code == 409
    started = c.post('/api/simulation/start', json=params)
    assert started.status_code == 200, started.text
    assert manager.engine is engine
    run_id = started.json()['run']['id']
    assert started.json()['run']['green_wave'] == wave
    assert c.get(f'/api/runs/{run_id}').json()['green_wave'] == wave
    assert c.get(f'/api/runs/{run_id}/states').json()[0]['state']['green_wave'] == wave
    assert c.get('/api/network').json() == original
    c.post('/api/simulation/reset')
    saved = c.get(f'/api/runs/{run_id}').json()
    assert saved['summary']['green_wave'] == saved['green_wave'] == wave


@pytest.mark.parametrize('corridor', [['I1', 'I5', 'I9'], ['I1', 'I3'], ['I1', 'I2', 'I1'], ['I1', 'missing']])
def test_invalid_corridors_are_rejected(wave_client, corridor):
    response = wave_client.post('/api/simulation/start', json={'mode': 'coordinated', 'green_wave_corridor': corridor})
    assert response.status_code == 400, response.text
    assert wave_client.get('/api/simulation/status').json()['status'] == 'idle'


def test_roles_and_legacy_preparation(wave_client):
    c = wave_client
    params = {'mode': 'coordinated', 'green_wave_corridor': ['I2', 'I5', 'I8']}
    for role, expected in [('analyst', 403), ('dispatcher', 200)]:
        c.post('/api/auth/login', json={'username': role, 'password': f'{role}123'})
        assert c.get('/api/green-wave/corridors').status_code == 200
        assert c.post('/api/simulation/prepare', json=params).status_code == expected
    c.post('/api/simulation/reset')
    assert c.post('/api/simulation/start', json={**params, 'mode': 'fixed'}).status_code == 400
    assert c.post('/api/simulation/prepare', json={'mode': 'coordinated'}).status_code == 200
    assert c.post('/api/simulation/start', json={'mode': 'coordinated', 'green_wave_corridor': ['I1', 'I2', 'I3']}).status_code == 200
