"""Browser controls, lamps and pedestrians use the same real server state."""


def set_speed(page, speed):
    page.locator(f'[data-speed="{speed}"]').click()
    page.wait_for_function(
        "speed => document.querySelector(`[data-speed=\"${speed}\"]`).getAttribute('aria-pressed') === 'true' && !document.getElementById('sim-start').disabled",
        arg=speed)


def pause(page):
    page.locator("#sim-pause").click()
    page.wait_for_function("document.getElementById('simulation-status').textContent === 'Пауза' && !document.getElementById('sim-start').disabled")


def resume(page):
    page.locator("#sim-start").click()
    page.wait_for_function("!document.getElementById('sim-pause').disabled")


def transforms(page):
    return page.locator("#network .car, #network .pedestrian").evaluate_all(
        "els => els.map(e => [e.getAttribute('data-id'), e.getAttribute('transform')])")


def test_controls_drive_model_and_save_run(live_page):
    page = live_page
    assert page.locator(".junction").count() == 9
    assert page.locator("#network .car").count() == 0
    page.select_option("#scenario", "S2")
    page.fill("#seed", "77")
    set_speed(page, 10)
    page.locator("#sim-start").click()
    page.wait_for_function("document.querySelectorAll('#network .car').length > 0")
    page.locator(".junction").nth(4).locator('circle').first.click()
    assert "Фиксированный" in page.locator("#details").inner_text()
    assert page.locator(".traffic-signal-lamp.light-active").count() == 36
    pause(page)
    frozen_time, frozen_positions = page.locator("#model-time").inner_text(), transforms(page)
    page.wait_for_timeout(800)
    assert page.locator("#model-time").inner_text() == frozen_time
    assert transforms(page) == frozen_positions
    assert page.locator("#sim-start").inner_text() == "Продолжить"
    resume(page)
    page.locator("#sim-reset").click()
    page.wait_for_function("document.getElementById('simulation-status').textContent === 'Готово к запуску' && !document.getElementById('sim-start').disabled")
    assert page.locator("#network .car").count() == 0
    assert page.locator("#network .pedestrian").count() == 0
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
    page.context.set_offline(True)
    page.wait_for_function("document.getElementById('source').textContent === 'Нет связи с сервером'")
    assert page.locator("#sim-start").is_disabled()
    assert page.locator("#sim-pause").is_disabled()
    page.context.set_offline(False)
    page.wait_for_function("!document.getElementById('sim-start').disabled")
    assert page.locator("#simulation-error").inner_text() == ""


def test_pedestrians_wait_on_red_then_really_cross_and_freeze_on_pause(live_page):
    page = live_page
    page.locator("#sim-start").click()
    waiting = '.pedestrian[data-crosswalk-id="I5-N"]'
    page.wait_for_selector(waiting)
    assert page.locator(".pedestrian-signal").count() == 0
    assert page.locator(".pedestrian-head").count() == page.locator(".pedestrian").count()
    assert page.locator(".pedestrian-body").count() == page.locator(".pedestrian").count()
    assert all("rotate(" not in transform for transform in
               page.locator(".pedestrian").evaluate_all("els => els.map(e => e.getAttribute('transform'))"))
    assert page.locator('.crosswalk[data-crosswalk-id="I5-N"]').get_attribute("data-signal") == "stop"
    assert page.locator(waiting + '[data-status="waiting"]').count() == 2
    red_positions = page.locator(waiting).evaluate_all("els => els.map(e => e.getAttribute('transform'))")
    moving = '.pedestrian[data-crosswalk-id="I5-E"][data-status="crossing"]'
    page.wait_for_selector(moving)
    green_position = page.locator(moving).first.get_attribute("transform")
    page.wait_for_timeout(900)
    assert page.locator(waiting).evaluate_all("els => els.map(e => e.getAttribute('transform'))") == red_positions
    assert page.locator(moving).first.get_attribute("transform") != green_position
    assert page.locator(waiting + '[data-status="waiting"]').count() == 2
    pause(page)
    set_speed(page, 5)
    resume(page)
    page.wait_for_selector(waiting + '[data-status="crossing"]')
    assert page.locator('.crosswalk[data-crosswalk-id="I5-N"]').get_attribute("data-signal") == "walk"
    pause(page)
    message = page.request.get("/api/simulation/state").json()
    assert any(person["crosswalk_id"] == "I5-N" and person["status"] == "crossing"
               for person in message["state"]["pedestrians"])
    frozen_positions = transforms(page)
    page.wait_for_timeout(700)
    assert transforms(page) == frozen_positions


def assert_lamps_match_backend(page):
    message = page.request.get("/api/simulation/state").json()
    signal = message["state"]["signals"]["I5"]
    active = page.locator('.traffic-signal-lamp.light-active[data-intersection="I5"]').evaluate_all(
        "els => els.map(e => [e.closest('.traffic-signal').dataset.heading, e.dataset.color])")
    assert sorted(active) == sorted(
        [[heading, direction["color"]] for heading, direction in signal["directions"].items()])
    arrows = page.locator('.traffic-turn[data-intersection="I5"]').evaluate_all(
        "els => els.map(e => [e.dataset.heading, e.dataset.turn, e.dataset.color])")
    assert sorted(arrows) == sorted(
        [[heading, turn, movement["color"]]
         for heading, direction in signal["directions"].items()
         for turn, movement in direction["movements"].items()])
    return signal


def test_actual_green_yellow_all_red_and_cross_direction_lamps(live_page):
    page = live_page
    set_speed(page, 1)
    page.locator("#sim-start").click()
    page.wait_for_selector('.traffic-signal-lamp.light-active.green[data-direction="NS"]', state="attached")
    page.wait_for_selector('.traffic-signal-lamp.light-active.yellow[data-direction="NS"]', state="attached",
                            timeout=60000)  # fixed plan: the straight-stage yellow starts at 49 s
    pause(page)
    assert assert_lamps_match_backend(page)["ns"] == "yellow"
    set_speed(page, 1)
    resume(page)
    page.wait_for_function("Array.from(document.querySelectorAll('.traffic-signal-lamp.light-active')).every(e => e.dataset.color === 'red')")
    pause(page)
    signal = assert_lamps_match_backend(page)
    assert signal["ns"] == signal["ew"] == "red"
    # Fixed plan: turns, straight, turns for North-South first; East-West gets green at 72 s.
    set_speed(page, 10)
    resume(page)
    page.wait_for_selector('.traffic-signal-lamp.light-active.green[data-direction="EW"]', state="attached")
    pause(page)
    assert assert_lamps_match_backend(page)["ew"] == "green"


def test_adaptive_mode_admin_settings_and_analyst_read_only_access(live_page):
    page = live_page
    page.locator('[data-page="settings"]').click()
    assert not page.locator("#admin-signal-settings").is_hidden()
    page.fill("#min-green", "20")
    page.fill("#max-green", "45")
    page.locator("#signal-settings-form button").click()
    page.wait_for_function("document.getElementById('signal-settings-message').textContent.includes('20–45')")
    page.locator('[data-page="map"]').click()
    page.select_option("#mode", "adaptive")
    page.locator("#sim-start").click()
    page.wait_for_function("document.querySelector('#network .traffic-signal-lamp.light-active.green') !== null")
    message = page.request.get("/api/simulation/state").json()
    assert message["run"]["mode"] == "adaptive"
    assert message["state"]["signals"]["I5"]["mode"] == "adaptive"
    assert 20 <= message["state"]["signals"]["I5"]["green_s"] <= 45
    page.locator("#sim-reset").click()
    page.wait_for_function("document.getElementById('simulation-status').textContent === 'Готово к запуску'")

    page.locator("#logout").click()
    page.locator("#login-username").fill("analyst")
    page.locator("#login-password").fill("analyst123")
    page.locator("#login-form button[type=submit]").click()
    page.wait_for_function("document.getElementById('current-user').textContent.includes('Аналитик')")
    assert page.locator("#sim-start").is_disabled()
    assert page.locator("#admin-signal-settings").is_hidden()
    assert page.request.post("/api/simulation/reset").status == 403
    assert page.request.put("/api/settings/signals", data={"min_green_s": 10, "max_green_s": 20}).status == 403


def test_logged_out_page_stops_polling_protected_endpoints(live_page):
    page = live_page
    protected_requests = []
    page.on("request", lambda request: protected_requests.append(request.url)
            if request.url.endswith("/api/network") or request.url.endswith("/api/scenarios") else None)
    page.locator("#logout").click()
    page.wait_for_function("document.body.classList.contains('auth-required')")
    page.wait_for_timeout(2500)
    assert protected_requests == []
    assert page.locator("#login").is_visible()
