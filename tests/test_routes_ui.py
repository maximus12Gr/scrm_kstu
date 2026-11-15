import pytest

expect = pytest.importorskip('playwright.sync_api').expect


def test_route_selection_on_map_uses_server_and_highlights_road(live_page):
    page = live_page
    page.locator('#route-pick-origin').click()
    page.locator('.junction').nth(0).locator('circle').first.click()
    expect(page.locator('#route-origin')).to_have_text('I1')
    page.locator('#route-pick-destination').click()
    page.locator('.junction').nth(2).locator('circle').first.click()
    expect(page.locator('#route-destination')).to_have_text('I3')
    with page.expect_response(lambda response: '/api/routes' in response.url) as result:
        page.locator('#route-calculate').click()
    data = result.value.json()
    assert len(data['routes']) == 3
    expect(page.locator('.route-option')).to_have_count(3)
    expect(page.locator('.route-option').first).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('#route-message')).to_contain_text('параметры сети')
    page.locator('.route-option').nth(1).click()
    expect(page.locator('.route-option').nth(1)).to_have_attribute('aria-pressed', 'true')


def test_dispatcher_opens_confirmation_and_can_cancel_corridor(live_page):
    page = live_page
    page.locator('#logout').click()
    page.locator('#login-username').fill('dispatcher')
    page.locator('#login-password').fill('dispatcher123')
    page.locator('#login-form button[type=submit]').click()
    page.locator('#sim-start').click()
    expect(page.locator('#sim-pause')).to_be_enabled()
    page.locator('#route-pick-origin').click()
    page.get_by_role('button', name='Перекрёсток I1', exact=True).locator('circle').first.click()
    page.locator('#route-pick-destination').click()
    page.get_by_role('button', name='Перекрёсток I9', exact=True).locator('circle').first.click()
    page.locator('#route-calculate').click()
    expect(page.locator('#manual-form')).to_be_hidden()
    page.locator('#corridor-review').click()
    expect(page.locator('#corridor-dialog')).to_be_visible()
    assert not page.request.get('/api/simulation/state').json()['state'].get('corridor')
    expect(page.locator('#corridor-details')).to_contain_text('I9')
    page.locator('#corridor-activate').click()
    expect(page.locator('#corridor-dialog')).to_be_hidden()
    expect(page.locator('.emergency-car')).to_have_count(1)
    page.locator('#corridor-cancel').click()
    expect(page.locator('#corridor-status')).to_contain_text('отменён')
    expect(page.locator('#notifications')).to_contain_text('отменён')
