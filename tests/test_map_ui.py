"""Проверка интерфейса карты (FR-24) в настоящем браузере.

Запуск: pip install pytest playwright && playwright install chromium && pytest tests/test_map_ui.py
Без playwright тесты пропускаются.
"""
import os
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

INDEX = (Path(__file__).resolve().parents[1] / "web" / "index.html").as_uri()


def snapshot(queue, capacity=20, status="open"):
    """Мини-сеть: два перекрёстка и дороги между ними и к границам."""
    nodes = [
        {"id": "I1", "x": 200, "y": 300}, {"id": "I2", "x": 500, "y": 300},
        {"id": "W1", "x": -35, "y": 300, "boundary": True}, {"id": "E1", "x": 755, "y": 300, "boundary": True},
        {"id": "N1", "x": 200, "y": -35, "boundary": True}, {"id": "S1", "x": 200, "y": 635, "boundary": True},
    ]
    pairs = [("W1", "I1"), ("I1", "I2"), ("I2", "I1"), ("I2", "E1"), ("N1", "I1"), ("S1", "I1")]
    roads = [{"id": f"{a}-{b}", "from": a, "to": b, "capacity": capacity, "queue": queue, "status": status} for a, b in pairs]
    return {"intersections": nodes, "roads": roads, "vehicles": [{"id": "c1", "roadId": "W1-I1", "progress": .5}],
            "notifications": [{"level": "alert", "text": "Затор на I1", "intersectionId": "I1"}, "Просто строка"]}


@pytest.fixture()
def page():
    with sync_api.sync_playwright() as p:
        channel = os.environ.get("PLAYWRIGHT_CHROMIUM_CHANNEL")
        browser = p.chromium.launch(**({"channel": channel} if channel else {}))
        pg = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(INDEX)
        pg.wait_for_timeout(300)
        yield pg
        assert not errors, errors
        browser.close()


def click_like_user(page, selector):
    """Реальный клик: между нажатием и отпусканием проходит время (карта обновляется в это время)."""
    box = page.locator(selector).first.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.wait_for_timeout(250)
    page.mouse.up()


def test_click_opens_card_while_demo_updates(page):
    for _ in range(5):
        click_like_user(page, ".junction >> nth=4")
        assert "I5" in page.locator("#details").inner_text()
        page.keyboard.press("Escape")
        assert "Нажмите" in page.locator("#details").inner_text()


def test_card_shows_four_approaches(page):
    click_like_user(page, ".junction >> nth=0")
    page.wait_for_timeout(300)
    rows = page.locator("#details .approaches tr").count()
    assert rows == 5  # заголовок + 4 подхода
    text = page.locator("#details").inner_text()
    for name in ("Север", "Восток", "Юг", "Запад", "Текущая фаза", "Режим"):
        assert name in text


@pytest.mark.parametrize("queue,expected", [(5, "rgb(33, 148, 119)"), (6, "rgb(225, 173, 53)"), (12, "rgb(225, 173, 53)"),
                                            (13, "rgb(220, 99, 99)"), (None, "rgb(148, 163, 184)")])
def test_colors_follow_thresholds(page, queue, expected):
    page.evaluate("s => window.TrafficMap.setState(s)", snapshot(queue))
    road = page.locator("#network line[stroke-width='24']").first
    assert road.evaluate("e => getComputedStyle(e).stroke") == expected
    junction_dot = page.locator(".junction circle >> nth=1")
    assert junction_dot.evaluate("e => getComputedStyle(e).fill") == expected


def test_closed_road_is_gray_and_junction_uses_worst_approach(page):
    snap = snapshot(0)
    snap["roads"][1]["queue"] = 19          # один подход почти заполнен, остальные пусты
    page.evaluate("s => window.TrafficMap.setState(s)", snap)
    # I2 -> I1 пуст, I1 <- I2 заполнен? подход к I2 это I1-I2 (индекс 1)
    fills = page.locator(".junction circle:nth-child(2)").evaluate_all("els => els.map(e => getComputedStyle(e).fill)")
    assert "rgb(220, 99, 99)" in fills
    snap = snapshot(10, status="closed")
    page.evaluate("s => window.TrafficMap.setState(s)", snap)
    assert page.locator("#network line[stroke-width='24']").first.evaluate("e => getComputedStyle(e).stroke") == "rgb(148, 163, 184)"


def test_notifications_and_link_to_card(page):
    page.evaluate("s => window.TrafficMap.setState(s)", snapshot(3))
    assert page.locator("#notifications li").count() == 2
    page.locator("#notifications li.note-alert").click()
    assert "I1" in page.locator("#details").inner_text()


def test_invalid_snapshot_keeps_previous_state(page):
    page.evaluate("s => window.TrafficMap.setState(s)", snapshot(3))
    bad = snapshot(3)
    bad["roads"][0]["status"] = "broken"
    with pytest.raises(Exception):
        page.evaluate("s => window.TrafficMap.setState(s)", bad)
    assert page.locator("#counter").inner_text() == "1 автомобилей"


def test_thresholds_in_settings(page):
    page.evaluate("s => window.TrafficMap.setState(s)", snapshot(5))   # 25 % — зелёный
    page.locator("nav button[data-page=settings]").click()
    page.fill("#thr-low", "20")
    page.fill("#thr-high", "50")
    road = page.locator("#network line[stroke-width='24']").first
    assert road.evaluate("e => getComputedStyle(e).stroke") == "rgb(225, 173, 53)"   # 25 % > 20 % — жёлтый
    page.fill("#thr-low", "70")
    assert "Нужно" in page.locator("#thr-msg").inner_text()
