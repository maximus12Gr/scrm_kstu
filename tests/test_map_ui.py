"""FR-24: inspect the real map, signals and configuration in a browser."""

from pathlib import Path

import pytest


def start_model(page, speed=10, scenario="S2"):
    page.select_option("#scenario", scenario)
    page.locator(f'[data-speed="{speed}"]').click()
    page.wait_for_function("!document.getElementById('sim-start').disabled")
    page.locator("#sim-start").click()
    page.wait_for_function("document.querySelectorAll('#network .car').length > 0")


def click_like_user(page, selector):
    """Hold the mouse while real model updates arrive, then release it."""
    target = page.locator(selector).first.locator('circle').first
    target.scroll_into_view_if_needed()
    box = target.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.wait_for_timeout(250)
    page.mouse.up()


def test_map_loads_real_network_and_three_lamp_lights(live_page):
    page = live_page
    network = page.request.get("/api/network").json()
    assert len([node for node in network["nodes"] if node["type"] == "intersection"]) == 9
    assert page.locator(".junction").count() == 9
    # Main now has one independent light on each approach and three movement
    # arrows per light, so opposing traffic can receive different permissions.
    assert page.locator(".traffic-signal").count() == 36
    assert page.locator(".traffic-signal-lamp").count() == 108
    assert page.locator(".traffic-signal-lamp.light-active").count() == 36
    assert page.locator(".traffic-turn").count() == 108
    assert page.locator(".pedestrian-signal").count() == 0
    assert page.locator(".crosswalk").count() == 36
    assert page.locator("[data-lane-divider]").count() == 2 * len(network["roads"])
    assert page.locator("[data-lane-arrow]").count() == 3 * 36
    assert page.locator(".zebra-stripe").count() > 36
    assert page.locator("#network .car").count() == 0
    assert page.locator("#network .pedestrian").count() == 0
    assert page.locator("#source").get_attribute("data-connected") == "true"
    for junction in ("I1", "I5", "I9"):
        assert sorted(page.locator(f'.traffic-signal[data-intersection="{junction}"]').evaluate_all(
            "els => els.map(e => e.dataset.side)")) == ["E", "N", "S", "W"]
        assert sorted(page.locator(f'.traffic-signal[data-intersection="{junction}"]').evaluate_all(
            "els => els.map(e => e.dataset.heading)")) == ["E", "N", "S", "W"]


def test_click_opens_card_while_model_updates(live_page):
    page = live_page
    start_model(page)
    for _ in range(3):
        click_like_user(page, ".junction >> nth=4")
        assert "I5" in page.locator("#details").inner_text()
        page.keyboard.press("Escape")
        assert "Нажмите" in page.locator("#details").inner_text()


def test_card_and_keyboard_show_actual_approaches(live_page):
    page = live_page
    start_model(page, speed=1)
    junction = page.get_by_role("button", name="Перекрёсток I5", exact=True)
    junction.focus()
    page.keyboard.press("Enter")
    assert page.locator("#details .approaches tr").count() == 5
    text = page.locator("#details").inner_text()
    for name in ("Север", "Восток", "Юг", "Запад", "Текущая фаза", "Фиксированный"):
        assert name in text
    page.get_by_role("button", name="Закрыть карточку").focus()
    page.wait_for_timeout(500)
    assert page.get_by_role("button", name="Закрыть карточку").evaluate("e => e === document.activeElement")
    page.keyboard.press("Enter")
    assert "Нажмите" in page.locator("#details").inner_text()


def test_congestion_colors_match_saved_model_state(live_page):
    page = live_page
    start_model(page)
    page.wait_for_function("Number(document.getElementById('live-stopped').textContent) > 0")
    page.locator("#sim-pause").click()
    page.wait_for_function("document.getElementById('simulation-status').textContent === 'Пауза'")
    message = page.request.get("/api/simulation/state").json()
    network = page.request.get("/api/network").json()
    expected = []
    for road in network["roads"]:
        live = message["state"]["roads"][road["code"]]
        ratio = live["stopped"] / road["capacity_veh"]
        expected.append("#94a3b8" if live["status"] == "closed" else
                        "#219477" if ratio < .3 else "#e1ad35" if ratio <= .6 else "#dc6363")
    actual = page.locator("#network [data-road-halo]").evaluate_all("els => els.map(e => e.getAttribute('stroke'))")
    assert actual == expected


@pytest.mark.parametrize("live_network", [{"close_road": "I1-I2"}], indirect=True)
def test_actual_road_closure_is_gray(live_page):
    page = live_page
    start_model(page, scenario="S1")
    page.wait_for_function("document.getElementById('notifications').textContent.includes('I1 → I2')")
    network = page.request.get("/api/network").json()
    index = next(i for i, road in enumerate(network["roads"]) if road["code"] == "I1-I2")
    assert page.locator("#network [data-road-halo]").nth(index).get_attribute("stroke") == "#94a3b8"
    assert page.request.get("/api/simulation/state").json()["state"]["roads"]["I1-I2"]["status"] == "closed"


def test_display_settings_and_navigation(live_page):
    page = live_page
    start_model(page)
    page.locator('[data-page="settings"]').click()
    page.fill("#thr-low", "70")
    assert "Нужно" in page.locator("#thr-msg").inner_text()
    page.fill("#thr-low", "20")
    page.fill("#thr-high", "50")
    assert page.locator("#thr-msg").inner_text() == ""
    page.uncheck("#show-cars")
    page.uncheck("#show-labels")
    page.locator('[data-page="map"]').click()
    assert not page.locator("#network .car").first.is_visible()
    assert not page.locator("#network .jlabel").first.is_visible()
    assert "20–50" in page.locator("#legend-yellow").inner_text()
    for section in ("routes", "analytics", "events", "settings", "map"):
        page.locator(f'[data-page="{section}"]').click()
        assert page.locator(f"#{section}").is_visible()


def test_zoom_focuses_selected_intersection(live_page):
    page = live_page
    page.get_by_role("button", name="Перекрёсток I5", exact=True).locator('circle').first.click()
    for zoom in (2, 3, 1):
        button = page.locator(f'[data-map-zoom="{zoom}"]')
        button.click()
        assert button.get_attribute("aria-pressed") == "true"
        x, y, width, height = map(float, page.locator("#network").get_attribute("viewBox").split())
        assert width == pytest.approx(1440 / zoom)
        assert height == pytest.approx(1200 / zoom)
        assert x <= 720 <= x + width and y <= 600 <= y + height
        assert page.get_by_role("button", name="Перекрёсток I5", exact=True).is_visible()


def test_direct_file_open_explains_startup_without_fake_cars(live_page):
    page = live_page
    index = (Path(__file__).resolve().parents[1] / "web/index.html").as_uri()
    page.goto(index)
    assert page.locator("#sim-start").is_disabled()
    assert page.locator("#network .car").count() == 0
    assert page.locator("#network .pedestrian").count() == 0
    assert "Start-Traffic" in page.locator("#simulation-note").inner_text()
