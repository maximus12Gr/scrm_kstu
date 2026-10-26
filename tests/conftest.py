"""A browser connected to a real server with its own network file and database."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from http.client import HTTPException
from urllib.error import URLError
from urllib.request import urlopen

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def live_network(tmp_path, request):
    network = json.loads((ROOT / "backend/data/network.json").read_text(encoding="utf-8"))
    # The shorter test plan exercises all real phases; production remains 90 s.
    network["signal_defaults"].update(green_s=15, yellow_s=3, all_red_s=1, cycle_s=38)
    network["pedestrian_defaults"].update(initial_waiting=2, arrival_rate_ped_h=0,
        crossing_length_m=6, walking_speed_m_s=2, clearance_buffer_s=2)
    for scenario in network["scenarios"].values():
        scenario["duration_s"] = 180
    options = getattr(request, "param", {})
    if options.get("close_road"):
        network["scenarios"]["S1"]["events"] = [
            {"road": options["close_road"], "at_s": 1, "duration_s": 120, "status": "closed"}]
    network_path = tmp_path / "network.json"
    network_path.write_text(json.dumps(network, ensure_ascii=False), encoding="utf-8")
    return network_path


@pytest.fixture()
def live_page(tmp_path, live_network):
    sync_api = pytest.importorskip("playwright.sync_api")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "DATABASE_URL": "sqlite:///" + (tmp_path / "browser.db").as_posix(),
           "NETWORK_FILE": str(live_network), "BROADCAST_INTERVAL": "0.1"}
    with (tmp_path / "server.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", "backend",
             "--host", "127.0.0.1", "--port", str(port)], cwd=ROOT, env=env, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 25
            while True:
                try:
                    with urlopen(url + "/api/health", timeout=1) as response:
                        assert response.status == 200
                    break
                except (URLError, OSError, HTTPException):
                    if process.poll() is not None or time.monotonic() > deadline:
                        pytest.fail((tmp_path / "server.log").read_text(encoding="utf-8"))
                    time.sleep(0.1)
            with sync_api.sync_playwright() as playwright:
                channel = os.environ.get("PLAYWRIGHT_CHROMIUM_CHANNEL")
                browser = playwright.chromium.launch(**({"channel": channel} if channel else {}))
                context = browser.new_context(base_url=url, viewport={"width": 1440, "height": 1100})
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(url)
                page.locator("#login-username").fill("admin")
                page.locator("#login-password").fill("admin123")
                page.locator("#login-form button[type=submit]").click()
                page.wait_for_function("!document.getElementById('sim-start').disabled")
                yield page
                assert not errors, errors
                browser.close()
        finally:
            process.terminate()
            process.wait(timeout=10)
