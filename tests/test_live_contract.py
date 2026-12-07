"""Trace one vehicle from browser commands through live server frames into SVG."""

import hashlib
import json
from pathlib import Path
import time

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def live_network(live_network):
    # Only one entry is active so vehicle 1 can be followed without guessing.
    # The inherited fixture uses a short, explicitly test-only signal plan.
    network = json.loads(live_network.read_text(encoding="utf-8"))
    network["turn_probabilities"] = {"straight": 1, "right": 0, "left": 0}
    # Short fixed stages (turns, straight, turns per axis) so vehicle 1 meets a red light
    # and a later green within the test timeout; production stages are 15/30/15 s.
    network["signal_defaults"]["fixed_stage_green_s"] = [3, 5, 3]
    for scenario in network["scenarios"].values():
        scenario["entry_rates_veh_h"] = {"N1": 3600}
    live_network.write_text(json.dumps(network, ensure_ascii=False), encoding="utf-8")
    return live_network


def _vehicle(message, vehicle_id=1):
    return next((car for car in (message.get("state") or {}).get("vehicles", [])
                 if car["id"] == vehicle_id), None)


def _wait_for(page, condition, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        page.wait_for_timeout(30)
    raise AssertionError("The live API/WebSocket/DOM contract did not reach the expected state")


def _command(page, button, endpoint):
    with page.expect_response(lambda response: response.url.endswith(endpoint)
                              and response.request.method == "POST") as response:
        page.locator(button).click()
    assert response.value.status == 200
    return response.value.json()


def _paused_contract(page, frames):
    page.wait_for_function("document.getElementById('simulation-status').textContent === 'Пауза' && !document.getElementById('sim-start').disabled")
    api = page.request.get("/api/simulation/state").json()
    websocket = _wait_for(page, lambda: next((frame for frame in reversed(frames)
        if frame["status"] == "paused" and frame["run"]["model_time_s"] == api["run"]["model_time_s"]), None))
    assert websocket == api
    assert page.locator("#live-cars").inner_text() == str(api["state"]["stats"]["vehicles_in_network"])
    assert page.locator("#network .car").count() == len(api["state"]["vehicles"])
    assert page.locator("#network .pedestrian").count() == len(api["state"]["pedestrians"])
    for car in api["state"]["vehicles"]:
        node = page.locator(f'.car[data-vehicle-id="{car["id"]}"]')
        assert node.get_attribute("data-road") == car["road"]
        assert node.get_attribute("data-location") == ("junction" if car.get("junction") else "road")
    return api


def test_ui_commands_ws_and_one_car_follow_the_same_server_state(live_page):
    page = live_page
    frames, posts = [], []

    def watch_socket(socket):
        if socket.url.endswith("/ws/state"):
            socket.on("framereceived", lambda payload: frames.append(json.loads(payload)))

    page.on("websocket", watch_socket)
    page.on("request", lambda request: posts.append(request.url.rsplit("/", 1)[-1])
            if request.method == "POST" and "/api/simulation/" in request.url else None)
    page.reload()
    page.wait_for_function("!document.getElementById('sim-start').disabled")
    _wait_for(page, lambda: frames and frames[-1]["status"] == "idle")
    page.locator('[data-speed="10"]').click()
    page.wait_for_function("!document.getElementById('sim-start').disabled")
    started = _command(page, "#sim-start", "/api/simulation/start")
    run_id = started["run"]["id"]

    def stopped_on_red():
        for frame in reversed(frames):
            car = _vehicle(frame)
            if (car and not car.get("junction") and car["road"] == "N1-I1"
                    and car["speed_kmh"] == 0 and car["pos_m"] >= 199
                    and frame["state"]["signals"]["I1"]["ns"] == "red"):
                return frame

    red_frame = _wait_for(page, stopped_on_red)
    _command(page, "#sim-pause", "/api/simulation/pause")
    first_pause = _paused_contract(page, frames)
    car = page.locator('.car[data-vehicle-id="1"]')
    frozen = car.get_attribute("transform")
    page.wait_for_timeout(350)
    assert car.get_attribute("transform") == frozen
    assert _vehicle(page.request.get("/api/simulation/state").json()) == _vehicle(first_pause)

    _command(page, "#sim-start", "/api/simulation/resume")

    def entered_on_green():
        for frame in frames:
            car = _vehicle(frame)
            if car and car.get("junction", {}).get("from_road") == "N1-I1":
                assert frame["state"]["signals"]["I1"]["ns"] == "green"
                return frame

    green_frame = _wait_for(page, entered_on_green)
    _command(page, "#sim-pause", "/api/simulation/pause")
    final = _paused_contract(page, frames)
    assert _vehicle(final) != _vehicle(first_pause)
    assert page.locator('.car[data-vehicle-id="1"]').get_attribute("transform") != frozen
    assert final["run"]["id"] == run_id
    assert {"start", "pause", "resume"} <= set(posts)
    assert page.request.get(f"/api/runs/{run_id}/states").json()[-1]["state"] == final["state"]
    network = page.request.get(f"/api/runs/{run_id}/network").json()
    assert network["id"] == final["run"]["network_id"]

    report_path = ROOT / "test-results" / "connection-check.json"
    report_path.parent.mkdir(exist_ok=True)
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
    report["isolated_browser"] = {
        "base_url": page.url.rstrip("/"), "database": "temporary isolated test database",
        "posts_observed": posts, "api_ws_equal_while_paused": True,
        "run_id": run_id, "network_id": network["id"],
        "model_time_s": final["state"]["time_s"], "vehicle_id": 1,
        "red_stop": {"time_s": red_frame["state"]["time_s"], "vehicle": _vehicle(red_frame)},
        "green_entry": {"time_s": green_frame["state"]["time_s"], "vehicle": _vehicle(green_frame)},
        "dom_cars": page.locator("#network .car").count(),
        "dom_pedestrians": page.locator("#network .pedestrian").count(),
        "state_sha256": hashlib.sha256(json.dumps(final["state"], sort_keys=True).encode()).hexdigest(),
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
