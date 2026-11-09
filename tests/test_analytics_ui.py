"""FR-18/19/20 use persisted results from a real isolated simulation server."""

import csv
import io
import re
import time
from pathlib import Path

import pytest

expect = pytest.importorskip("playwright.sync_api").expect


FIELDS = ("queue_vehicles", "avg_wait_s", "avg_speed_kmh", "throughput_veh_h")


def start_run(page, mode="fixed", seed=42, scenario="S2"):
    page.select_option("#scenario", scenario)
    page.select_option("#mode", mode)
    page.fill("#seed", str(seed))
    page.locator('[data-speed="10"]').click()
    expect(page.locator("#sim-start")).to_be_enabled()
    page.locator("#sim-start").click()
    expect(page.locator("#sim-pause")).to_be_enabled()
    page.wait_for_function("Number(document.getElementById('live-cars').textContent) > 0")
    return page.request.get("/api/simulation/status").json()["run"]["id"]


def freeze_run(page):
    page.locator("#sim-pause").click()
    expect(page.locator("#simulation-status")).to_have_text("Пауза")
    expect(page.locator("#sim-start")).to_be_enabled()


def wait_for_points(page, minimum=3):
    page.wait_for_function(
        "minimum => Number(document.getElementById('chart-queue_vehicles').dataset.pointCount) >= minimum",
        arg=minimum,
    )


def open_values(page):
    if not page.locator("#analytics-data").evaluate("element => element.open"):
        page.locator("#analytics-data summary").click()


def assert_table_matches(page, points):
    rows = page.locator("#analytics-points tr").evaluate_all(
        "rows => rows.map(row => Array.from(row.children, cell => cell.textContent))")
    assert len(rows) == len(points)
    for cells, point in zip(rows, points):
        minutes, seconds = cells[0].replace(",", ".").split(":")
        assert int(minutes) * 60 + float(seconds) == pytest.approx(point["time_s"])
        for field, value in zip(FIELDS, cells[1:]):
            if point[field] is None:
                assert value == "—"
            else:
                assert float("".join(value.split()).replace(",", ".")) == pytest.approx(point[field])


def test_live_charts_match_saved_metrics_pause_and_reload(live_page):
    page = live_page
    run_id = start_run(page)
    page.locator('[data-page="analytics"]').click()
    open_values(page)
    wait_for_points(page, minimum=8)
    freeze_run(page)
    expected = page.request.get(f"/api/runs/{run_id}/metrics").json()["points"]
    expect(page.locator("#analytics-points tr")).to_have_count(len(expected))
    expect(page.locator("#analytics")).to_have_attribute("data-run-id", str(run_id))
    assert page.locator("#analytics-charts .metric-chart").count() == 4
    for field in FIELDS:
        known = sum(point[field] is not None for point in expected)
        expect(page.locator(f"#chart-{field}")).to_have_attribute("data-point-count", str(known))
    assert_table_matches(page, expected)
    rows = page.locator("#analytics-points tr").all_text_contents()
    assert len(rows) >= 3
    page.wait_for_timeout(1300)
    assert page.locator("#analytics-points tr").all_text_contents() == rows

    page.reload()
    page.locator('[data-page="analytics"]').click()
    open_values(page)
    expect(page.locator("#analytics-points tr")).to_have_count(len(expected))
    assert page.locator("#analytics-points tr").all_text_contents() == rows
    assert page.request.get(f"/api/runs/{run_id}/metrics").json()["points"] == expected


def test_saved_run_stays_selected_during_adaptive_run_and_for_analyst(live_page):
    page = live_page
    saved_id = start_run(page, seed=17)
    page.locator('[data-page="analytics"]').click()
    open_values(page)
    wait_for_points(page)
    page.locator("#sim-reset").click()
    expect(page.locator("#simulation-status")).to_have_text("Готово к запуску")
    expect(page.locator("#sim-start")).to_be_enabled()
    page.get_by_role("button", name=f"Результат запуска {saved_id}", exact=True).click()
    expect(page.locator("#run-details")).to_be_visible()
    saved_points = page.request.get(f"/api/runs/{saved_id}/metrics").json()["points"]
    expect(page.locator("#analytics-points tr")).to_have_count(len(saved_points))
    saved_rows = page.locator("#analytics-points tr").all_text_contents()

    current_id = start_run(page, mode="adaptive", seed=23)
    assert current_id != saved_id
    page.wait_for_timeout(1400)
    expect(page.locator("#analytics")).to_have_attribute("data-run-id", str(saved_id))
    assert page.locator("#analytics-points tr").all_text_contents() == saved_rows
    assert "фиксированный" in page.locator("#analytics-run-title").inner_text().lower()

    page.locator("#analytics-current").click()
    expect(page.locator("#analytics")).to_have_attribute("data-run-id", str(current_id))
    assert "адаптивный" in page.locator("#analytics-run-title").inner_text().lower()
    page.locator("#analytics-run").select_option(str(saved_id))
    expect(page.locator("#analytics")).to_have_attribute("data-run-id", str(saved_id))
    assert page.locator("#analytics-points tr").all_text_contents() == saved_rows

    page.locator("#logout").click()
    expect(page.locator("#login")).to_be_visible()
    assert page.locator("#analytics-points tr").all_text_contents() != saved_rows
    page.fill("#login-username", "analyst")
    page.fill("#login-password", "analyst123")
    page.locator("#login-form button[type=submit]").click()
    expect(page.locator("#login")).to_be_hidden()
    page.locator('[data-page="analytics"]').click()
    open_values(page)
    page.get_by_role("button", name=f"Результат запуска {saved_id}", exact=True).click()
    expect(page.locator("#analytics")).to_have_attribute("data-run-id", str(saved_id))
    expect(page.locator("#analytics-points tr")).to_have_count(len(saved_points))
    expect(page.locator("#sim-start")).to_be_disabled()
    expect(page.locator("#sim-pause")).to_be_disabled()
    assert page.request.post("/api/simulation/reset").status == 403


def test_chart_failure_keeps_data_and_recovers(live_page):
    page = live_page
    start_run(page)
    page.locator('[data-page="analytics"]').click()
    open_values(page)
    wait_for_points(page)
    freeze_run(page)
    page.wait_for_timeout(1200)
    original = page.locator("#analytics-points tr").all_text_contents()
    page.route("**/api/runs/*/metrics", lambda route: route.fulfill(status=503, json={"detail": "Проверка восстановления"}))
    expect(page.locator("#analytics-message")).to_contain_text("Проверка восстановления")
    assert page.locator("#analytics-points tr").all_text_contents() == original
    page.unroute("**/api/runs/*/metrics")
    expect(page.locator("#analytics-message")).not_to_contain_text("Проверка восстановления")
    assert page.locator("#analytics-points tr").all_text_contents() == original


def parse_number(value):
    return None if value in ("", "—") else float("".join(value.split()).replace(",", "."))


def csv_rows(download):
    contents = download.path().read_bytes()
    assert contents.startswith(b"\xef\xbb\xbf")
    return list(csv.reader(io.StringIO(contents.decode("utf-8-sig")), delimiter=";"))


def wait_for_model_sample(page, run_id, until):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        response = page.request.get(f"/api/runs/{run_id}/metrics")
        assert response.ok, response.text()
        points = response.json()["points"]
        if points and points[-1]["time_s"] >= until:
            return points
        page.wait_for_timeout(100)
    pytest.fail(f"Run {run_id} did not persist a sample at model time {until}")


def saved_three_modes(page, scenario="S2", seed=42, minimum=20):
    """Stop at unequal times, including a partial final sampling interval."""
    run_ids = []
    for index, mode in enumerate(("fixed", "adaptive", "coordinated")):
        run_id = start_run(page, mode=mode, seed=seed, scenario=scenario)
        wait_for_model_sample(page, run_id, minimum + index * 10)
        # At x10 this adds a non-grid endpoint when pausing/resetting. It must
        # not silently shorten one mode's mean while using a longer denominator.
        page.wait_for_timeout(170)
        run_ids.append(run_id)
        page.locator("#sim-reset").click()
        expect(page.locator("#simulation-status")).to_have_text("Готово к запуску")
        expect(page.locator("#sim-start")).to_be_enabled()
        if index == 0:
            page.locator('[data-page="analytics"]').click()
            expect(page.locator("#comparison-group option:checked")).to_contain_text("1/3")
            expect(page.locator("#comparison-message")).to_contain_text("Адаптивный")
            expect(page.locator("#comparison-message")).to_contain_text("Согласованный")
            expect(page.locator("#comparison-export")).to_be_disabled()
            expect(page.locator("#comparison-chart .comparison-bar")).to_have_count(0)
            page.locator('[data-page="map"]').click()
    return run_ids


@pytest.mark.parametrize("scenario", ("S1", "S2", "S3"))
def test_compare_three_modes_and_export_run_and_comparison_csv(live_page, scenario):
    page = live_page
    minimum = 90 if scenario == "S2" else 20
    run_ids = saved_three_modes(page, scenario=scenario, minimum=minimum)
    response = page.request.post("/api/analytics/comparison", data={"run_ids": run_ids})
    assert response.ok, response.text()
    expected = response.json()
    assert expected["scenario"] == scenario
    assert expected["seed"] == 42
    assert expected["end_s"] >= minimum
    assert expected["start_s"] == 0
    assert expected["end_s"] % 10 == 0
    if scenario == "S2":
        assert any(row["metrics"][field] > 0 for row in expected["rows"]
                   for field in ("queue_vehicles", "avg_wait_s", "throughput_veh_h"))

    page.locator('[data-page="analytics"]').click()
    expect(page.locator("#comparison-group")).to_be_enabled()
    expect(page.locator("#comparison-rows tr")).to_have_count(3)
    expect(page.locator("#comparison-chart .comparison-mode-label")).to_have_count(3)
    assert "seed 42" in page.locator("#comparison-message").inner_text()
    assert all(f"№{run_id}" in page.locator("#comparison-rows").inner_text() for run_id in run_ids)
    cells = page.locator("#comparison-rows tr").evaluate_all(
        "rows => rows.map(row => Array.from(row.children, cell => cell.textContent))")
    for displayed, saved in zip(cells, expected["rows"]):
        for field, value in zip(FIELDS, displayed[1:5]):
            if saved["metrics"][field] is None:
                assert value == "—"
            else:
                assert parse_number(value) == pytest.approx(saved["metrics"][field], abs=0.001)
        assert parse_number(displayed[5]) == saved["completed_trips"]
        assert saved["coverage_s"] == {field: expected["end_s"] for field in FIELDS}

    # The selector must actually redraw each requested server metric.
    for field in FIELDS:
        page.select_option("#comparison-metric", field)
        expect(page.locator("#comparison-chart")).to_have_attribute("data-metric", field)
        expect(page.locator("#comparison-chart .comparison-bar")).to_have_count(3)
        for saved in expected["rows"]:
            bar = page.locator(f'#comparison-chart .comparison-bar[data-mode="{saved["run"]["mode"]}"]')
            assert float(bar.get_attribute("data-value")) == pytest.approx(saved["metrics"][field])
        expect(page.locator("#comparison-conclusion")).not_to_be_empty()

    with page.expect_download() as download_info:
        page.locator("#comparison-export").click()
    comparison = csv_rows(download_info.value)
    assert scenario in comparison[0]
    assert str(expected["end_s"]).removesuffix(".0") in comparison[0]
    assert comparison[1] == ["Исходные настройки", expected["signature"]]
    assert len(comparison) == 6 + len(expected["warnings"])
    assert comparison[6:] == [["Примечание", warning] for warning in expected["warnings"]]
    for exported, saved in zip(comparison[3:6], expected["rows"]):
        assert exported[1] == str(saved["run"]["id"])
        for field, value in zip(FIELDS, exported[2:6]):
            assert parse_number(value) == pytest.approx(saved["metrics"][field], abs=0.001)
        assert parse_number(exported[6]) == saved["completed_trips"]

    page.locator("#analytics-run").select_option(str(run_ids[-1]))
    expect(page.locator("#analytics")).to_have_attribute("data-run-id", str(run_ids[-1]))
    saved_points = page.request.get(f"/api/runs/{run_ids[-1]}/metrics").json()["points"]
    expect(page.locator("#analytics-export")).to_be_enabled()
    with page.expect_download() as download_info:
        page.locator("#analytics-export").click()
    run_csv = csv_rows(download_info.value)
    assert len(run_csv) == len(saved_points) + 2
    for exported, saved in zip(run_csv[2:], saved_points):
        assert parse_number(exported[0]) == saved["time_s"]
        for field, value in zip(FIELDS, exported[1:]):
            if saved[field] is None:
                assert value == ""
            else:
                assert parse_number(value) == pytest.approx(saved[field], abs=0.001)

    if scenario == "S2":
        # A failed comparison request must not leave an exportable result
        # presented as a freshly verified comparison. The same real saved
        # runs become available again when the server recovers.
        page.route("**/api/analytics/comparison", lambda route: route.fulfill(
            status=503, json={"detail": "Проверка восстановления сравнения"}))
        page.locator("#comparison-run-fixed").select_option(str(run_ids[0]))
        expect(page.locator("#comparison-message")).to_contain_text("Проверка восстановления сравнения")
        expect(page.locator("#comparison-export")).to_be_disabled()
        page.unroute("**/api/analytics/comparison")
        expect(page.locator("#comparison-message")).not_to_contain_text("Проверка восстановления сравнения")
        expect(page.locator("#comparison-export")).to_be_enabled()
        expect(page.locator("#comparison-rows tr")).to_have_count(3)
        artifacts = Path(__file__).resolve().parents[1] / "test-results"
        page.screenshot(path=str(artifacts / "dosaly-60-desktop.png"), full_page=True)
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(150)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        for mode in ("fixed", "adaptive", "coordinated"):
            box = page.locator(f"#comparison-run-{mode}").bounding_box()
            assert box is not None and 0 <= box["x"] < box["x"] + box["width"] <= 390
        page.screenshot(path=str(artifacts / "dosaly-60-mobile.png"), full_page=True)


def test_changed_signal_settings_are_not_presented_as_a_fair_comparison(live_page):
    page = live_page
    run_ids = saved_three_modes(page)
    valid_adaptive_id = run_ids[1]
    adaptive_id = start_run(page, mode="adaptive")
    # Settings really change on the running server. Even restoring the old
    # values later must not make this modified experiment comparable again.
    response = page.request.put("/api/settings/signals", data={"min_green_s": 20, "max_green_s": 45})
    assert response.ok, response.text()
    wait_for_model_sample(page, adaptive_id, 20)
    restored = page.request.put("/api/settings/signals", data={"min_green_s": 15, "max_green_s": 60})
    assert restored.ok, restored.text()
    page.locator("#sim-reset").click()
    expect(page.locator("#simulation-status")).to_have_text("Готово к запуску")
    run_ids[1] = adaptive_id
    rejected = page.request.post("/api/analytics/comparison", data={"run_ids": run_ids})
    assert rejected.status == 422
    assert rejected.json()["detail"]
    page.locator('[data-page="analytics"]').click()
    page.locator("#comparison-run-adaptive").select_option(str(adaptive_id))
    expect(page.locator("#comparison-message")).to_have_class(re.compile(r"\berror\b"))
    expect(page.locator("#comparison-export")).to_be_disabled()
    expect(page.locator("#comparison-chart .comparison-bar")).to_have_count(0)
    page.locator("#comparison-run-adaptive").select_option(str(valid_adaptive_id))
    expect(page.locator("#comparison-export")).to_be_enabled()
    expect(page.locator("#comparison-chart .comparison-bar")).to_have_count(3)
