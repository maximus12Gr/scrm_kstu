"""Demonstration controls use real server vehicles before and after starting."""

from test_simulation_ui import transforms


def load_demo(page, scenario):
    page.select_option("#demo-preset", scenario)
    page.locator("#sim-load").click()
    page.wait_for_function("document.getElementById('simulation-status').textContent.includes('ожидает пуска') && !document.getElementById('sim-load').disabled")


def test_demo_load_freeze_reload_and_start(live_page, tmp_path):
    page = live_page
    page.select_option("#mode", "adaptive")
    load_demo(page, "D_NS")
    assert page.locator("#network .car").count() == 216
    assert page.locator("#scenario").input_value() == "D_NS"
    assert page.locator("#model-time").inner_text() == "00:00"
    assert page.locator("#sim-start").inner_text() == "Пуск"
    frozen = transforms(page)
    page.wait_for_timeout(350)
    assert transforms(page) == frozen
    page.reload()
    page.wait_for_function("!document.getElementById('sim-load').disabled")
    assert transforms(page) == frozen
    page.locator(".junction").nth(4).locator("circle").first.click()
    assert "Расчёт сейчас" in page.locator("#details").inner_text()
    assert "60 с" in page.locator("#details").inner_text()
    page.select_option("#demo-preset", "D_BLOCK")
    page.wait_for_timeout(1200)
    assert page.locator("#demo-preset").input_value() == "D_BLOCK"
    load_demo(page, "D_BLOCK")
    assert page.locator("#network .car").count() == 282
    assert "сокращено" in page.locator("#details").inner_text()
    page.screenshot(path=str(tmp_path / "demo-desktop.png"), full_page=True)
    load_demo(page, "D_NS")
    assert transforms(page) == frozen
    page.locator("#sim-start").click()
    page.wait_for_function("!document.getElementById('sim-pause').disabled")
    assert page.locator("#sim-load").is_disabled()
    page.wait_for_function("document.getElementById('model-time').textContent !== '00:00'")
    assert transforms(page) != frozen
    page.wait_for_function("Array.from(document.querySelectorAll('#network .car')).some(car => Number(car.dataset.vehicleId) > 216)")
    live = page.request.get("/api/simulation/state").json()["state"]
    assert any(car["id"] > 216 and car["road"].split('-')[0][0] in 'NSEW' for car in live["vehicles"])
    page.locator("#sim-reset").click()
    page.wait_for_function("!document.getElementById('sim-load').disabled")
    assert page.locator("#network .car").count() == 0
    # Switching mode and repeating the same preset preserves initial positions.
    page.select_option("#mode", "fixed")
    load_demo(page, "D_NS")
    assert transforms(page) == frozen
    assert "Фиксированный" in page.locator("#details").inner_text()


def test_demo_controls_fit_mobile(live_page, tmp_path):
    page = live_page
    page.set_viewport_size({"width": 390, "height": 844})
    page.select_option("#mode", "adaptive")
    load_demo(page, "D_EW")
    assert page.locator("#network .car").count() == 224
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.screenshot(path=str(tmp_path / "demo-mobile.png"), full_page=True)


def test_opposite_lights_and_turn_arrows_match_real_server(live_page, tmp_path):
    page = live_page
    page.select_option("#mode", "adaptive")
    load_demo(page, "D_BLOCK")
    lights = page.locator('.traffic-signal[data-intersection="I5"]')
    assert lights.count() == 4
    assert lights.locator('[data-turn="straight"]').count() == 4
    assert page.locator('.traffic-signal[data-intersection="I5"][data-heading="S"]').get_attribute("data-signal") == "red"
    assert page.locator('.traffic-signal[data-intersection="I5"][data-heading="N"]').get_attribute("data-signal") == "green"
    assert page.locator('.traffic-turn[data-intersection="I5"][data-heading="S"][data-turn="right"]').get_attribute("data-color") == "green"
    page.locator('.junction').nth(4).locator('circle').first.click()
    assert "↓ На юг" in page.locator("#details").inner_text()
    page.locator('[data-map-zoom="2"]').click()
    page.locator('#network').screenshot(path=str(tmp_path / 'directional-map.png'))
    page.screenshot(path=str(tmp_path / 'directional-desktop.png'), full_page=True)
    page.locator('#sim-start').click()
    page.wait_for_function("!document.getElementById('sim-pause').disabled && document.getElementById('model-time').textContent !== '00:00'")
    page.wait_for_function("['I5-I4', 'I5-I6'].includes(document.querySelector('#network .car[data-vehicle-id=\"1\"]')?.dataset.road)")
    page.locator('#sim-pause').click()
    page.wait_for_function("document.getElementById('simulation-status').textContent === 'Пауза' && !document.getElementById('sim-start').disabled")
    state = page.request.get('/api/simulation/state').json()['state']
    assert next(car for car in state['vehicles'] if car['id'] == 1)['road'] in ('I5-I4', 'I5-I6')
    signal = state['signals']['I5']
    for heading, direction in signal['directions'].items():
        assert page.locator(f'.traffic-signal[data-intersection="I5"][data-heading="{heading}"]').get_attribute('data-signal') == direction['color']
        for turn, movement in direction['movements'].items():
            assert page.locator(f'.traffic-turn[data-intersection="I5"][data-heading="{heading}"][data-turn="{turn}"]').get_attribute('data-color') == movement['color']
