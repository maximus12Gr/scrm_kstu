"""FR-18 charts use persisted metrics from a real isolated simulation server."""

import pytest

expect = pytest.importorskip("playwright.sync_api").expect


FIELDS = ("queue_vehicles", "avg_wait_s", "avg_speed_kmh", "throughput_veh_h")


def start_run(page, mode="fixed", seed=42):
    page.select_option("#scenario", "S2")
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


def test_compare_three_modes_and_export_run_and_comparison_csv(live_page):
    page = live_page
    run_ids = []
    for mode in ("fixed", "adaptive", "coordinated"):
        run_id = start_run(page, mode=mode, seed=42)
        page.wait_for_function(
            """async runId => {
              const response = await fetch(`/api/runs/${runId}/metrics`);
              if (!response.ok) return false;
              const points = (await response.json()).points;
              return points.length >= 3 && points.at(-1).time_s >= 20;
            }""",
            arg=run_id,
            timeout=20000,
        )
        run_ids.append(run_id)
        page.locator("#sim-reset").click()
        expect(page.locator("#simulation-status")).to_have_text("Готово к запуску")

    page.locator('[data-page="analytics"]').click()
    expect(page.locator("#comparison-group")).to_be_enabled()
    expect(page.locator("#comparison-rows tr")).to_have_count(3)
    expect(page.locator("#comparison-chart .comparison-mode-label")).to_have_count(3)
    assert "seed 42" in page.locator("#comparison-message").inner_text()
    assert all(f"№{run_id}" in page.locator("#comparison-rows").inner_text() for run_id in run_ids)

    with page.expect_download() as download_info:
        page.locator("#comparison-export").click()
    comparison = download_info.value.path().read_bytes()
    assert comparison.startswith(b"\xef\xbb\xbf")
    assert b"\xd0\xa1\xd0\xbe\xd0\xb3\xd0\xbb\xd0\xb0\xd1\x81\xd0\xbe\xd0\xb2\xd0\xb0\xd0\xbd\xd0\xbd\xd1\x8b\xd0\xb9" in comparison

    page.locator("#analytics-run").select_option(str(run_ids[-1]))
    expect(page.locator("#analytics")).to_have_attribute("data-run-id", str(run_ids[-1]))
    with page.expect_download() as download_info:
        page.locator("#analytics-export").click()
    run_csv = download_info.value.path().read_bytes()
    assert run_csv.startswith(b"\xef\xbb\xbf")
    assert b";" in run_csv
