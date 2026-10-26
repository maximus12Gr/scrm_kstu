"""The real web page controls a real API/model against an isolated disk database."""

import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def live_page(tmp_path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "DATABASE_URL": "sqlite:///" + (tmp_path / "browser.db").as_posix()}
    with (tmp_path / "server.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", "backend",
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, stdout=log, stderr=log,
        )
        try:
            deadline = time.monotonic() + 25
            while True:
                try:
                    with urlopen(url + "/api/health", timeout=1) as response:
                        assert response.status == 200
                    break
                except (URLError, OSError):
                    if process.poll() is not None or time.monotonic() > deadline:
                        pytest.fail((tmp_path / "server.log").read_text(encoding="utf-8"))
                    time.sleep(0.1)
            with sync_api.sync_playwright() as p:
                channel = os.environ.get("PLAYWRIGHT_CHROMIUM_CHANNEL")
                browser = p.chromium.launch(**({"channel": channel} if channel else {}))
                page = browser.new_page(viewport={"width": 1440, "height": 1000})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(url)
                page.wait_for_function("!document.getElementById('sim-start').disabled")
                yield page
                assert not errors, errors
                browser.close()
        finally:
            process.terminate()
            process.wait(timeout=10)


def test_controls_drive_model_and_save_run(live_page):
    page = live_page
    assert page.locator(".junction").count() == 9
    assert page.locator("#network .car").count() == 0
    page.select_option("#scenario", "S2")
    page.fill("#seed", "77")
    page.locator('[data-speed="10"]').click()
    page.wait_for_function("document.querySelector('[data-speed=\"10\"]').getAttribute('aria-pressed') === 'true' && !document.getElementById('sim-start').disabled")
    page.locator("#sim-start").click()
    page.wait_for_function("document.querySelectorAll('#network .car').length > 0")
    page.locator(".junction").nth(4).click()
    assert "Фиксированный" in page.locator("#details").inner_text()
    assert page.locator(".signal-ns").count() == 9
    page.locator("#sim-pause").click()
    page.wait_for_function("document.getElementById('simulation-status').textContent === 'Пауза' && !document.getElementById('sim-start').disabled")
    frozen_time = page.locator("#model-time").inner_text()
    frozen_cars = page.locator("#network .car").evaluate_all("cars => cars.map(c => c.getAttribute('transform'))")
    page.wait_for_timeout(800)
    assert page.locator("#model-time").inner_text() == frozen_time
    assert page.locator("#network .car").evaluate_all("cars => cars.map(c => c.getAttribute('transform'))") == frozen_cars
    assert page.locator("#sim-start").inner_text() == "Продолжить"
    page.locator("#sim-start").click()
    page.wait_for_function("!document.getElementById('sim-pause').disabled")
    page.locator("#sim-reset").click()
    page.wait_for_function("document.getElementById('simulation-status').textContent === 'Готово к запуску' && !document.getElementById('sim-start').disabled")
    assert page.locator("#network .car").count() == 0
    page.locator('[data-page="analytics"]').click()
    page.wait_for_selector("#runs-list tr")
    assert "77" in page.locator("#runs-list").inner_text()
    assert "Остановлен" in page.locator("#runs-list").inner_text()
    page.get_by_role("button", name="Результат запуска 1").click()
    page.wait_for_selector("#run-details:visible")
    assert "Seed: 77" in page.locator("#run-details").inner_text()
    page.reload()
    page.locator('[data-page="analytics"]').click()
    page.wait_for_selector("#runs-list tr")
    assert "77" in page.locator("#runs-list").inner_text()


def test_disconnect_blocks_controls_and_reconnects(live_page):
    page = live_page
    page.route("**/api/simulation/state", lambda route: route.abort())
    page.wait_for_function("document.getElementById('source').textContent === 'Нет связи с сервером'")
    assert page.locator("#sim-start").is_disabled()
    assert page.locator("#sim-pause").is_disabled()
    page.unroute("**/api/simulation/state")
    page.wait_for_function("!document.getElementById('sim-start').disabled")
    assert page.locator("#simulation-error").inner_text() == ""
