"""The street selector controls and restores the actual coordinated engine."""


def test_choose_main_street_prepare_reload_start_and_history(live_page, tmp_path):
    page = live_page
    assert page.locator('#green-wave-controls').is_hidden()
    page.select_option('#mode', 'coordinated')
    assert page.locator('#green-wave-corridor option').count() == 12
    page.select_option('#green-wave-corridor', 'I4-I5-I6')
    assert 'I4 → I5 → I6' in page.locator('#mode-description').inner_text()
    assert 'I5 +' in page.locator('#green-wave-description').inner_text()
    page.locator('#sim-load').click()
    page.wait_for_function("document.getElementById('simulation-status').textContent.includes('ожидает пуска') && !document.getElementById('sim-start').disabled")
    wave = page.request.get('/api/simulation/state').json()['prepared']['green_wave']
    assert wave['intersections'] == ['I4', 'I5', 'I6']
    assert page.locator('#green-wave-corridor').is_disabled()
    page.reload()
    page.wait_for_function("!document.getElementById('sim-start').disabled")
    assert page.locator('#green-wave-corridor').input_value() == 'I4-I5-I6'
    assert not page.locator('#green-wave-controls').is_hidden()
    page.screenshot(path=str(tmp_path / 'wave-desktop.png'), full_page=True)
    page.locator('#sim-start').click()
    page.wait_for_function("!document.getElementById('sim-pause').disabled")
    assert page.request.get('/api/simulation/state').json()['run']['green_wave'] == wave
    page.locator('#sim-reset').click()
    page.wait_for_function("!document.getElementById('green-wave-corridor').disabled")
    page.select_option('#green-wave-corridor', 'I8-I5-I2')
    page.locator('#sim-start').click()
    page.wait_for_function("!document.getElementById('sim-pause').disabled")
    assert page.request.get('/api/simulation/state').json()['run']['green_wave']['direction'] == 'N'
    page.reload()
    page.wait_for_function("!document.getElementById('sim-pause').disabled")
    assert page.locator('#green-wave-corridor').input_value() == 'I8-I5-I2'
    page.locator('#sim-reset').click()
    page.wait_for_function("!document.getElementById('sim-start').disabled")
    page.locator('[data-page="analytics"]').click()
    page.wait_for_selector('#runs-list tr')
    assert 'I4 → I5 → I6' in page.locator('#runs-list').inner_text()
    assert 'I8 → I5 → I2' in page.locator('#runs-list').inner_text()


def test_street_selector_fits_mobile(live_page, tmp_path):
    page = live_page
    page.set_viewport_size({'width': 390, 'height': 844})
    page.select_option('#mode', 'coordinated')
    page.select_option('#green-wave-corridor', 'I9-I8-I7')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not page.locator('#green-wave-corridor').is_disabled()
    page.screenshot(path=str(tmp_path / 'wave-mobile.png'), full_page=True)
